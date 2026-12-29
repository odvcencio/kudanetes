# Kudanetes (`k8d`)

A tiny, zero-GC, agent-native sandbox and job orchestrator written in **100% pure Kuda (`0.16.0`)** backed by **`deltadb@v0.6.0`** and **`shimu@v0.6.1`**. Zero Go, zero CGO, zero `containerd`, zero per-sandbox shims.

Instead of splitting state across `etcd` + PostgreSQL + Redis + Envoy + vector DB, Kudanetes collapses cluster state, secondary indexes, Raft replication, watch rings, and QJL capability routing into a single embedded ACID DeltaDB state plane inside one static sub-megabyte binary (`kudanetes` / `k8d`).

The name points to the control-loop model—worker pools, node agents (`kudlet`), jobs, services, and level-triggered reconciliation—not Kubernetes API compatibility. `k8d` defines its own declarative resource schema (`Gateway`, `WorkerPool`, `ActorTemplate`, `Service`, `SandboxClaim`), `kudanetes.io/v1alpha1` `Job` spec, and `kudanetes` / `k8d` CLI and HTTP API; existing Kubernetes manifests and `kubectl` do not target it.

## Key Capabilities
- **12-table DeltaDB state plane** (`ClusterNode`, `WorkerPool`, `ActorTemplate`, `Gateway`, `Actor`, `SandboxClaim`, `WorkflowRun`, `Checkpoint`, `Service`, `JobStep`, `CronJob`, `Artifact`) with 10 secondary indexes, 256-slot watch ring, SSE streaming (`GET /api/v1/events?stream=1`), Prometheus metrics (`GET /metrics`), and atomic `TBS1` CRC-32C snapshots.
- **Autonomous Raft failover & incremental WAL** (`deltadb.raft` + `RaftBallotTerm` / `RaftGrantVote` strict leader-term descent, `250 ms` heartbeats, majority-quorum leader election, incremental JSON row-delta replication via `POST /api/v1/raft/append` with `TBS1` snapshot fallback, follower `307` leader redirects, and constant-time `X-Kudanetes-Token` / `Authorization: Bearer` auth).
- **5-tier kernel isolation**:
  - `gvisor`: `runsc` user-space kernel OCI sandbox (`--rootless --network=none|host`) for hostile multi-tenant workloads.
  - `oci`: direct rootless `/usr/bin/crun` OCI 1.0.2 containers (`PID=1`, cgroup v2 `linux.resources` with `--cgroup-manager=disabled` fallback, kernel airgap `network` namespace for any non-`*` allowlist).
  - `cells`: micro-runtime (`cells`).
  - `namespace`: unprivileged `/usr/bin/unshare`.
  - `local`: scrubbed `/usr/bin/env -i -C <ws>` sandbox.
