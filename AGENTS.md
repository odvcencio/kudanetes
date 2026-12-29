# Kudanetes contributor guidance

Kudanetes (`k8d`) is a standalone, zero-GC, agent-native sandbox and job orchestrator implemented in pure **Kuda (`0.16.0`)** with **`deltadb@v0.6.0`** and **`shimu@v0.6.1`**, exposing its own declarative resource schema, `kudanetes.io/v1alpha1` `Job` spec, and `kudanetes` / `k8d` CLI and HTTP API (not the Kubernetes API or `kubectl`). There is zero Go and zero CGO in this repository.

- **Zero workflow-compiler coupling**: `cluster/` must never import `eusocia.*` or any external workflow compiler. Workloads enter via the standalone `kudanetes.io/v1alpha1` `Job` JSON spec (`cluster/job.kd`).
- **Kuda style**: Go-style capitalization (only uppercase symbols export across modules), no unused imports (`KD2050`), never name identifiers `at` or `cap`, use `u8` literals, `.{ ... }` struct literals, keep buffers `>= 16 KiB` in package `.bss`, avoid overlapping borrows (`KD3002`), and annotate explicit `uses /...` capabilities.
- **Exact money**: Always use integer micro-USD (`i64`), never `f64`.
- **Verify**:
  - `./scripts/build.sh`
  - `kuda build --no-cache -o /tmp/kudanetes-unit-tests tests/unit_test.kd && /tmp/kudanetes-unit-tests`
  - `python3 tests/e2e_test.py --binary ./dist/kudanetes`
  - `./scripts/package-release.sh`
