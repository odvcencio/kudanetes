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
    if os.path.exists("/usr/bin/crun"):
        for r, _dirs, files in os.walk(root_dir):
            if ".sess.cid" in files:
                try:
                    cid = open(os.path.join(r, ".sess.cid")).read().strip()
                    if cid:
                        subprocess.run(["/usr/bin/crun", "kill", cid, "KILL"], capture_output=True)
                        subprocess.run(["/usr/bin/crun", "delete", "-f", cid], capture_output=True)
                except Exception:
                    pass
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
                procs.append(subprocess.Popen([k8d, "agent", "--dir", d_w1, "--server", f"127.0.0.1:{p_srv}", "--listen", f"127.0.0.1:{p_w1}", "--node-id", "worker-1", "--isolation", "oci", "--capacity", "8", "--token", tok], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                procs.append(subprocess.Popen([k8d, "agent", "--dir", d_w2, "--server", f"127.0.0.1:{p_srv}", "--listen", f"127.0.0.1:{p_w2}", "--node-id", "worker-2", "--isolation", "oci", "--capacity", "8", "--token", tok], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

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

                # v0.2.0: CoW DAG workspace lineage across parallel remote workers
                lineage_job = {
                    "apiVersion": "kudanetes.io/v1alpha1",
                    "kind": "Job",
                    "name": "lineage-dag",
                    "isolation": "oci",
                    "steps": [
                        {"id": "step-a", "command": "echo alpha-file > a.txt"},
                        {"id": "step-b", "command": "echo beta-file > b.txt"},
                        {"id": "step-merge", "command": "cat a.txt b.txt", "after": ["step-a", "step-b"]},
                    ],
                }
                l_res = k8d_post(p_srv, "/api/v1/jobs/submit", lineage_job)
                assert l_res["status"] == "ok" and "alpha-file" in l_res["stdout"] and "beta-file" in l_res["stdout"], l_res

                # v0.2.0: winning race overlay promotion into downstream DAG step
                race_promo = {
                    "apiVersion": "kudanetes.io/v1alpha1",
                    "kind": "Job",
                    "name": "race-promo",
                    "isolation": "oci",
                    "steps": [
                        {"id": "fast", "command": "echo patch-fast > winner.txt && echo WIN", "race": True},
                        {"id": "slow", "command": "sleep 5 && echo SLOW", "race": True},
                        {"id": "verify", "command": "cat winner.txt", "after": ["fast"]},
                    ],
                }
                rp_res = k8d_post(p_srv, "/api/v1/jobs/submit", race_promo)
                assert rp_res["status"] == "ok" and "patch-fast" in rp_res["node_outputs"].get("verify", ""), rp_res

                # v0.2.0: Async job lifecycle (202 Accepted, gate, approve, logs, cancel) + SSE events
                def k8d_post_status(port, path, body):
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}{path}",
                        data=json.dumps(body).encode(),
                        headers={"Content-Type": "application/json", "X-Kudanetes-Token": tok},
                    )
                    try:
                        r = urllib.request.urlopen(req, timeout=5.0)
                        return r.status, json.loads(r.read().decode())
                    except urllib.error.HTTPError as e:
                        raw = e.read().decode()
                        try:
                            return e.code, json.loads(raw)
                        except Exception:
                            return e.code, {"raw": raw}

                async_gate_job = {
                    "apiVersion": "kudanetes.io/v1alpha1",
                    "kind": "Job",
                    "name": "gated-async",
                    "isolation": "local",
                    "steps": [
                        {"id": "prep", "command": "echo prep-ok"},
                        {"id": "deploy", "command": "echo deploy-ok", "after": ["prep"], "gate": True},
                    ],
                }
                st_a, ar = k8d_post_status(p_srv, "/api/v1/jobs/submit?async=1", async_gate_job)
                assert st_a == 202 and ar["async"] is True, (st_a, ar)
                arid = ar["run_id"]
                deadline = time.time() + 5.0
                gated_ok = False
                while time.time() < deadline:
                    logs = json.loads(wait_http(f"http://127.0.0.1:{p_srv}/api/v1/jobs/logs?run_id={arid}"))
                    if any(s["step_id"] == "deploy" and s["status"] == "gated" for s in logs.get("steps", [])):
                        gated_ok = True
                        break
                    time.sleep(0.05)
                assert gated_ok, "expected deploy step to reach gated status"
                ap_res = k8d_post(p_srv, "/api/v1/jobs/approve", {"run_id": arid, "step_id": "deploy"})
                assert ap_res["approved"] is True, ap_res
                deadline = time.time() + 5.0
                done_ok = False
                while time.time() < deadline:
                    logs = json.loads(wait_http(f"http://127.0.0.1:{p_srv}/api/v1/jobs/logs?run_id={arid}"))
                    if logs.get("status") == "ok":
                        done_ok = True
                        break
                    time.sleep(0.05)
                assert done_ok, "expected gated async job to finish ok"

                long_job = {
                    "apiVersion": "kudanetes.io/v1alpha1",
                    "kind": "Job",
                    "name": "cancel-me",
                    "isolation": "local",
                    "steps": [{"id": "snooze", "command": "sleep 30"}],
                }
                st_c, cr = k8d_post_status(p_srv, "/api/v1/jobs/submit?async=1", long_job)
                assert st_c == 202, (st_c, cr)
                crid = cr["run_id"]
                time.sleep(0.1)
                ca_res = k8d_post(p_srv, "/api/v1/jobs/cancel", {"run_id": crid})
                assert ca_res["cancelled"] is True, ca_res
                c_logs = json.loads(wait_http(f"http://127.0.0.1:{p_srv}/api/v1/jobs/logs?run_id={crid}"))
                assert c_logs["status"] == "cancelled", c_logs

                sse_req = urllib.request.Request(f"http://127.0.0.1:{p_srv}/api/v1/events?stream=1")
                with urllib.request.urlopen(sse_req, timeout=3.0) as sr:
                    ct = sr.headers.get("Content-Type", "")
                    sbody = sr.read().decode()
                    assert "text/event-stream" in ct and "event: watch" in sbody and "data: [" in sbody, (ct, sbody[:200])

                # v0.2.0: Built-in MCP JSON-RPC 2.0 server (POST /mcp)
                m_init = k8d_post(p_srv, "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
                assert m_init["result"]["protocolVersion"] == "2024-11-05", m_init
                m_list = k8d_post(p_srv, "/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                assert len(m_list["result"]["tools"]) == 13, m_list
                m_stat = k8d_post(p_srv, "/mcp", {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "k8d_status", "arguments": {}}})
                assert m_stat["result"]["isError"] is False and "deltadb-v0.6.0" in m_stat["result"]["content"][0]["text"], m_stat
                m_ui = wait_http(f"http://127.0.0.1:{p_srv}/ui/jobs")
                assert "Raft Status" in m_ui and "Job Steps" in m_ui, m_ui[:200]
                m_mcp_ui = wait_http(f"http://127.0.0.1:{p_srv}/ui/mcp")
                assert "k8d_gateway_egress" in m_mcp_ui, m_mcp_ui[:200]

                # v0.3.0: Prometheus /metrics + Artifacts HTTP/MCP + Heartbeat + Cordon/Drain/Uncordon + CronJob
                met_txt = wait_http(f"http://127.0.0.1:{p_srv}/metrics")
                assert 'kudanetes_info{version="0.3.0"' in met_txt and "kudanetes_revision" in met_txt, met_txt[:300]
                k_met = wait_http(f"http://127.0.0.1:{p_w2}/metrics")
                assert "kudanetes_kudlet_up 1" in k_met, k_met

                areq = urllib.request.Request(
                    f"http://127.0.0.1:{p_srv}/api/v1/artifacts?key=rep1&run_id=r9&content_type=text%2Fplain",
                    data=b"artifact-payload-v3",
                    headers={"Content-Type": "text/plain", "X-Kudanetes-Token": tok},
                )
                ares = json.loads(urllib.request.urlopen(areq, timeout=5.0).read().decode())
                assert ares["ok"] is True and len(ares["digest"]) == 64, ares
                ablob = wait_http(f"http://127.0.0.1:{p_srv}/api/v1/artifacts/blob?key=rep1")
                assert ablob == "artifact-payload-v3", ablob
                m_art = k8d_post(p_srv, "/mcp", {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "k8d_get_artifact", "arguments": {"key": "rep1"}}})
                assert "artifact-payload-v3" in m_art["result"]["content"][0]["text"], m_art

                # Recursive subdirectory EUSB1 bundle test across suspend/wake
                deep_job = {
                    "apiVersion": "kudanetes.io/v1alpha1",
                    "kind": "Job",
                    "name": "deep-bundle",
                    "isolation": "oci",
                    "steps": [
                        {"id": "mk", "command": "mkdir -p src/sub && echo deep-v3 > src/sub/deep.txt"},
                        {"id": "rd", "command": "cat src/sub/deep.txt", "after": ["mk"]},
                    ],
                }
                dj = k8d_post(p_srv, "/api/v1/jobs/submit", deep_job)
                assert dj["status"] == "ok" and "deep-v3" in dj["stdout"], dj

                # Node heartbeat + cordon + drain + uncordon
                hb = k8d_post(p_srv, "/api/v1/nodes/heartbeat", {"node_id": "worker-2", "addr": f"127.0.0.1:{p_w2}", "capacity": 8, "isolation": "oci"})
                assert hb["ok"] is True, hb
                cd_r = k8d_post(p_srv, "/api/v1/nodes/cordon", {"node_id": "worker-2"})
                assert cd_r["ok"] is True and cd_r["status"] == "Cordoned", cd_r
                dr_r = k8d_post(p_srv, "/api/v1/nodes/drain", {"node_id": "worker-2"})
                assert dr_r["ok"] is True, dr_r
                uc_r = k8d_post(p_srv, "/api/v1/nodes/uncordon", {"node_id": "worker-2"})
                assert uc_r["ok"] is True and uc_r["status"] == "Ready", uc_r

                # CronJob fires autonomously via ServerTick
                k8d_post(p_srv, "/api/v1/apply", {"kind": "CronJob", "name": "e2e-cron", "interval_ms": 200, "command": "echo cron-v3-ok", "isolation": "local", "enabled": "true"})
                deadline = time.time() + 4.0
                cron_fired = False
                while time.time() < deadline:
                    crons = json.loads(wait_http(f"http://127.0.0.1:{p_srv}/api/v1/crons"))
                    if any(c["name"] == "e2e-cron" and c["runs_count"] >= 1 for c in crons):
                        cron_fired = True
                        break
                    time.sleep(0.1)
                assert cron_fired, "expected e2e-cron to fire autonomously"

                # Read-only symlinked ConfigMap manifests/ auto-sync + Service min_scale: 1
                ro_dir = os.path.join(tmp, "ro_cfg")
                ro_data = os.path.join(ro_dir, "..data")
                os.makedirs(ro_data)
                open(os.path.join(ro_data, "00-ro.yaml"), "w").write("---\nkind: WorkerPool\nname: ro-pool\nisolation: local\nwarm_target: 0\nmax_capacity: 4\n---\nkind: ActorTemplate\nname: min-tmpl\nimage: local\npool: ro-pool\n---\nkind: Service\nname: min-svc\ntemplate: min-tmpl\npool: ro-pool\nmin_scale: 1\nmax_scale: 4\n")
                ro_man = os.path.join(ro_dir, "manifests")
                os.makedirs(ro_man)
                os.symlink(os.path.join(ro_data, "00-ro.yaml"), os.path.join(ro_man, "00-ro.yaml"))
                os.chmod(ro_man, 0o555)
                try:
                    ro_cdir = os.path.join(ro_dir, "state")
                    ro_target = os.path.join(ro_cdir, ".eusocia", "cluster", "manifests")
                    os.makedirs(os.path.dirname(ro_target), exist_ok=True)
                    os.symlink(ro_man, ro_target)
                    run_cmd([k8d, "reconcile", "--dir", ro_cdir], check=True)
                    ro_pools = json.loads(run_cmd([k8d, "get", "--dir", ro_cdir, "-o", "json", "pools"], check=True).stdout)
                    assert any(p["name"] == "ro-pool" for p in ro_pools), ro_pools
                    ro_actors = json.loads(run_cmd([k8d, "get", "--dir", ro_cdir, "-o", "json", "actors"], check=True).stdout)
                    assert any(a["template"] == "min-tmpl" and a["state"] == "warm" for a in ro_actors), ro_actors
                finally:
                    os.chmod(ro_man, 0o755)
            finally:
                for pr in procs:
                    pr.terminate()
                for pr in procs:
                    try:
                        pr.wait(timeout=3)
                    except Exception:
                        pr.kill()

            # 5. v0.2.0: Airgapped OCI Egress Spool Bridge + Out-of-Band Secret Header Injection
            sec_env = os.environ.copy()
            sec_env["K8D_E2E_SECRET"] = "top-secret-token"
            eg_dir = os.path.join(tmp, "k8d_egress_oob")
            seen_auth = []

            class _AuthEchoH(http.server.BaseHTTPRequestHandler):
                def do_POST(self):
                    seen_auth.append(self.headers.get("Authorization", ""))
                    ln = int(self.headers.get("Content-Length", "0"))
                    data = self.rfile.read(ln)
                    body = json.dumps({"ok": True, "echo": data.decode()}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                def log_message(self, *args):
                    pass

            auth_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _AuthEchoH)
            auth_port = auth_srv.server_address[1]
            threading.Thread(target=auth_srv.serve_forever, daemon=True).start()
            try:
                eg_man = os.path.join(tmp, "eg_man.json")
                open(eg_man, "w").write(json.dumps({
                    "gateways": [{"name": "gw-oob", "allowlist": "127.0.0.1", "secrets": "Authorization:K8D_E2E_SECRET", "budget_micros": 1000, "spent_micros": 0}],
                    "pools": [{"name": "eg-pool", "isolation": "oci", "warm_target": 0, "max_capacity": 4, "status": "Ready"}],
                    "templates": [{"name": "eg-tmpl", "image": "local", "gateway": "gw-oob", "pool": "eg-pool", "idle_timeout_ms": 60000}],
                }))
                subprocess.run([k8d, "apply", "--dir", eg_dir, "-f", eg_man], env=sec_env, check=True, capture_output=True)
                eg_claim = json.loads(subprocess.run([k8d, "claim", "--dir", eg_dir, "--template", "eg-tmpl", "--pool", "eg-pool", "--format", "json"], env=sec_env, check=True, capture_output=True, text=True).stdout)
                eg_aid = eg_claim["actor_id"]
                eg_cmd = f"env | grep -q top-secret-token && exit 99; /bin/sh /run/k8d/egress/call POST http://127.0.0.1:{auth_port}/v1 300 hello"
                eg_ex = json.loads(subprocess.run([k8d, "exec", "--dir", eg_dir, "--format", "json", eg_aid, "--", "/bin/sh", "-c", eg_cmd], env=sec_env, check=True, capture_output=True, text=True).stdout)
                assert eg_ex["exit_code"] == 0 and "hello" in eg_ex["stdout"], eg_ex
                assert seen_auth == ["Bearer top-secret-token"], seen_auth
                gws_after = json.loads(run_cmd([k8d, "get", "--dir", eg_dir, "-o", "json", "gateways"], check=True).stdout)
                assert gws_after[0]["spent_micros"] == 300, gws_after
            finally:
                auth_srv.shutdown()

            # 6. v0.2.0: Persistent Container Session + gvisor missing-runsc diagnostic
            run_cmd([k8d, "session", "start", "--dir", kdir, kaid], check=True)
            s_ex1 = run_cmd([k8d, "session", "exec", "--dir", kdir, kaid, "--", "/bin/sh", "-c", "echo live-state > /tmp/sess.txt && echo ok"], check=True)
            assert "ok" in s_ex1.stdout, s_ex1.stdout
            s_ex2 = run_cmd([k8d, "session", "exec", "--dir", kdir, kaid, "--", "/bin/cat", "/tmp/sess.txt"], check=True)
            assert "live-state" in s_ex2.stdout, s_ex2.stdout
            run_cmd([k8d, "session", "stop", "--dir", kdir, kaid], check=True)

            gv_dir = os.path.join(tmp, "k8d_gv")
            gv_man = os.path.join(tmp, "gv.json")
            open(gv_man, "w").write(json.dumps({
                "pools": [{"name": "gv-pool", "isolation": "gvisor", "warm_target": 0, "max_capacity": 2, "status": "Ready"}],
                "templates": [{"name": "gv-tmpl", "image": "local", "pool": "gv-pool", "idle_timeout_ms": 60000}],
            }))
            run_cmd([k8d, "apply", "--dir", gv_dir, "-f", gv_man], check=True)
            gv_c = json.loads(run_cmd([k8d, "claim", "--dir", gv_dir, "--template", "gv-tmpl", "--pool", "gv-pool", "--format", "json"], check=True).stdout)
            gv_r = run_cmd([k8d, "exec", "--dir", gv_dir, gv_c["actor_id"], "--", "/bin/sh", "-c", "echo hi"])
            assert gv_r.returncode == 127 and "EUS5202" in gv_r.stdout, (gv_r.returncode, gv_r.stdout, gv_r.stderr)

            # 7. v0.2.0: 3-Node Autonomous Raft Failover + Incremental WAL + 307 Redirect
            rp1, rp2, rp3 = free_port(), free_port(), free_port()
            rtok = "raft-e2e-tok"
            rd1, rd2, rd3 = os.path.join(tmp, "r1"), os.path.join(tmp, "r2"), os.path.join(tmp, "r3")
            rprocs = []
            try:
                rprocs.append(subprocess.Popen([k8d, "server", "--dir", rd2, "--listen", f"127.0.0.1:{rp2}", "--token", rtok, "--node-num", "2", "--peer", f"127.0.0.1:{rp1}", "--peer", f"127.0.0.1:{rp3}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                rprocs.append(subprocess.Popen([k8d, "server", "--dir", rd3, "--listen", f"127.0.0.1:{rp3}", "--token", rtok, "--node-num", "3", "--peer", f"127.0.0.1:{rp1}", "--peer", f"127.0.0.1:{rp2}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                rprocs.append(subprocess.Popen([k8d, "server", "--dir", rd1, "--listen", f"127.0.0.1:{rp1}", "--token", rtok, "--node-num", "1", "--peer", f"127.0.0.1:{rp2}", "--peer", f"127.0.0.1:{rp3}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                for p in (rp1, rp2, rp3):
                    wait_http(f"http://127.0.0.1:{p}/healthz")
                time.sleep(0.4)

                # Apply on leader node-1 -> incremental WAL append to node-2 and node-3
                req_ap = urllib.request.Request(
                    f"http://127.0.0.1:{rp1}/api/v1/apply",
                    data=json.dumps({"kind": "WorkerPool", "name": "raft-pool-1", "isolation": "local", "warm_target": 0, "max_capacity": 4}).encode(),
                    headers={"Content-Type": "application/json", "X-Kudanetes-Token": rtok},
                )
                ap1 = json.loads(urllib.request.urlopen(req_ap, timeout=5.0).read().decode())
                assert ap1["applied"] == 1, ap1
                for fp in (rp2, rp3):
                    pools_f = json.loads(wait_http(f"http://127.0.0.1:{fp}/api/v1/pools"))
                    assert any(p["name"] == "raft-pool-1" for p in pools_f), (fp, pools_f)

                # Mutating POST to follower node-2 returns 307 pointing at node-1
                class _NoRedir(urllib.request.HTTPRedirectHandler):
                    def redirect_request(self, req, fp, code, msg, headers, newurl):
                        return None
                opener = urllib.request.build_opener(_NoRedir)
                req_f = urllib.request.Request(
                    f"http://127.0.0.1:{rp2}/api/v1/apply",
                    data=json.dumps({"kind": "WorkerPool", "name": "x", "isolation": "local"}).encode(),
                    headers={"Content-Type": "application/json", "X-Kudanetes-Token": rtok},
                )
                try:
                    opener.open(req_f, timeout=3.0)
                    raise AssertionError("expected 307 redirect from follower")
                except urllib.error.HTTPError as e:
                    assert e.code == 307 and f"127.0.0.1:{rp1}" in e.headers.get("Location", ""), (e.code, e.headers.get("Location"))

                # v0.3.0: Remote CLI --server pointing at Raft follower transparently follows 307 to leader
                cli_man = os.path.join(tmp, "cli_redir.yaml")
                open(cli_man, "w").write("---\nkind: WorkerPool\nname: cli-redir-pool\nisolation: local\nwarm_target: 0\nmax_capacity: 2\n")
                r_cli = run_cmd([k8d, "apply", "--server", f"127.0.0.1:{rp2}", "--token", rtok, "-f", cli_man], check=True)
                assert '"applied":1' in r_cli.stdout, r_cli.stdout
                pools_cli = json.loads(run_cmd([k8d, "get", "--server", f"127.0.0.1:{rp1}", "pools"], check=True).stdout)
                assert any(p["name"] == "cli-redir-pool" for p in pools_cli), pools_cli

                # Kill leader node-1 -> surviving quorum elects new leader autonomously
                rprocs[2].terminate()
                rprocs[2].wait(timeout=3)
                new_leader = None
                surv_follower = None
                deadline = time.time() + 4.5
                while time.time() < deadline:
                    s2 = json.loads(wait_http(f"http://127.0.0.1:{rp2}/api/v1/raft/status"))
                    s3 = json.loads(wait_http(f"http://127.0.0.1:{rp3}/api/v1/raft/status"))
                    if s2["role"] == "leader" and s2["term"] >= 2:
                        new_leader, surv_follower = rp2, rp3
                        break
                    if s3["role"] == "leader" and s3["term"] >= 2:
                        new_leader, surv_follower = rp3, rp2
                        break
                    time.sleep(0.1)
                assert new_leader is not None, "no new Raft leader elected after leader kill"

                req_ap2 = urllib.request.Request(
                    f"http://127.0.0.1:{new_leader}/api/v1/apply",
                    data=json.dumps({"kind": "WorkerPool", "name": "post-failover-pool", "isolation": "local", "warm_target": 0, "max_capacity": 4}).encode(),
                    headers={"Content-Type": "application/json", "X-Kudanetes-Token": rtok},
                )
                assert json.loads(urllib.request.urlopen(req_ap2, timeout=5.0).read().decode())["applied"] == 1
                pools_surv = json.loads(wait_http(f"http://127.0.0.1:{surv_follower}/api/v1/pools"))
                assert any(p["name"] == "post-failover-pool" for p in pools_surv), pools_surv
            finally:
                for pr in rprocs:
                    try:
                        pr.terminate()
                        pr.wait(timeout=3)
                    except Exception:
                        try:
                            pr.kill()
                        except Exception:
                            pass
        finally:
            unmount_all_overlays(tmp)

    print("ALL KUDANETES E2E TESTS PASSED")


if __name__ == "__main__":
    main()
