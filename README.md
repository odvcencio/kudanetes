# Kudanetes (`k8d`) — The Anti-K8s Orchestrator

A tiny, zero-GC, agent-native sandbox, container registry, and job orchestrator written in **100% pure Kuda (`0.21.0`)** backed by **`deltadb@v0.8.0`** and **`shimu@v0.8.1`**. Zero Go, zero CGO, zero `.sh`, zero `.py`, zero `containerd`, zero Docker, zero `/usr/bin/tar`, zero `/usr/bin/curl`.

Instead of splitting state across `etcd` + PostgreSQL + Redis + Envoy + vector DB, Kudanetes collapses cluster state, secondary indexes, Raft replication, watch rings, and QJL capability routing into a single embedded ACID DeltaDB state plane inside one static sub-megabyte binary (`kudanetes` / `k8d`).

The name points to the control-loop model—worker pools, node agents (`kudlet`), jobs, services, and level-triggered reconciliation—not Kubernetes API compatibility. `k8d` defines its own declarative resource schema (`Gateway`, `WorkerPool`, `ActorTemplate`, `Service`, `SandboxClaim`), `kudanetes.io/v1alpha1` `Job` spec, and `kudanetes` / `k8d` CLI and HTTP API; existing Kubernetes manifests and `kubectl` do not target it.

## Key Capabilities
- **Non-Blocking Reactor, Cloud Functions, CoW Volumes, Identity Service Mesh, GPU Leasing & K8s YAML Import (`v0.21.0`)**:
  - **Parked-Connection Reactor (`cluster/reactor.kd`)**: keeps DeltaDB single-writer while parking up to 32 slow synchronous local jobs on `async_jobs` so `/healthz`, 9P, Factotum, and fast jobs never stall.
  - **Cloud Functions (`cluster/functions.kd`, `k8d fn <deploy|list|invoke|traffic|stats|rm>`)**: immutable revisions (4-slot ring with transactional validate-before-mutate & save rollback), persisted modulo-100 canary `traffic_cursor`, scale-to-zero + wake-on-request, CloudEvents 1.0 headers (`CE_TYPE`/`CE_SOURCE`/`CE_ID`), optional secrets/volumes/service-mesh/GPU bindings, and federated spillover (failing closed on local-only state).
  - **CoW Snapshot Volumes (`cluster/volumes.kd`, `k8d vol <create|list|put|get|snapshot|clone|sync|rm>`)**: recursive attach/detach write-back with error propagation, fail-closed `pack_dir_to_bundle_checked` snapshots (rejecting >128 files / depth >4 / overflow / unreadable files), path-traversal rejection, ACL gates, and remote `--server` HTTP/PQ-mTLS routing.
  - **Identity-Routed PQ Service Mesh (`cluster/svc_mesh.kd`, `k8d svc-mesh <register|list|call|rm>`)**: strict `require_mtls` enforcement (even for admin callers over plaintext), CN allowlists, HTTP/function/federated targets, and remote `--server` routing.
  - **Native GPU Leasing (`cluster/gpu.kd`, `k8d gpu`)**: probes `/dev/nvidia*`, `/dev/kfd`, and `/sys/class/drm` directly (explicit `K8D_SIMULATED_GPUS=1..8` for CI), atomic exclusive leasing & rollback, strict `ParseJobSpecJSON` validation (`0..8`, rejecting negative/non-integer/out-of-range), and `StepAliases` propagating leased real device paths into async OCI `config.json`.
  - **Pure Compile-Time K8s YAML Bridge (`cluster/k8s_import.kd`, `k8d import k8s <file> [--apply] [--skip-secrets]`)**: zero-capability YAML translation (Deployment/Job/CronJob/Secret, redacted secrets, handles missing trailing newline); `--apply` fails closed on redacted secrets (unless `--skip-secrets`) and any apply/persistence error.
  - **Battle-Test Fixes & 12 Formal Proofs (`tests/verify_ingress.kd`)**: fixed slot leak in `ReleaseJobActor`, serialized PKI startup race (reaping stale `.init.lock` before complete-file check), fed execution refund `422`, negotiated `pq_group` on `/healthz`, RFC 9110 `426 Upgrade Required` via Kuda `0.21.0` (also bringing RFC 7301 ALPN/mTLS and `std.plan9` symlink refusal `P9_ELOOP`), and 12/12 non-tautological `kuda verify` proofs.
