# Deploying Kudanetes (`k8d`) on Kubernetes

While Kudanetes (`k8d`) has its own resource model, `kudanetes.io/v1alpha1` `Job` spec, and HTTP/MCP API (it is not a Kubernetes API or `kubectl` drop-in), teams running GKE, EKS, AKS, `kind`, or `k3s` can deploy `k8d` **on top of Kubernetes** as a high-density agent sandbox and job substrate.

Deploying `k8d` inside Kubernetes keeps high-churn agent state, CoW workspace `fork()`s, speculative `race` cancellation, exact micro-USD L7 egress metering, and the built-in `POST /mcp` server inside Kudanetes's embedded DeltaDB + Raft state plane instead of hammering cluster `etcd`.

## Architecture

- **`k8d-server` (`StatefulSet`, default 3 replicas)**: autonomous Raft control-plane quorum backed by a headless `k8d-raft` Service and per-replica `ReadWriteOnce` PVCs (`/var/lib/kudanetes`). Followers automatically forward/redirect mutating writes (`307 Temporary Redirect`) to the current leader and sync incrementally via `POST /api/v1/raft/append` (with `TBS1` snapshot fallback).
- **`k8d-api` (`Service`, port `6443`)**: REST API, SSE watch stream (`/api/v1/events?stream=1`), built-in MCP server (`POST /mcp`), and Shimu SSR Control Plane UI (`/ui`, `/ui/jobs`, `/ui/mcp`).
- **`k8d-kudlet` (`DaemonSet` or `Deployment`, port `7896`)**: sandbox worker fleet registering automatically with `k8d-api` and executing isolated workloads across `namespace`, `oci`, `gvisor`, or `local` tiers.
- **`manifests/` ConfigMap**: mounted read-only at `/var/lib/kudanetes/.eusocia/cluster/manifests` and auto-synced by SHA-256 digest on boot and every reconcile tick.

## Quickstart with Helm v3

```sh
# 1. Build multi-arch release binaries & container image (optional if using published GHCR image)
kuda run build.kd -- release
docker build -t ghcr.io/odvcencio/kudanetes:v0.21.0 .

# 2. Install Kudanetes (3-node HA Raft + kudlet DaemonSet)
helm install kudanetes ./deploy/helm/kudanetes \
  --namespace kudanetes-system --create-namespace \
  --set auth.token="$(openssl rand -hex 24)" \
  --set gatewaySecrets.K8D_API_KEY="$OPENAI_API_KEY"

# 3. Verify health, Raft status, and built-in MCP server
kubectl -n kudanetes-system port-forward svc/kudanetes-api 6443:6443
curl -s http://127.0.0.1:6443/healthz
curl -s http://127.0.0.1:6443/api/v1/raft/status
```

### Selecting Isolation Tiers

| Tier | Helm Values | When to Use |
| --- | --- | --- |
| `namespace` (default) | `--set worker.isolation=namespace` | Standard unprivileged Kubernetes pods with zero elevated privileges |
| `cell` | `--set worker.isolation=cell` | Native Kuda Landlock ABI sandbox tier |
| `oci` (`crun` + CoW `fuse-overlayfs`) | `--set worker.isolation=oci --set worker.enableFuse=true` | Nested rootless OCI containers with instant `fuse-overlayfs` workspace `fork()` |
| `gvisor` (`runsc`) | `--set worker.kind=Deployment --set worker.isolation=gvisor --set worker.runtimeClassName=gvisor` | Multi-tenant untrusted agent code execution using gVisor user-space kernel sandboxes |
| `local` | `--set worker.isolation=local` | Trusted internal CI / workflow steps with scrubbed `env -i` sandboxes |

## Quickstart with Kustomize

```sh
# Edit deploy/kubernetes/secret.yaml first with real tokens, then:
kubectl apply -k deploy/kubernetes
kubectl -n kudanetes-system get pods,svc,pvc
```

## Out-of-Band Secret Injection

Store upstream LLM / API credentials in Kubernetes `Secret` keys (configured via `gatewaySecrets` or `auth.existingSecret`) and reference them in a `Gateway` manifest with `HeaderName:ENV_VAR` syntax:

```yaml
kind: Gateway
name: llm-gw
allowlist: "api.openai.com,api.anthropic.com"
secrets: "Authorization:K8D_API_KEY"
budget_micros: 50000000
```

Kudanetes **withholds** any `HeaderName:ENV_VAR` binding from sandbox environment variables and filesystems. Inside an airgapped container, calls made through `/run/k8d/egress/call` cross the host spool bridge where `k8d` enforces the host allowlist (`403 EUS5102`), charges exact integer micro-USD budgets (`402 EUS5101`), and injects `Authorization: Bearer ...` out-of-band.
