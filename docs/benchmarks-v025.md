# Kudanetes (`k8d`) `v0.25.0` Live Battle Tests & Scale Benchmarks

Reproducible end-to-end measurements captured live on Linux `x86_64` with KVM (`/dev/kvm`), `cells v0.10.0`, `deltadb@v0.9.0`, `shimu@v0.11.0`, and pure Kuda (zero Go, zero CGO, zero `.sh`, zero `.py`).

Reproduce directly from the repository root:

```sh
kuda run build.kd -- build
kuda run tests/bench_v025.kd
```

---

## 1. Managed Warm-VM Pool (`k8d up --vm-pool`) vs Cold KVM

Workload: End-to-end HTTP `POST /api/v1/jobs/submit` -> DeltaDB transaction -> `K8W1` incremental WAL -> Non-Blocking Reactor -> `cells-vm-zygote` hardware-isolated `-nic none` Tier-2 KVM microVM (2048 MiB `--kuda` guest) -> stdout capture & job completion.

| Mode | Jobs | Startup / Prewarm | Total Wall Time | Throughput | Min | Median (p50) | Mean | p95 | Max | Warm Hits | Cold Boots | Evictions |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Cold KVM** (no `--vm-pool`) | 5 | — | 7,181.051 ms | 0.70 jobs/s | 1,315.973 ms | **1,448.018 ms** | 1,436.209 ms | — | 1,507.870 ms | 0 / 5 (0%) | 5 | 0 |
| **Warm-VM Pool** (`k8d up --vm-pool`) | 30 | 1,607 ms (1 prewarmed slot) | **934.093 ms** | **32.12 jobs/s** | **22.116 ms** | **29.420 ms** | **31.135 ms** | **49.735 ms** | 61.243 ms | **30 / 30 (100%)** | 1 | 0 |
| **Speedup** | — | — | — | **46.1x** | **59.5x** | **49.2x** | **46.1x** | — | **24.6x** | — | — | — |

Key observations:
- `k8d up -d --vm-pool` automatically supervises `cells-vm-zygote` (`--sock <dir>/.k8d/vm-pool.sock --slots 2 --prewarm 1 --kuda`), publishes live `CRPC_POOL_STATUS` metrics on `/api/v1/status`, `/metrics` (`kudanetes_vm_pool_*`), and Shimu `/ui`, and cleanly terminates all slots on `k8d down` (0 leftover `cells-vm-zygote` or `qemu-system-x86_64` processes).
- Stateless airgapped jobs reuse the prewarmed virgin slot immediately (`30/30` warm hits, `0` evictions); jobs with volumes, secrets, Factotum leases, restricted L7 egress allowlists, or multiple steps strictly bind per-actor `--workspace` directories for full tenant isolation.

---

## 2. Live 3-Node Raft `SIGKILL` Failover Mid-`K8W1`-WAL Write

Workload: Live 3-node Raft cluster (`node-1`, `node-2`, `node-3`), 20 replicated CronJob mutations persisted via DeltaDB + incremental CRC-32C `K8W1` WAL (`state.wal` + periodic `state.tbs1` compaction), followed by immediate `SIGKILL` (`kill -9`) of the active Raft leader (`node-1`) mid-WAL.

| Metric | Measured Value |
|---|---|
| Cluster topology | 3 live `k8d server` nodes (`127.0.0.1:18612..18614`) |
| Pre-kill durable burst (20 replicated mutations) | 1,155 ms (`revision=453`, `35` live `K8W1` WAL frames / `20,042 B`, `1` compaction) |
| Fault injected | `SIGKILL` (`kill -9`) on active leader `node-1` mid-WAL |
| New leader election latency (`node-2`) | **1,363 ms** |
| First durable post-failover write commit | **1,391 ms** (`28 ms` post-election commit) |
| Data loss across pre-kill + post-failover writes | **0 / 21 lost (`zero_data_loss=true`, 21/21 CronJobs intact)** |
| Killed leader (`node-1`) reboot + WAL replay + Raft catch-up | **50 ms** (converged cleanly to `revision=476`, 21/21 CronJobs) |

---

## 3. Live Hybrid Post-Quantum `std.mesh` UDP Tunnel Throughput & Latency

Workload: Live `k8d server --mesh-listen 127.0.0.1:18620 --mesh-peer-pk <client.pub>` authenticating an authorized ML-DSA-65 peer, performing a Hybrid Post-Quantum `X25519 + ML-KEM-768 + ML-DSA-65 + ChaCha20-Poly1305` handshake, streaming 200 live authenticated 1 KiB encrypted RPC round-trips over UDP (`K8MSVC` `_echo`), and injecting an exact duplicate ciphertext packet to verify `ReplayWindow` enforcement.

| Metric | Measured Value |
|---|---|
| Protocol suite | `X25519+ML-KEM-768+ML-DSA-65+ChaCha20-Poly1305` (zero CNI, zero `iptables`) |
| Hybrid PQ handshake latency (1 RTT) | **8.696 ms** (`8,696 us`) |
| Authenticated RPC burst (200 x 1 KiB round-trips) | **21.417 ms total** |
| Sustained RPC rate | **9,338 RPCs/sec** |
| Bidirectional encrypted payload throughput | **18.24 MiB/s** (`18,676 KiB/s`) |
| Per-RPC latency (min / p50 / mean / p95 / max) | **61 us / 105 us / 106 us / 144 us / 271 us** |
| Live `ReplayWindow` duplicate packet attack | **Blocked (`replay_rejected=true`, `replays_blocked: 1`, `rejected_packets: 0`)** |