- **Zero-Trust Post-Quantum Federated Compute (`v0.20.0`)**:
  - Configurable cluster identity (`--cluster-id`, `--region`, `--tier`, `--cost-micros`), multi-CA trust bundle (`PkiTrustBundlePem()`), and confused-deputy-proof multi-CA RBAC (`PeerIssuerCommonName` verified against local `PkiCaCn()` so a peer-signed `CN=k8d-admin` is never granted local admin).
  - Mutual CA peering (`k8d fed peer|peers|remove|status|probe|dispatch|pull-artifact`), Hybrid PQ `X25519MLKEM768` probing, formally proved `FedPlacementGate` and `FedEscrowGate` (`tests/verify_ingress.kd` 7/7 PROVED), short-lived single-use delegated SPIFFE SVIDs (wiped and revoked in CRL immediately after dispatch), exact micro-USD escrow (`402 EUS5101`), zero-hop federated artifact pull, 9P `/fed/{peers,capacity,ctl}`, 22-tool MCP (`k8d_fed_peers`, `k8d_fed_dispatch`), and Prometheus federation counters.
- **Vault-Sealed PKI, Auto-Unseal, Live Rotation, CRL, Zero-Token `k8d join` & Per-Actor SPIFFE SVIDs (`v0.19.0`)**:
  - **Vault-sealed PKI & auto-unseal (`cluster/pki.kd`, `cluster/vault.kd`)**: `VaultInit` re-encrypts `.k8d/pki/{ca.key,server.key}` as `v1:enc:...` under the Vault MEK; `VaultSeal` wipes `g_pki_vault` (failing closed `503` on `/api/v1/ca/issue` and refusing new mTLS handshakes); `VaultUnseal` restores PKI seamlessly. Set `KUDANETES_AUTO_UNSEAL_KEY` (64-char hex) or `KUDANETES_AUTO_UNSEAL_FILE` (`0600`) to enable ChaCha20-Poly1305 MEK auto-unseal across restarts.
  - **Live cert rotation & DeltaDB CRL (`cert_revocations`, slot 16 of 16)**: `POST /api/v1/ca/rotate` (`k8d ca rotate [--ttl-sec N] [--revoke-old]`) swaps the active server certificate and `"server-tls"` key live with zero restart. `POST /api/v1/ca/revoke` (`k8d ca revoke --sha256 <hex>`) persists revoked certificate SHA-256 digests in DeltaDB `cert_revocations` (`TBS1` + Raft replication) and enforces live revocation on every mTLS handshake (`401 {"error":"certificate revoked"}`). Read CRL via `GET /api/v1/ca/crl`, `k8d ca crl`, or 9P2000.L `/ca/crl`. Formally verified via `CrlDecisionGate` in `tests/verify_ingress.kd`.
  - **Zero-token `k8d join` & encrypted mTLS `kudlet` agents**: `POST /api/v1/ca/join-token` (`k8d ca join-token`) mints one-time 64-char hex join tokens; `k8d join --server <addr> --node-id <id> --join-token <tok> --dir <dir> [--listen <addr>]` exchanges the token via `POST /api/v1/cluster/join`, generates PQ mesh keys, writes `0600` mTLS keys under `<dir>/.k8d/pki/`, and launches an encrypted Hybrid PQ mTLS `kudlet` agent with zero bearer token.
  - **Per-actor short-lived SPIFFE SVIDs (`cluster/factotum_sock.kd`)**: `LeaseCreate` mints a 3600s P-256 SVID (`CN=spiffe://k8d.local/actor/<actor_id>`) sealed inside the actor's scoped `factotum.sock` `"svid"` slot; `LeaseRevokeWithTable` automatically revokes its SHA-256 in DeltaDB `cert_revocations`.
  - **Reproducible `kuda.lock` closure**: Test suites are named `tests/unit_suite.kd` and `tests/e2e_suite.kd`; `kuda.lock` is committed and verified on every CI run via `kuda lock --verify`.