- **Persistent warm container sessions & CRIU hook**: `kudanetes session start|exec|stop` (`POST /api/v1/actors/session`) keeps detached `crun` containers warm across calls, with CRIU checkpoint integration on suspend when `criu` is installed.
- **Instant CoW `fork()` & DAG workspace lineage**: rootless `fuse-overlayfs` layers over content-addressed `EUSB1` immutable golden snapshots; completed parallel wave branches and winning `race` overlays merge back into the job workspace for downstream DAG steps.
- **Airgapped egress bridge & out-of-band secret injection**: `HeaderName:ENV_VAR` bindings in `Gateway.secrets` are withheld from sandbox env/disk and injected out-of-band by `POST /api/v1/egress/forward` and the container-mounted `/run/k8d/egress/call` spool bridge (`403 EUS5102`, `402 EUS5101`, IPv4 HTTP/1.1 + `curl` DNS/HTTPS forwarding).
- **Event-driven async `Job` engine**: non-blocking `net.accept_timeout` control loop running autonomous `ReconcileOnce` ticks, `202 Accepted` async jobs (`POST /api/v1/jobs/submit?async=1`), per-step retries, timeouts, approval gates (`kudanetes approve`), cancellation (`kudanetes cancel`), and step logs (`kudanetes logs`).
- **Built-in MCP server (`POST /mcp`)**: authenticated JSON-RPC 2.0 endpoint exposing 13 tools (`k8d_status`, `k8d_claim_sandbox`, `k8d_fork_sandbox`, `k8d_exec_sandbox`, `k8d_suspend_sandbox`, `k8d_call_service`, `k8d_submit_job`, `k8d_job_logs`, `k8d_cancel_job`, `k8d_gateway_egress`, `k8d_put_artifact`, `k8d_get_artifact`, `k8d_drain_node`).
- **Node maintenance, heartbeats & `Service` autoscaling**: periodic `kudlet` heartbeats (`POST /api/v1/nodes/heartbeat`), zero-downtime `cordon`/`uncordon`/`drain` (`POST /api/v1/nodes/*`), `Service` `min_scale` pre-warming, and remote `--server` CLI mode with automatic `307` Raft follower redirects.
- **Native `CronJob`s & content-addressed `Artifact` store**: periodic scheduled jobs (`kind: CronJob`) and SHA-256 artifact blobs (`POST/GET /api/v1/artifacts`, `kudanetes artifacts`).
- **Recursive `EUSB1` workspace bundles & read-only `ConfigMap` sync**: nested subdirectory bundling (depth `<= 4`, traversal-safe unpacking) and symlink-aware `manifests/` auto-sync tracking digests in `<cluster_dir>/manifest_state/`.
- **Content-addressed rootfs cache & OCI v2 puller**: `dir:`, `/`, `tar:`, `cell:`, and `oci://`/`http://`/`https://` (`kudanetes images pull|list`, `/kudlet/v1/image/put`).
- **Drop-in `manifests/` auto-sync**: multi-document YAML/`.k8d`/JSON loader with SHA-256 digest tracking applied automatically on boot and `reconcile`.
- **Scale-to-zero `Service` mesh & wake-on-request**: transparent checkpoint restore on invoke and live cross-node actor migration.
- **Shimu SSR + partial-navigation UI**: `/ui`, `/ui/actors`, `/ui/jobs`, `/ui/gateways`, `/ui/mcp`, and `/ui/events` (`X-Shimu-Nav: 1`).

## Quickstart

```sh
./scripts/build.sh
./dist/kudanetes version
./dist/kudanetes doctor
./dist/kudanetes self-check

# Declarative YAML manifests & rootless OCI sandboxes
./dist/kudanetes apply -f examples/cluster.yaml
./dist/kudanetes claim --template oci-coder --pool oci-pool
./dist/kudanetes exec <actor-id> -- /bin/sh -c 'echo pid=$$ && ip link'
./dist/kudanetes fork <actor-id> --id branch-1
./dist/kudanetes call coder-svc -- /bin/sh -c 'echo hello'

# Submit standalone DAG or speculative race jobs
./dist/kudanetes submit -f examples/hello-job.json

# Multi-node control plane + Raft follower + remote kudlet OCI agent
./dist/kudanetes server --listen 127.0.0.1:6443 --token SECRET --node-num 1 --peer 127.0.0.1:6444
./dist/kudanetes server --listen 127.0.0.1:6444 --token SECRET --node-num 2
./dist/kudanetes agent --server 127.0.0.1:6443 --listen 127.0.0.1:7896 --node-id worker-1 --isolation oci --token SECRET

# Cross-compile static linux/amd64 + linux/arm64 release binaries
./scripts/package-release.sh
```

## Deploying on Kubernetes (Helm & Kustomize)

See [docs/kubernetes.md](docs/kubernetes.md) for the full guide, isolation tier matrix, and out-of-band Secret wiring.

```sh
helm install kudanetes ./deploy/helm/kudanetes \
  --namespace kudanetes-system --create-namespace \
  --set auth.token="$(openssl rand -hex 24)"
# or with Kustomize:
kubectl apply -k deploy/kubernetes
```

## Using Kudanetes as a Kuda Module

```toml
[dependencies]
kudanetes = "github.com/odvcencio/kudanetes@v0.3.0"
```

```kuda
import kudanetes.cluster
```

Workflow compilers such as [Eusocia](https://github.com/odvcencio/eusocia) target Kudanetes cleanly via `eusocia emit --target kudanetes` / `eusocia run --cluster`.

## Verify

```sh
./scripts/build.sh
kuda build --no-cache -o /tmp/kudanetes-unit-tests tests/unit_test.kd && /tmp/kudanetes-unit-tests
python3 tests/e2e_test.py --binary ./dist/kudanetes
./scripts/package-release.sh
```

## License

MIT — see [LICENSE](LICENSE).
