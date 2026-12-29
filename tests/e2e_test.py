#!/usr/bin/env python3
"""Standalone Kudanetes (k8d) end-to-end integration test suite."""
import argparse
import http.server
import json
import os
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.parse
import urllib.request

_PORT_CURSOR = 19000 + (os.getpid() % 8000)


def free_port():
    global _PORT_CURSOR
    while _PORT_CURSOR < 31000:
        cand = _PORT_CURSOR
        _PORT_CURSOR += 1
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", cand))
                return cand
            except OSError:
                continue
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_cmd(cmd, check=False):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"{cmd} failed rc={r.returncode}\nstdout={r.stdout}\nstderr={r.stderr}")
    return r


def wait_http(url, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                return resp.read().decode()
        except Exception:
            time.sleep(0.05)
    raise RuntimeError(f"server did not respond on {url}")


def unmount_all_overlays(root_dir):
    if not os.path.exists("/usr/bin/fusermount3"):
        return
    for r, _dirs, files in os.walk(root_dir):
        if ".ovl_mounted" in files:
            subprocess.run(["/usr/bin/fusermount3", "-u", "-z", os.path.join(r, "workspace")], capture_output=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--binary", required=True)
    args = ap.parse_args()
    k8d = os.path.abspath(args.binary)

    assert "kudanetes v" in run_cmd([k8d, "version"], check=True).stdout
    doc = json.loads(run_cmd([k8d, "doctor"], check=True).stdout)
    assert doc["crun_oci"] is True, doc
    run_cmd([k8d, "self-check"], check=True)

    with tempfile.TemporaryDirectory() as tmp:
        try:
            # 1. Rootless crun OCI pid=1 + airgap + CoW fork() + scale-to-zero Service
            kdir = os.path.join(tmp, "k8d_oci")
            run_cmd([k8d, "apply", "--dir", kdir, "-f", "examples/cluster.yaml"], check=True)
            kc = json.loads(run_cmd([k8d, "claim", "--dir", kdir, "--template", "oci-coder", "--pool", "oci-pool", "--id", "kclaim-1", "--format", "json"], check=True).stdout)
            kaid = kc["actor_id"]
            kex = json.loads(run_cmd([k8d, "exec", "--dir", kdir, "--format", "json", kaid, "--", "/bin/sh", "-c", "echo pid=$$ && ip link && echo v1 > base.txt"], check=True).stdout)
            assert kex["exit_code"] == 0 and "pid=1" in kex["stdout"] and "lo:" in kex["stdout"] and "eth0" not in kex["stdout"], kex

            run_cmd([k8d, "fork", "--dir", kdir, kaid, "--id", "branch-1"], check=True)
            run_cmd([k8d, "fork", "--dir", kdir, kaid, "--id", "branch-2"], check=True)
            run_cmd([k8d, "exec", "--dir", kdir, "branch-1", "--", "/bin/sh", "-c", "echo b1 > base.txt"], check=True)
            run_cmd([k8d, "exec", "--dir", kdir, "branch-2", "--", "/bin/sh", "-c", "echo b2 > base.txt"], check=True)
            assert run_cmd([k8d, "exec", "--dir", kdir, kaid, "--", "/bin/cat", "base.txt"], check=True).stdout.strip() == "v1"
            assert run_cmd([k8d, "exec", "--dir", kdir, "branch-1", "--", "/bin/cat", "base.txt"], check=True).stdout.strip() == "b1"
            assert run_cmd([k8d, "exec", "--dir", kdir, "branch-2", "--", "/bin/cat", "base.txt"], check=True).stdout.strip() == "b2"

            sc1 = json.loads(run_cmd([k8d, "call", "--dir", kdir, "--format", "json", "coder-svc", "--", "/bin/sh", "-c", "echo svc-ok > svc.txt && cat svc.txt"], check=True).stdout)
            assert sc1["exit_code"] == 0 and "svc-ok" in sc1["stdout"], sc1
            svc_aid = sc1["actor_id"]
            run_cmd([k8d, "suspend", "--dir", kdir, svc_aid], check=True)
            sc2 = json.loads(run_cmd([k8d, "call", "--dir", kdir, "--format", "json", "coder-svc", "--", "/bin/cat", "svc.txt"], check=True).stdout)
            assert sc2["exit_code"] == 0 and "svc-ok" in sc2["stdout"], sc2

            # 2. Local CLI Job submit (2-wave parallel DAG)
            jres = json.loads(run_cmd([k8d, "submit", "--dir", kdir, "-f", "examples/hello-job.json"], check=True).stdout)
            assert jres["status"] == "ok" and "alpha" in jres["stdout"] and "beta" in jres["stdout"] and "done" in jres["stdout"], jres

            # 3. YAML manifests/ auto-sync + tar: rootfs image cache
            ym_dir = os.path.join(tmp, "k8d_yaml")
            man_dir = os.path.join(ym_dir, ".eusocia", "cluster", "manifests")
            os.makedirs(man_dir)
            open(os.path.join(man_dir, "01-pool.yaml"), "w").write("---\nkind: WorkerPool\nname: auto-yaml-pool\nisolation: local\nwarm_target: 0\nmax_capacity: 4\n")
            run_cmd([k8d, "reconcile", "--dir", ym_dir], check=True)
            pools_y = json.loads(run_cmd([k8d, "get", "--dir", ym_dir, "-o", "json", "pools"], check=True).stdout)
            assert any(p["name"] == "auto-yaml-pool" for p in pools_y), pools_y

            rf_src = os.path.join(tmp, "rf_src")
            os.makedirs(os.path.join(rf_src, "etc"))
            open(os.path.join(rf_src, "etc", "k8d_img_marker"), "w").write("custom-tar-ok\n")
            rf_tar = os.path.join(tmp, "custom.tar")
            with tarfile.open(rf_tar, "w") as tf:
                tf.add(rf_src, arcname=".")
            pulled_rf = run_cmd([k8d, "images", "pull", "--dir", ym_dir, f"tar:{rf_tar}"], check=True).stdout.strip()
            assert os.path.exists(os.path.join(pulled_rf, "etc", "k8d_img_marker")), pulled_rf
            imgs_j = json.loads(run_cmd([k8d, "images", "list", "--dir", ym_dir], check=True).stdout)
            assert len(imgs_j) == 1, imgs_j

            # 4. Multi-node: Leader + Raft Follower + 2 remote kudlet OCI workers + L7 egress + parallel race + Shimu UI
            p_srv, p_fol, p_w1, p_w2 = free_port(), free_port(), free_port(), free_port()
            tok = "k8d-secret-tok"
            d_srv = os.path.join(tmp, "mn_srv")
            d_fol = os.path.join(tmp, "mn_fol")
            d_w1 = os.path.join(tmp, "mn_w1")
            d_w2 = os.path.join(tmp, "mn_w2")
            procs = []
            try:
                procs.append(subprocess.Popen([k8d, "server", "--dir", d_fol, "--listen", f"127.0.0.1:{p_fol}", "--token", tok, "--node-num", "2"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                procs.append(subprocess.Popen([k8d, "server", "--dir", d_srv, "--listen", f"127.0.0.1:{p_srv}", "--token", tok, "--node-num", "1", "--peer", f"127.0.0.1:{p_fol}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                wait_http(f"http://127.0.0.1:{p_fol}/healthz")
                wait_http(f"http://127.0.0.1:{p_srv}/healthz")
                procs.append(subprocess.Popen([k8d, "agent", "--dir", d_w1, "--server", f"127.0.0.1:{p_srv}", "--listen", f"127.0.0.1:{p_w1}", "--node-id", "worker-1", "--isolation", "oci", "--capacity", "4", "--token", tok], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                procs.append(subprocess.Popen([k8d, "agent", "--dir", d_w2, "--server", f"127.0.0.1:{p_srv}", "--listen", f"127.0.0.1:{p_w2}", "--node-id", "worker-2", "--isolation", "oci", "--capacity", "4", "--token", tok], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

                def k8d_post(port, path, body):
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}{path}",
                        data=json.dumps(body).encode(),
                        headers={"Content-Type": "application/json", "X-Kudanetes-Token": tok},
                    )
                    return json.loads(urllib.request.urlopen(req, timeout=5.0).read().decode())

                deadline = time.time() + 5.0
                nids = set()
                while time.time() < deadline:
                    nodes_fol = json.loads(wait_http(f"http://127.0.0.1:{p_fol}/api/v1/nodes"))
                    nids = {n["node_id"] for n in nodes_fol}
                    if "worker-1" in nids and "worker-2" in nids:
                        break
                    time.sleep(0.1)
                assert "worker-1" in nids and "worker-2" in nids, nids

                k8d_post(p_srv, "/api/v1/apply", {
                    "gateways": [{"name": "gw-mn", "allowlist": "", "secrets": "", "budget_micros": 0}],
                    "pools": [{"name": "mn-pool", "isolation": "oci", "warm_target": 0, "max_capacity": 8, "status": "Ready"}],
                    "templates": [{"name": "mn-tmpl", "image": "local", "gateway": "gw-mn", "pool": "mn-pool", "idle_timeout_ms": 60000}],
                })
                mc = k8d_post(p_srv, "/api/v1/claims", {"id": "mc-1", "template": "mn-tmpl", "pool": "mn-pool"})
                maid = mc["actor_id"]
                mi1 = k8d_post(p_srv, "/api/v1/actors/invoke", {"actor_id": maid, "command": "echo migrated-across-nodes > mig.txt && cat mig.txt"})
                assert mi1["ok"] is True and "migrated-across-nodes" in mi1["stdout"], mi1
                ms = k8d_post(p_srv, "/api/v1/actors/suspend", {"actor_id": maid})
                assert ms["ok"] is True and len(ms["checkpoint"]) == 64, ms
                k8d_post(p_srv, "/api/v1/apply", {"kind": "ClusterNode", "node_id": "worker-1", "addr": f"127.0.0.1:{p_w1}", "capacity": 0, "used": 0, "isolation": "oci", "status": "NotReady"})
                mi2 = k8d_post(p_srv, "/api/v1/actors/invoke", {"actor_id": maid, "command": "cat mig.txt"})
                assert mi2["ok"] is True and mi2["woke"] is True and "migrated-across-nodes" in mi2["stdout"], mi2
                actors_after = json.loads(wait_http(f"http://127.0.0.1:{p_srv}/api/v1/actors"))
                ma_row = [a for a in actors_after if a["id"] == maid][0]
                assert ma_row["node"] == "worker-2", ma_row

                v_bad = k8d_post(p_fol, "/api/v1/raft/vote", {"term": 10, "candidate_id": 3, "last_log_term": 10, "last_log_index": 5})
                assert v_bad["granted"] is False, v_bad

                # Shimu SSR full page & X-Shimu-Nav: 1 partial nav
                ui_full = wait_http(f"http://127.0.0.1:{p_srv}/ui")
                assert "<!doctype html>" in ui_full and "Kudanetes (k8d) Control Plane" in ui_full and "Shimu" in ui_full, ui_full[:200]
                part_req = urllib.request.Request(f"http://127.0.0.1:{p_srv}/ui/events", headers={"X-Shimu-Nav": "1"})
                ui_part = urllib.request.urlopen(part_req, timeout=3.0).read().decode()
                assert "<!doctype html>" not in ui_part and "Watch Events" in ui_part, ui_part[:200]

                # L7 Egress Proxy
                class _EchoH(http.server.BaseHTTPRequestHandler):
                    def do_POST(self):
                        ln = int(self.headers.get("Content-Length", "0"))
                        data = self.rfile.read(ln)
                        body = json.dumps({"echo": data.decode()}).encode()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    def log_message(self, *args):
                        pass

                up_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _EchoH)
                up_port = up_srv.server_address[1]
                threading.Thread(target=up_srv.serve_forever, daemon=True).start()
                try:
                    k8d_post(p_srv, "/api/v1/apply", {"kind": "Gateway", "name": "gw-l7", "allowlist": "127.0.0.1", "secrets": "", "budget_micros": 1000, "spent_micros": 0})
                    def egress_req(url, cost, payload="hi"):
                        req = urllib.request.Request(
                            f"http://127.0.0.1:{p_srv}/api/v1/egress/forward?gateway=gw-l7&url={urllib.parse.quote(url, safe='')}&method=POST&cost_micros={cost}",
                            data=payload.encode(),
                            headers={"Content-Type": "application/json", "X-Kudanetes-Token": tok},
                        )
                        try:
                            r = urllib.request.urlopen(req, timeout=5.0)
                            return r.status, r.read().decode()
                        except urllib.error.HTTPError as e:
                            return e.code, e.read().decode()
                    st_ok, body_ok = egress_req(f"http://127.0.0.1:{up_port}/v1", 600, "ping")
                    assert st_ok == 200 and "ping" in body_ok, (st_ok, body_ok)
                    st_deny, body_deny = egress_req("https://blocked.example.org/x", 100)
                    assert st_deny == 403 and "EUS5102" in body_deny, (st_deny, body_deny)
                    st_bud, body_bud = egress_req(f"http://127.0.0.1:{up_port}/v1", 600)
                    assert st_bud == 402 and "EUS5101" in body_bud, (st_bud, body_bud)
                finally:
                    up_srv.shutdown()

                # Concurrent speculative race cancellation via /api/v1/jobs/submit
                race_job = json.load(open("examples/race-job.json"))
                t0 = time.time()
                r_res = k8d_post(p_srv, "/api/v1/jobs/submit", race_job)
                elapsed = time.time() - t0
                assert r_res["status"] == "ok" and "WINNER_K8D" in r_res["stdout"] and r_res.get("winner_node") == "quick", r_res
                assert elapsed < 2.5, f"expected race cancellation < 2.5s, took {elapsed:.2f}s"
            finally:
                for pr in procs:
                    pr.terminate()
                for pr in procs:
                    try:
                        pr.wait(timeout=3)
                    except Exception:
                        pr.kill()
        finally:
            unmount_all_overlays(tmp)

    print("ALL KUDANETES E2E TESTS PASSED")


if __name__ == "__main__":
    main()