- **Zero-Config Keyless Hybrid PQ mTLS by Default (`cluster/pki.kd`, `v0.18.0`)**:
  - **`k8d up` / `k8d server`** auto-initializes `<dir>/.k8d/pki/{ca.pem,ca.key,server.crt,server.key,client.crt,client.key}` (`0600` on private keys, CA and server P-256 scalars sealed into `std.factotum` and wiped from memory immediately), multiplexes `X25519MLKEM768` (`0x11EC`) mTLS and HTTP/1.1 on the control-plane port, enforces CN-based RBAC (`k8d-admin`/`admin*` -> admin; other CNs -> worker, `403` on admin routes), and exposes `GET /api/v1/ca/cert`, `GET /api/v1/ca/status`, admin-only `POST /api/v1/ca/issue`, and 9P2000.L `/ca/cert`. Pass `--mtls-only` to reject plaintext HTTP with `426 Upgrade Required` (or `--no-mtls` to opt out).
  - **`k8d ca <status|cert|issue|join-token|revoke|crl|rotate>`** manages cluster PKI and issues leaf certificates keylessly via `std.factotum`; `k8d` CLI commands auto-discover `<dir>/.k8d/pki/` and speak Hybrid PQ mTLS by default (override with `--ca`/`--cert`/`--key` or `--no-mtls`).
  - **`k8d ingress`** auto-enables mTLS when `<dir>/.k8d/pki/ca.pem` exists (or `--client-ca <pem>` is passed), proves its fail-closed `MtlsPolicyGate` and `CrlDecisionGate` in `tests/verify_ingress.kd`, strips client-supplied `X-Kudanetes-Peer-CN`/`X-Kudanetes-mTLS` headers, and injects verified identity headers upstream.
- **Keyless Hybrid PQ TLS 1.3 Ingress & Post-Quantum Zero-Trust UDP Mesh (`cluster/ingress.kd`, `cluster/mesh.kd`, `v0.17.0`)**:
  - **`k8d ingress`**: terminates `X25519MLKEM768` (`0x11EC`) TLS 1.3 with the P-256 private key locked inside `std.factotum` (raw key zeroed out of ingress process memory before accepting traffic; supports `--factotum-sock`), mints self-signed X.509 v3 PEM certs (`--cert-out`), enforces a formally verified fixed-window `IngressRateLimiter` (`kuda verify tests/verify_ingress.kd` -> `PROVED`, returning `429`), and supports live-editable routes over 9P2000.L (`/ingress/routes` & `/ingress/ctl`) and authenticated HTTP (`GET/POST /api/v1/ingress/routes`).
  - **`k8d mesh <keygen|listen|ping>`**: zero-trust post-quantum UDP mesh built directly on `std.mesh` (`X25519 + ML-KEM-768 + ML-DSA-65 + ChaCha20-Poly1305` + proved `ReplayWindow`), storing `0600` private keys in `<dir>/.k8d/mesh.key`, authenticating peers via ML-DSA-65 fingerprints, and exposing `GET /api/v1/mesh/status`.
