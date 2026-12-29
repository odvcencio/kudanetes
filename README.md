# Kudanetes (`k8d`)

A tiny, zero-GC, agent-native sandbox and job orchestrator written in **100% pure Kuda (`0.16.0`)** backed by **`deltadb@v0.6.0`** and **`shimu@v0.6.1`**. Zero Go, zero CGO, zero `containerd`, zero per-sandbox shims.

Instead of splitting state across `etcd` + PostgreSQL + Redis + Envoy + vector DB, Kudanetes collapses cluster state, secondary indexes, Raft replication, watch rings, and QJL capability routing into a single embedded ACID DeltaDB state plane inside one static sub-megabyte binary (`kudanetes` / `k8d`).

The name points to the control-loop model—worker pools, node agents (`kudlet`), jobs, services, and level-triggered reconciliation—not Kubernetes API compatibility. `k8d` defines its own declarative resource schema (`Gateway`, `WorkerPool`, `ActorTemplate`, `Service`, `SandboxClaim`), `kudanetes.io/v1alpha1` `Job` spec, and `kudanetes` / `k8d` CLI and HTTP API; existing Kubernetes manifests and `kubectl` do not target it.

## Key Capabilities
- **9-table DeltaDB state plane** (`ClusterNode`, `WorkerPool`, `ActorTemplate`, `Gateway`, `Actor`, `SandboxClaim`, `WorkflowRun`, `Checkpoint`, `Service`) with 7 secondary indexes, 256-slot watch ring, and atomic `TBS1` CRC-32C snapshots.
- **Raft replication & ballot-term safety** (`deltadb.raft` + `RaftBallotTerm` / `RaftGrantVote` strict leader-term descent + constant-time `X-Kudanetes-Token` auth).
- **4-tier kernel isolation**:
  - `oci`: direct rootless `/usr/bin/crun` OCI 1.0.2 containers (`PID=1`, cgroup v2 `linux.resources` with `--cgroup-manager=disabled` fallback, kernel airgap `network` namespace for any non-`*` allowlist).
  - `cells`: micro-runtime (`cells`).
  - `namespace`: unprivileged `/usr/bin/unshare`.
  - `local`: scrubbed `/usr/bin/env -i -C <ws>` sandbox.
- **Instant CoW `fork()`**: rootless `fuse-overlayfs` layers over content-addressed `EUSB1` immutable golden snapshots (automatic bundle-unpack fallback).
- **Zero-trust L7 egress gateway**: `POST /api/v1/egress/forward` enforces host allowlists (`403 EUS5102`), exact integer micro-USD budgets (`402 EUS5101`), watch auditing, and IPv4 HTTP/1.1 forwarding.
- **Content-addressed rootfs cache & OCI v2 puller**: `dir:`, `/`, `tar:`, `cell:`, and `oci://`/`http://`/`https://` (`kudanetes images pull|list`, `/kudlet/v1/image/put`).
- **Drop-in `manifests/` auto-sync**: multi-document YAML/`.k8d`/JSON loader with SHA-256 digest tracking applied automatically on boot and `reconcile`.
- **Concurrent `race` cancellation & DAG waves**: standalone `kudanetes.io/v1alpha1` `Job` JSON runner (`kudanetes submit`, `POST /api/v1/jobs/submit`) fanning out round-robin across local and remote `kudlet` agents (`/kudlet/v1/exec_async`, `/poll`, `/kill`) and killing losing `race` branches immediately.
- **Scale-to-zero `Service` mesh & wake-on-request**: transparent checkpoint restore on invoke and live cross-node actor migration.
- **Shimu SSR + partial-navigation UI**: `/ui`, `/ui/actors`, `/ui/gateways`, and `/ui/events` (`X-Shimu-Nav: 1`).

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

## Using Kudanetes as a Kuda Module

```toml
[dependencies]
kudanetes = "github.com/odvcencio/kudanetes@v0.1.0"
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
