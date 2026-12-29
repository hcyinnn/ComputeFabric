# ComputeFabric

**Local-First Distributed Python Notebook & Cloud/LAN GPU Swarm** — run an offline-capable Python notebook on your laptop (Windows `.exe`, macOS `.dmg`, Linux `.run`/`.deb`, or Docker) and pool CPU, RAM, and GPU compute from nearby computers and multi-cloud VMs with zero platform fees.

---

## Architecture

1. **Head Computer** (Desktop Setup or [docker-compose.head.yml](docker-compose.head.yml)):
   - **Single-port entry (`:18780` Desktop / `:8000` Docker)**: `comm_server` (Node.js + Express + `ws` + SQLite WAL) serves both the Notebook UI and WebSocket cluster control plane, plus Experiment Tracking, Batch Checkpoints, Content-Addressed Blobs, Cloud Idle Auto-Stop, and a SHA-256 Hash-Chained Audit Log.
2. **Worker Computers** (Cloud Agent `.run`/`.deb`/`.whl`/`npm` or [docker-compose.worker.yml](docker-compose.worker.yml)):
   - **ComputeAgent**: Self-healing supervised Python worker (`ProcessPoolExecutor` concurrency + GPU pinning + live telemetry). **Zero inbound ports** required on LAN workers.

---

## Quick Start (Docker Desktop on Same LAN)

### 1. Start the Head Computer
Copy `.env.example` to `.env` (set a shared `CF_CLUSTER_TOKEN`), then run:

```powershell
docker compose -f docker-compose.head.yml up --build -d
```

Open **`http://localhost:8000`** (or `http://<HEAD_LAN_IP>:8000` from any machine on the LAN).
Find the Head Computer's LAN IP (`ipconfig` on Windows, `ipconfig getifaddr en0` on macOS).

### 2. Connect Worker Laptops on the Same Network
On each worker laptop (with Docker Desktop running), copy `ComputeAgent/` and `docker-compose.worker.yml` (no router port forwarding or inbound worker ports required):

```powershell
$env:COMM_SERVER_URL="ws://<HEAD_LAN_IP>:8000"
$env:CF_CLUSTER_TOKEN="<YOUR_CLUSTER_TOKEN>"
$env:CF_NODE_NAME="alice-laptop"
docker compose -f docker-compose.worker.yml up --build -d
```

> **Testing locally on the same machine?** Keep `COMM_SERVER_URL=ws://host.docker.internal:8000` (the default in `docker-compose.worker.yml`). You can spin up multiple workers with `--scale worker=2`.

---

## Distributing Code Across Workers

1. **Auto-Scheduled Cell Execution**: Select **`Auto (Cluster)`** in any cell's target dropdown; `comm_server` picks the worker with the lowest active load and highest free RAM/cores.
2. **Data & Task Parallelism in Python (`cf` runtime)**:
   ```python
   # Inspect connected worker containers
   cf.cluster_info()

   # Distribute a function across all connected worker containers in parallel
   def square_slow(x):
       import socket, time
       time.sleep(0.5)
       return (socket.gethostname(), x * x)

   results = cf.map(square_slow, range(12))

   # Submit independent tasks concurrently and gather results
   futures = [cf.submit(square_slow, i) for i in range(6)]
   cf.gather(futures)
   ```
3. **Parallel Multi-Cell Execution**: Click the left gutter of multiple cells (or `Shift+Click` for a range) and click the lightning **Distribute Selected Cells in Parallel** button in the toolbar.

---

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| **Shift + Enter** | Run current cell on selected target (`Local Kernel`, `Auto (Cluster)`, or specific worker) |
| **Ctrl + .** | Switch execution target to the **next** target |
| **Ctrl + ,** | Switch execution target to the **previous** target |
| **Ctrl + S** | Save notebook state (`.ipynb`) |

---

## Repository Structure

```text
ComputeFabric/
├── comm_server/            # Node.js coordinator, gateway proxy & SQLite store
├── ComputeFabricNotebook/  # Flask/Waitress notebook backend, kernel & workbench UI
├── ComputeAgent/           # Worker runtime, watchdog supervisor & cf-cloud-worker CLI
├── computefabric_app/      # Native local Chrome desktop launcher & shortcut installer
├── examples/               # Sample notebooks and benchmark scripts
├── scripts/                # Setup and helper scripts (e.g. setup_desktop_app.ps1)
├── tests/                  # Backend, launcher, multi-Head discovery & browser E2E tests
└── docker-compose.*.yml    # Head, worker, cloud, and GPU Compose definitions
```

---

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