- **16-table DeltaDB state plane** (`ClusterNode`, `WorkerPool`, `ActorTemplate`, `Gateway`, `Actor`, `SandboxClaim`, `WorkflowRun`, `Checkpoint`, `Service`, `JobStep`, `CronJob`, `Artifact`, `Webhook`, `RegistryManifest`, `Secret`, `CertRevocation`) with 11 secondary indexes, 256-slot watch ring, **128-slot typed real-time cluster event stream** (`GET /api/v1/events` with `?since=`, `?limit=`, `?format=json`, and SSE `?stream=1` / `Accept: text/event-stream` emitting `job.submitted`, `job.completed`, `job.failed`, `actor.suspended`, `actor.resumed`, `actor.forked`, `image.pushed`, `image.deleted`, `image.gc`, `snapshot.restored`, `secret.set`, `secret.deleted`, `node.not_ready`; `k8d events [--limit N] [--since ID] [--follow|-f] [--json]`), Prometheus metrics (`GET /metrics` incl. `kudanetes_events_total`, `kudanetes_registry_images_total`, and `kudanetes_secrets_total`), and atomic `TBS1` CRC-32C snapshots.
- **Real Vault Mode, Versioned Rotation & Transit Engine (`cluster/vault.kd`, `v0.16.0`)**: ChaCha20-Poly1305 MEK-wrapped master key with Shamir M-of-N unseal shares stored in `<dir>/.k8d/vault.json` (never plaintext MEK; active MEK lives ONLY in memory and zeroes on seal). Admin routes: `POST /api/v1/vault/init`, `POST /api/v1/vault/unseal`, `POST /api/v1/vault/seal`, `GET /api/v1/vault/status`, `POST /api/v1/secrets/rotate`, and `POST /api/v1/factotum/transit/{encrypt,decrypt,rewrap}`. While sealed, all secret/factotum/transit endpoints fail closed with `503 {"error":"vault sealed"}` and `factotum.sock` fails closed with `P9_EACCES`. CLI: `k8d vault <init|unseal|seal|status>`, `k8d secret rotate <name> <val>`, and `k8d secret transit <encrypt|decrypt|rewrap> <name> <data> [--aad <aad>]`.
- **Per-Actor Scoped `factotum.sock` Leases & OCI Socket Bind-Mounts (`cluster/factotum_sock.kd`, `cluster/oci.kd`)**: 16-slot fixed `FactotumLease` table backed by `std.factotum.HandleFrameScoped` (`PolicyScope` + TTL expiry + `factotum.audit` events with zero raw key leaks). Both `crun` OCI and `gVisor` (`runsc`) bundles bind-mount `factotum.sock` -> `/run/k8d/factotum.sock` (`KUDANETES_FACTOTUM_SOCK`) and `k8d.9p.sock` -> `/run/k8d/k8d.9p.sock` (`KUDANETES_P9_SOCK`) whenever present.
- **Supervised `Service` Health Probes & Zero-Downtime Rolling Updates (`cluster/controller.kd`)**: `ProbeServicesOnce` monitors `min_scale > 0` services on `NotReady`/missing nodes or missing workspaces and triggers automatic replacement with `service.restarted` events; `k8d rollout <service> --image <img_ref>` (`POST /api/v1/services/rollout`) spawns replacement warm actors before terminating old actors and emits `service.rolled_out`.
- **Scoped Workload Secrets & Redaction (`secrets`, slot 15 of 16)**: admin-only `GET /api/v1/secrets` (metadata `{name, namespace, value_sha256, updated_ms}` only — raw values are never exposed), `POST /api/v1/secrets`, and `DELETE /api/v1/secrets/<name>` (`204 No Content`), plus `k8d secret <set|list|delete|rotate|transit>` (supporting `--from-env <VAR>` and `--ns <ns>`). `Job` specs reference up to 8 names in `"secrets": [...]`; values are injected into step env vars and every occurrence (length `>= 4`) is scrubbed to `[REDACTED]` before persisting to `job_steps` or returning output/logs.
- **Built-in OCI Distribution Spec v2 Registry (`/v2/`) & Pure-Kuda USTAR Image Packer**: content-addressed blobs under `<cluster_dir>/registry/blobs/sha256/<hex>`, unbounded streaming `GET` via `std.http.SendFileStream` and chunked uploads (`POST`/`PATCH`/`PUT` in `512 KiB` chunks + `400 DIGEST_INVALID`), manifest `PUT`/`GET`/`HEAD`/`DELETE`, `/v2/_catalog`, `/v2/<repo>/tags/list`, registry GC (`k8d image gc [--dry-run] [--format json|text]`), zero-network-hop `local://<repo>:<tag>` resolution with **multi-node worker pull-through** (workers with empty local caches automatically pull manifests via `std.http.Do` and stream layer blobs from the control plane's `/v2/` via `std.http.DoToFile` using scoped read-only worker tokens), and `k8d image <pack|push|ls|rm|gc>` preserving exact POSIX permission bits (`mode & 0o7777`) via Kuda's `fs.mode` with zero Docker and zero `/usr/bin/tar`.
- **Headache-free "Anti-K8s" Operational UX**: `k8d up [--detach|-d]` auto-probes isolation (`cell` > `oci` > `namespace` > `local`), auto-generates a cluster token in `<dir>/.k8d/token` (or `--no-auth`), writes `<dir>/.k8d/endpoint` for zero-flag client auto-discovery (bypass with `--local`), optionally daemonizes cleanly with PID tracking in `<dir>/.k8d/server.pid` and logs in `<dir>/.k8d/server.log`, seeds local defaults, and serves Control Center (`/ui`), Events UI (`/ui/events`), Registry UI (`/ui/registry`), OCI Registry (`/v2/`), and MCP (`/mcp`); `k8d down [--dir <dir>]` cleanly stops the daemon (SIGTERM with SIGKILL fallback) while preserving `state.tbs1`, `.k8d/token`, and registry blobs; `k8d backup <out.tbs1>` and `k8d restore <in.tbs1>` perform atomic crash-consistent `TBS1` snapshot backup and live restore via admin-only `GET /api/v1/snapshot` and `POST /api/v1/snapshot/restore` (or `--local`); `k8d init [dir]` scaffolds a starter project; `k8d top [--dir <dir>] [--server <addr>] [--token <tok>] [--local] [--json]` prints a concise single-screen overview (endpoint/mode, nodes, warm/active actors, jobs, registry images, recent events); `k8d events [--limit N] [--since ID] [--follow|-f] [--json]` tails cluster events; `k8d exec <actor_id> [--dir <dir>] [--server <addr>] [--token <tok>] [--local] [--json] -- <cmd...>` runs one-shot commands inside an actor's CoW workspace via admin-only `POST /api/v1/actors/exec` (propagating stdout/stderr and exit code); `k8d logs <run_id> --follow|-f` streams step logs; `k8d ps` prints cluster + registry state; `k8d run -- <cmd...>` runs one-liner jobs with zero YAML.
- **Real host-side `AF_UNIX` L7 egress server, optional userns isolation, kernel `setrlimit` ceilings & per-exec Landlock confinement**: `egress.sock` serves non-blocking L7 egress requests before falling back to file spool; `k8d _cell-exec` optionally calls `proc.cell_spaces(airgap)` when `KUDANETES_CELL_UNSHARE=1` (falling back gracefully to Landlock-only with a warning if the host disables unprivileged user namespaces), enforces optional `Job` `"limits"` (`cpu_sec` -> `RLIMIT_CPU`, `fsize_mb` -> `RLIMIT_FSIZE`, `nofile` -> `RLIMIT_NOFILE`, `mem_mb` -> `RLIMIT_AS`) via Kuda's `proc.cell_limit(resource, ceiling)` (`KUDANETES_CELL_RLIMIT_*` env vars), and applies irreversible Landlock rules inside the spawned child process only (RW inside `<ws>`, RO+X on system paths). `k8d doctor` / `GET /api/v1/doctor` reports `userns_available`.
- **Autonomous Raft failover & incremental WAL** (`deltadb.raft` + `RaftBallotTerm` / `RaftGrantVote` strict leader-term descent, `250 ms` heartbeats, majority-quorum leader election, incremental JSON row-delta replication via `POST /api/v1/raft/append` with `TBS1` snapshot fallback, follower `307` leader redirects, and constant-time `X-Kudanetes-Token` / `Authorization: Bearer` auth).
- **7-tier kernel isolation**:
  - `sealed`: compiler-verified ELF64 `.kuda.seal` binaries (`std.plan9.VerifyElfSeal`, SHA-256 digest checked fail-closed with exit code `71`, `/net` blocked on airgapped gateways, read-only Landlock `<ws>` when no `/fs` write capability is declared; reported as `"sealed_runtime": true` in `k8d doctor`).
  - `gvisor`: `runsc` user-space kernel OCI sandbox (`--rootless --network=none|host`) for hostile multi-tenant workloads.
  - `oci`: direct rootless `/usr/bin/crun` OCI 1.0.2 containers (`PID=1`, cgroup v2 `linux.resources` with `--cgroup-manager=disabled` fallback, kernel airgap `network` namespace for any non-`*` allowlist).
  - `cell` / `cells`: native Kuda Landlock ABI tier / micro-runtime (`cells`).
  - `namespace`: unprivileged `/usr/bin/unshare`.
  - `local`: scrubbed `/usr/bin/env -i -C <ws>` sandbox.
- **Persistent warm container sessions & CRIU hook**: `kudanetes session start|exec|stop` (`POST /api/v1/actors/session`) keeps detached `crun` containers warm across calls, with CRIU checkpoint integration on suspend when `criu` is installed.
- **Instant CoW `fork()` & DAG workspace lineage**: rootless `fuse-overlayfs` layers over content-addressed `EUSB1` immutable golden snapshots; completed parallel wave branches and winning `race` overlays merge back into the job workspace for downstream DAG steps.
- **Airgapped egress bridge & out-of-band secret injection**: `HeaderName:ENV_VAR` bindings in `Gateway.secrets` are withheld from sandbox env/disk and injected out-of-band by `POST /api/v1/egress/forward` and the container-mounted `/run/k8d/k8d egress-call` bridge (`403 EUS5102`, `402 EUS5101`, pure-Kuda HTTP/1.1 + `std.https` TLS 1.3 forwarding with zero `/usr/bin/curl`).
- **HMAC-SHA256 webhook ingress**: `POST /api/v1/webhooks/<name>` authenticates `X-Hub-Signature-256` / `X-Kudanetes-Signature-256` in constant time against `os.env(secret_env)` and enqueues async `Job`s (`GET /api/v1/webhooks` lists triggers).
- **Event-driven async `Job` engine**: non-blocking `net.accept_timeout` control loop running autonomous `ReconcileOnce` ticks, `202 Accepted` async jobs (`POST /api/v1/jobs/submit?async=1`), per-step retries, timeouts, approval gates (`kudanetes approve`), cancellation (`kudanetes cancel`), and step logs (`kudanetes logs`).
- **Pure-Kuda HTTP/1.1 client (`std.http.Do` / `std.http.DoToFile` / `std.http.ResponseHeader`)**: control-plane and worker RPCs use `std.http.Do` and `std.http.ResponseHeader` (`cluster/agent.kd`), and streaming `/v2/` blob pull-through uses `std.http.DoToFile` (`cluster/rootfs.kd`) with atomic temp-file promotion and zero raw socket boilerplate.
- **Built-in MCP server (`POST /mcp`)**: authenticated JSON-RPC 2.0 endpoint exposing 30 tools (`k8d_status`, `k8d_claim_sandbox`, `k8d_fork_sandbox`, `k8d_exec_sandbox`, `k8d_suspend_sandbox`, `k8d_call_service`, `k8d_submit_job`, `k8d_job_logs`, `k8d_cancel_job`, `k8d_gateway_egress`, `k8d_put_artifact`, `k8d_get_artifact`, `k8d_drain_node`, `list_webhooks`, `list_registry_images`, `run_oneshot_job`, `get_cluster_events`, `exec_in_actor`, `list_secrets`, `list_cron_jobs`, `k8d_fed_peers`, `k8d_fed_dispatch`, `k8d_fn_deploy`, `k8d_fn_invoke`, `k8d_fn_traffic`, `k8d_vol_list`, `k8d_vol_snapshot`, `k8d_svc_mesh_list`, `k8d_gpu_list`, `k8d_import_k8s`).
- **Node maintenance, heartbeats, liveness eviction & `Service` autoscaling**: periodic `kudlet` heartbeats (`POST /api/v1/nodes/heartbeat`), automatic eviction of stale non-local worker nodes (`NotReady` + `node.not_ready` event after `KUDANETES_NODE_TIMEOUT_MS`, default `30000 ms`, skipped by scheduler placement), zero-downtime `cordon`/`uncordon`/`drain` (`POST /api/v1/nodes/*`), `Service` `min_scale` pre-warming, and remote `--server` CLI mode with automatic `307` Raft follower redirects.
- **Live 9P2000.L Cluster Filesystem (`cluster/p9_server.kd`, `std.plan9`)**: `k8d server --p9 <addr|unix:path>` (auto-enabled on `unix:<dir>/.k8d/k8d.9p.sock` by `k8d up`) handles `Tstatfs` for Linux `mount -t 9p` compatibility and exposes live DeltaDB state over 9P2000.L (`/ctl`, `/status`, `/events`, `/nodes/<id>/{status,ctl}`, `/actors/<id>/{status,ctl,workspace/...}` read-only live workspace browsing, `/jobs/{clone,<id>/{ctl,status,stdout}}`, `/artifacts/<run_id>/<name>`, metadata-only `/secrets`, `/registry`, `/net/egress/{clone,<id>/{ctl,body,resp}}` allowlist/budget-enforced egress, and `/factotum/{keys,sign,verify,seal,open}`). Drive it directly via `k8d 9p <ls|cat|write|submit>` or run jobs over a locally exported directory via **`k8d cpu --mount <dir> [--rw] -- <cmd...>`** (`std.plan9.ExportDirHandleFrame`, zero Docker, zero `rsync`).
- **Native `std.factotum` Adoption & Airgapped Factotum Socket (`cluster/secrets.kd`, `cluster/factotum_sock.kd`)**: `SyncFactotumVault`, `FactotumSignHMAC`, `FactotumVerifyHMAC`, `FactotumSealAEAD`, and `FactotumOpenAEAD` are backed directly by `std.factotum` (always wiping vaults immediately after use). `k8d up` / `k8d server` runs a dedicated `<dir>/.k8d/factotum.sock` served by `std.factotum.HandleFrame`, automatically wired into `SealInfo.Factotum` binaries via `KUDANETES_FACTOTUM_SOCK` even on airgapped gateways (`airgap == true`, zero `/net`, zero `/env`). Authenticated admin routes cover `POST /api/v1/factotum/{sign,verify,seal,open}` (hex-encoded nonces/ciphertexts, zero raw secret exposure). Optional per-step `"namespace": { "binds": [...], "out": "/out", "factotum": [...] }` bindings materialize upstream step outputs read-only into `<ws>/in/<dep_id>` and scrub declared `factotum` secret values from stdout/logs.
- **Reproducible lockfile (`kuda.lock`)**: Committed and verified in CI via `kuda lock --verify`.
- **Native `CronJob`s & content-addressed `Artifact` store**: periodic scheduled jobs (`kind: CronJob`, admin-only `GET`/`POST /api/v1/cron` and `DELETE /api/v1/cron/<name>` returning `204 No Content`, `k8d cron list|add|delete`) and SHA-256 artifact blobs (`POST /api/v1/artifacts`, `GET /api/v1/artifacts?run_id=<id>`, `GET /api/v1/artifacts/blob?key=<key>|digest=<sha256>`, `k8d artifacts list|put|get`).
- **Recursive `EUSB1` workspace bundles & read-only `ConfigMap` sync**: nested subdirectory bundling (depth `<= 4`, traversal-safe unpacking) and symlink-aware `manifests/` auto-sync tracking digests in `<cluster_dir>/manifest_state/`.
- **Pure-Kuda rootfs cache & OCI v2 puller**: `dir:`, `/`, `tar:` (`.tar` and `.tar.gz` via `std.tar` + `std.flate`), `cell:`, and `oci://`/`http://`/`https://` (`std.https`, `kudanetes images pull|list`, `/kudlet/v1/image/put`).
- **Drop-in `manifests/` auto-sync**: multi-document YAML/`.k8d`/JSON loader with SHA-256 digest tracking applied automatically on boot and `reconcile`.
- **Scale-to-zero `Service` mesh & wake-on-request**: transparent checkpoint restore on invoke and live cross-node actor migration.
- **Shimu SSR + partial-navigation UI**: `/ui`, `/ui/actors`, `/ui/jobs`, `/ui/registry`, `/ui/gateways`, `/ui/mcp`, and `/ui/events` (`X-Shimu-Nav: 1`). The `/ui` overview surfaces **Secrets (metadata only)** and **Cron Schedules** counts alongside cluster status, nodes, pools, and registry images; `/ui/mcp` lists the 30-tool catalog; `/ui/events` displays the live typed cluster event ring (`id`, `kind`, `subject`, `detail`, `ts_ms`) with hints for `k8d events --follow` and `/api/v1/events?stream=1`.

## Quickstart

```sh
kuda run build.kd -- build
./dist/kudanetes version
./dist/kudanetes doctor
./dist/kudanetes self-check

# Zero-ceremony "anti-k8s" quickstart (detached daemon + backup/restore)
./dist/k8d init ./my-app
./dist/k8d up -d --dir ./my-app --listen 127.0.0.1:6443
./dist/k8d image pack ./my-app/rootfs ./my-app.tar   # preserves exact POSIX modes via fs.mode
./dist/k8d image push demo:v1 ./my-app/rootfs
./dist/k8d image ls
./dist/k8d image gc --dry-run
./dist/k8d run -- /bin/echo hello-k8d
./dist/k8d cron add demo-cron --every 60 -- /bin/echo tick
./dist/k8d cron list --json
./dist/k8d cron delete demo-cron
./dist/k8d secret set DEMO_API_KEY super-secret-value-99
./dist/k8d secret list --json
./dist/k8d secret delete DEMO_API_KEY
./dist/k8d artifacts list <run-id> --json
./dist/k8d artifacts get <run-id> <name> -o ./out.txt
./dist/k8d events --limit 10
./dist/k8d events --follow
./dist/k8d exec <actor-id> -- /bin/echo hello-from-exec
./dist/k8d logs <run-id> --follow
./dist/k8d ps
./dist/k8d top
./dist/k8d top --json
./dist/k8d backup ./my-app-backup.tbs1
./dist/k8d restore ./my-app-backup.tbs1
./dist/k8d down --dir ./my-app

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

# Cross-compile static linux/amd64 + linux/arm64 release binaries + pure-Kuda SHA256SUMS
kuda run build.kd -- release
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
kudanetes = "github.com/odvcencio/kudanetes@v0.21.0"
```

```kuda
import kudanetes.cluster
```

Workflow compilers such as [Eusocia](https://github.com/odvcencio/eusocia) target Kudanetes cleanly via `eusocia emit --target kudanetes` / `eusocia run --cluster`.

## Verify

```sh
kuda lock --verify
kuda verify tests/verify_ingress.kd
kuda run build.kd -- build
kuda run build.kd -- test
kuda run build.kd -- e2e
kuda run build.kd -- release
```

`build.kd` selects the compiler via `KUDA` (e.g., `KUDA=/path/to/kuda /path/to/kuda run build.kd -- build`), falling back to `$HOME/.local/bin/kuda`, `/usr/local/bin/kuda`, `/usr/bin/kuda`, or `kuda` on `PATH`.

## License

MIT — see [LICENSE](LICENSE).
