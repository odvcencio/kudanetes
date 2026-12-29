# Kudanetes contributor guidance

Kudanetes (`k8d`) is a standalone, zero-GC, agent-native sandbox, built-in OCI v2 container registry, and job orchestrator implemented in pure **Kuda (`0.20.0`)** with **`deltadb@v0.6.0`** and **`shimu@v0.6.1`**, exposing its own declarative resource schema, `kudanetes.io/v1alpha1` `Job` spec (incl. scoped `secrets` injection & `[REDACTED]` output scrubbing and optional `limits` kernel `setrlimit` ceilings via `proc.cell_limit`), zero-ceremony `k8d up [--detach|-d]`/`down`/`backup`/`restore`/`init`/`ps`/`top`/`run`/`cron`/`secret`/`artifacts`/`events`/`exec`/`logs --follow`/`image` (incl. `fs.mode`-preserving `image pack` and `image gc`) UX with local `.k8d/endpoint` + `.k8d/token` auto-discovery, streaming `/v2/` OCI registry (backed by `std.uuid` v4 session IDs) with multi-node worker pull-through via `std.http.Do`/`DoToFile`, `/ui/registry` and `/ui/events` UI, 20-tool MCP server (`run_oneshot_job`, `get_cluster_events`, `exec_in_actor`, `list_secrets`, `list_cron_jobs`), and `kudanetes` / `k8d` CLI and HTTP API (not the Kubernetes API or `kubectl`). There is zero Go, zero CGO, zero `.sh`, zero `.py`, zero Docker, zero `/usr/bin/tar`, and zero `/usr/bin/curl` in this repository.

- **Zero workflow-compiler coupling**: `cluster/` must never import `eusocia.*` or any external workflow compiler. Workloads enter via the standalone `kudanetes.io/v1alpha1` `Job` JSON spec (`cluster/job.kd`).
- **Kuda style**: Go-style capitalization (only uppercase symbols export across modules), no unused imports (`KD2050`), never name identifiers `at` or `cap`, use `u8` literals, `.{ ... }` struct literals, keep buffers `>= 16 KiB` and large stdlib structs (`https.Client`, `flate.Reader`, `tar.Reader`) in package `.bss`, avoid overlapping borrows (`KD3002`), and annotate explicit `uses /...` capability annotations.
- **Exact money**: Always use integer micro-USD (`i64`), never `f64`.
- **Verify**:
  - `kuda run build.kd -- build`
  - `kuda run build.kd -- test`
  - `kuda run build.kd -- e2e`
  - `kuda run build.kd -- release`
