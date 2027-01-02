<div align="center">
  <img src="computefabric/ComputeFabricNotebook/static/images/computefabric.png" width="96" height="96" alt="ComputeFabric Logo" />
  <h1>ComputeFabric</h1>
  <p><strong>Pool idle laptops, GPU desktops, and cloud VMs into one distributed Python notebook cluster — without Kubernetes, SSH tunnels, or firewall config.</strong></p>

  <p>
    <a href="https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/ComputeFabric-Setup-win-x64.exe"><strong>Windows (.exe)</strong></a>
    &nbsp;&nbsp;·&nbsp;&nbsp;
    <a href="https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/ComputeFabric-Setup-macos-arm64.dmg"><strong>macOS Apple Silicon (.dmg)</strong></a>
    &nbsp;&nbsp;·&nbsp;&nbsp;
    <a href="https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/ComputeFabric-Setup-linux-x86_64.run"><strong>Linux (.run)</strong></a>
    &nbsp;&nbsp;·&nbsp;&nbsp;
    <a href="https://computefabric.pages.dev/">Website</a>
    &nbsp;&nbsp;·&nbsp;&nbsp;
    <a href="https://computefabric.pages.dev/docs">Docs</a>
    &nbsp;&nbsp;·&nbsp;&nbsp;
    <a href="#how-computefabric-compares">Compare</a>
    &nbsp;&nbsp;·&nbsp;&nbsp;
    <a href="#quick-start">Quick Start</a>
    &nbsp;&nbsp;·&nbsp;&nbsp;
    <a href="#project-roadmap">Roadmap</a>
    &nbsp;&nbsp;·&nbsp;&nbsp;
    <a href="CONTRIBUTING.md">Contributing</a>
  </p>

  <p>
    <a href="https://github.com/sRiSh-JaNa-tech/ComputeFabric/actions/workflows/ci.yml"><img src="https://github.com/sRiSh-JaNa-tech/ComputeFabric/actions/workflows/ci.yml/badge.svg" alt="ComputeFabric CI" /></a>
    <a href="https://computefabric.pages.dev/"><img src="https://img.shields.io/badge/Website-computefabric.pages.dev-0284c7?style=flat-square&logo=cloudflarepages&logoColor=white" alt="ComputeFabric Website" /></a>
    <a href="https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest"><img src="https://img.shields.io/badge/Release-v0.2.0-34d399?style=flat-square" alt="Release v0.2.0" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-0284c7?style=flat-square" alt="Apache 2.0 License" /></a>
    <img src="https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" />
    <img src="https://img.shields.io/badge/Node.js-22-339933?style=flat-square&logo=nodedotjs&logoColor=white" alt="Node.js 22" />
    <img src="https://img.shields.io/badge/Docker-Unified_Worker-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker" />
    <a href="https://github.com/sponsors/sRiSh-JaNa-tech"><img src="https://img.shields.io/badge/Sponsor-ComputeFabric-ea4aaa?style=flat-square&logo=githubsponsors&logoColor=white" alt="Sponsor ComputeFabric" /></a>
  </p>

  <br />

  <a href="https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/download/v0.2.0/01_computefabric_pitch.mp4">
    <img src="./docs/assets/demo-preview.gif" alt="ComputeFabric Live AWS Cluster Demo Preview" width="100%" />
  </a>

  <p>
    <a href="https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/download/v0.2.0/01_computefabric_pitch.mp4"><strong>▶ Watch Full Narrated Pitch (2 min, HD MP4)</strong></a>
  </p>
</div>

---

## The Problem

Most teams, students, and researchers already sit next to dozens of unused CPU cores, gigabytes of RAM, and spare NVIDIA GPUs across office laptops, lab desktops, and on-demand cloud VMs. Yet the moment a notebook outgrows a single machine, you are forced to choose between waiting hours on one laptop or burning a week configuring Kubernetes, Ray, firewall rules, and SSH port forwarding.

## The Solution

**ComputeFabric** turns any mix of machines on your LAN and in the cloud into a single Jupyter-style compute fabric in under a minute:

- **One Head, zero inbound worker ports:** Start the Head on your laptop (with our one-click self-contained Windows Setup `.exe`, native Desktop App, or Docker Compose). LAN workers connect outbound over WebSockets—no router port forwarding or firewall exceptions needed.
- **Run normal Python, scale across machines:** Keep writing standard notebook cells. Target `Auto (Cluster)`, fire multiple cells concurrently from the gutter, or distribute Python functions with `cf.map()` and `cf.submit()`.
- **Hybrid LAN + Cloud GPU pooling:** Combine nearby laptops with remote NVIDIA GPU VMs under one scheduler that routes jobs by live free RAM, CPU headroom, and GPU VRAM.

---

## How It Works

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./docs/assets/architecture-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="./docs/assets/architecture-light.svg" />
    <img alt="ComputeFabric Architecture — Execution and Discovery Flow" src="./docs/assets/architecture-dark.svg" width="100%" />
  </picture>
</div>

<br />

### Step 1 — Start One Head Node
The Head runs two components behind a single port (`:18780` in native Desktop App mode, or `:8000` in Docker):
- **`comm_server` (Node.js + Express + `ws` + SQLite WAL):** Acts as the unified gateway, reverse-proxies the notebook UI, manages worker connections, persists task history/globals/secrets, and scores nodes in real time.
- **`ComputeFabricNotebook` (Python + Flask + Waitress):** Hosts multi-session IPython kernels, live stdout/`tqdm` streaming, rich MIME outputs, step debugging, workspace checkpoints, and the web workbench.

### Step 2 — Workers Auto-Discover Safely (Zero Plaintext Tokens)
When a worker starts with `COMM_SERVER_URL=auto`, it broadcasts a random `nonce` over UDP (`:5381`) and probes unicast HTTP (`/_cf/discover`) across the subnet. Each Head responds with:

```text
tokenProof = SHA-256("cf-discover:" + CF_CLUSTER_TOKEN + ":" + nonce)
```

Workers verify the proof in constant time (`hmac.compare_digest`) and connect strictly to the lowest-latency Head that matches their cluster token. Multiple ComputeFabric clusters can run side-by-side on the same campus or office Wi-Fi without ever leaking credentials.

### Step 3 — Load-Aware Execution & Automatic Failover
Every cell or `cf.map()` chunk is routed by `scoreWorker(node, requireGpu)` based on active concurrency slots, free RAM, CPU cores, and NVIDIA GPU count/VRAM:
- **Zero-copy feel for Python callables:** Functions are shipped with `cloudpickle` + source fallback for cross-version resilience and run inside an isolated `ProcessPoolExecutor` on each worker.
- **Resilient by default:** Batched jobs stream live progress (`task_progress`), retry automatically on failure (`maxRetries`), and fall back gracefully to local execution if no workers are attached.
- **Self-healing workers:** Each worker runs behind a watchdog supervisor (`supervisor.py`) that polls `/health` every 5 seconds, restarts hung/crashed workers with exponential backoff (`1s → 30s`), recovers from `BrokenProcessPool`, and recycles stale WebSockets.

---

## Why ComputeFabric

| Capability | What You Get Out of the Box |
| :--- | :--- |
| **Single-File Desktop Setups (Win / macOS / Linux)** | Self-contained `.exe` (Windows), `.dmg`/`.app` (macOS Apple Silicon & Intel), and `.run`/`.deb` (Linux) bundling Python 3.11 & Node.js 22 LTS — zero prerequisites, no Docker or admin rights needed. |
| **Zero-Port LAN & Multi-Cloud Pooling** | LAN workers connect outbound over WebSockets (zero inbound ports). Mix local laptops, RTX desktops, and AWS EC2 / RunPod / Vast.ai VMs in one cluster. |
| **Built-in Experiment Tracking & Blobs** | Local-first SQLite experiment tracking (`cf.start_run`, `log_metric`, `log_artifact`), live SVG metric curves, CSV/MLflow export, and SHA-256 content-addressed blob storage (`cf.put_blob`, `cf.map_parquet`). |
| **Fault-Tolerant ML & Multi-GPU** | Checkpointed `cf.map(checkpoint_id=...)` that resumes surviving shards after spot preemption, `@cf.remote` zero-cold-start / auto-burst decorator, and `cf.torchrun()` multi-node PyTorch coordination. |
| **Cloud Idle Auto-Shutdown** | Automatic idle monitoring stops or terminates AWS EC2, RunPod, Vast.ai, or custom cloud VMs after N idle minutes so you never forget a running GPU. |
| **Compliance-Ready Self-Hosted Controls** | SHA-256 hash-chained tamper-evident audit log (SIEM `.jsonl` export), tag/node-scoped encrypted secrets (`cf.get_param`), opt-in multi-user RBAC (`admin` / `developer` / `viewer`), and built-in TLS/mTLS (`cf-tls init`). |

---

## How ComputeFabric Compares

| Dimension | Databricks / SageMaker / Vertex | Modal / Anyscale | **ComputeFabric** |
| :--- | :--- | :--- | :--- |
| **Where compute runs** | Locked to one cloud vendor | Proprietary paid GPU cloud | **Anything you own + any cloud** (laptops + local GPUs + AWS/RunPod/Vast.ai) |
| **Platform cost** | Cloud VMs + platform/DBU markup | Per-second serverless markup | **$0 platform fee, Apache 2.0, zero accounts** |
| **Offline & privacy** | Cloud-only | Cloud-only | **100% local-first & offline-capable** |
| **Setup** | VPCs, IAM, container images | CLI login & image builds | **Single-file `.exe` / `.dmg` / `.run`** (bundles Python + Node) |
| **Execution model** | Heavy cluster spin-up / batch | Cold-start containers | **Warm stateful kernels + per-cell routing + `@cf.remote` / `cf.map()`** |

---

## Quick Start

### 1. Start the Head Computer (Single-File Setups — Zero Prerequisites)

| Platform | Direct Download | Notes |
| :--- | :--- | :--- |
| **Windows 10/11 (64-bit)** | [**`ComputeFabric-Setup-win-x64.exe`**](https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/ComputeFabric-Setup-win-x64.exe) | Per-user wizard, Desktop & Start Menu icons, no UAC prompt |
| **macOS Apple Silicon (M1–M4)** | [**`ComputeFabric-Setup-macos-arm64.dmg`**](https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/ComputeFabric-Setup-macos-arm64.dmg) | Drag `ComputeFabric.app` to Applications |
| **macOS Intel (x64)** | [**`ComputeFabric-Setup-macos-x64.dmg`**](https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/ComputeFabric-Setup-macos-x64.dmg) | Drag `ComputeFabric.app` to Applications |
| **Linux x86_64 (Universal)** | [**`ComputeFabric-Setup-linux-x86_64.run`**](https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/ComputeFabric-Setup-linux-x86_64.run) | `chmod +x` and run — no `sudo`, adds Desktop menu icon |
| **Ubuntu / Debian** | [**`ComputeFabric-Setup-linux-amd64.deb`**](https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/ComputeFabric-Setup-linux-amd64.deb) | `sudo apt install ./ComputeFabric-Setup-linux-amd64.deb` |

*(Prefer Docker or running from source?)*

**Option B — Docker Compose:**
Copy `.env.example` to `.env`, set a strong shared `CF_CLUSTER_TOKEN`, and start:

```powershell
cd computefabric
cp .env.example .env
docker compose -f docker-compose.head.yml up --build -d
```

Open **`http://localhost:8000`** (or `http://<HEAD_LAN_IP>:8000` from any machine on the network).

**Option C — Native Desktop App From Source (Windows / macOS / Linux):**
```powershell
cd computefabric
pip install -e .
.\scripts\setup_desktop_app.ps1
python -m computefabric_app start
```

---

### 2. Connect Worker Machines

**LAN Laptop / Desktop (Unified Docker Image — Zero Inbound Ports):**
```powershell
cd computefabric
$env:COMM_SERVER_URL="auto"                       # or "ws://<HEAD_LAN_IP>:8000"
$env:CF_CLUSTER_TOKEN="<YOUR_CLUSTER_TOKEN>"
$env:CF_NODE_NAME="alice-laptop"
docker compose -f docker-compose.worker.yml up --build -d
```

> **Testing on a single machine?** Leave `COMM_SERVER_URL=ws://host.docker.internal:8000` and spin up multiple containers with `--scale worker=2`.

**LAN or Cloud NVIDIA GPU Host (Same Unified Image):**
```bash
# LAN GPU workstation
docker compose -f docker-compose.worker.yml -f docker-compose.gpu.yml up -d

# Cloud GPU VM (exposes server-mode WS on :8765 for Head to attach)
docker compose -f docker-compose.worker.yml -f docker-compose.cloud.yml -f docker-compose.gpu.yml up -d
```

**Cloud & GPU VM — One-Step Download Packages (No Git Clone Required):**

```bash
# Option 1: Single-file Linux x86_64 bundle (any distro, zero Python/root needed; add --install-gpu for CUDA PyTorch)
curl -fLO https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/computefabric-agent-linux-x86_64.run
chmod +x computefabric-agent-linux-x86_64.run
./computefabric-agent-linux-x86_64.run --token "<CF_CLUSTER_TOKEN>" --name "aws-gpu-01"

# Option 2: Ubuntu / Debian .deb package (self-contained + systemd unit)
curl -fLO https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/computefabric-agent-linux-amd64.deb
sudo dpkg -i computefabric-agent-linux-amd64.deb

# Option 3: Python package directly into an existing Conda / PyTorch CUDA GPU environment
pip install https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/computefabric-cloud-latest.tar.gz nvidia-ml-py
cf-cloud-worker cluster-up --mode server --token "<CF_CLUSTER_TOKEN>" --gpus all

# Option 4: npm / npx CLI (auto-detects CUDA PyTorch environments)
npx https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download/computefabric-agent-npm.tgz run --token "<CF_CLUSTER_TOKEN>" --name "aws-gpu-01"
```
Then add the Cloud VM from the **Cluster Workers** modal in the notebook UI.

---

## Distributing Python with `cf`

Every notebook kernel comes preloaded with the `cf` distributed runtime:

```python
# 1. Inspect live CPU, RAM, and GPU capacity across all connected nodes
cf.cluster_info()

# 2. Checkpointed fault-tolerant map (resumes finished shards automatically!)
def benchmark_shard(x):
    import socket, time
    time.sleep(0.5)
    return (socket.gethostname(), x * x)

results = cf.map(benchmark_shard, range(12), checkpoint_id="bench-v1", resume=True)

# 3. Track experiments, metrics, and binary artifacts locally in SQLite
with cf.start_run(experiment="resnet-sweep", name="lr-1e-3", params={"lr": 1e-3}) as run:
    run.log_metrics({"val_loss": 0.21, "val_acc": 0.92}, step=1)
    run.log_artifact(b"model-weights", name="model.pt")

# 4. @cf.remote decorator (zero cold-start on warm nodes, optional cloud GPU burst)
@cf.remote(require_gpu=True, auto_burst="aws-g5-spot", idle_stop_min=15)
def finetune(lr):
    return {"lr": lr, "status": "ok"}

# 5. Sharded Parquet/data processing & multi-node PyTorch coordination
cf.map_parquet("./dataset/*.parquet", lambda path: process_partition(path))
cf.torchrun(train_ddp_script, nodes="@gpu", nproc_per_node="auto")

# 6. Pull tag- or node-scoped encrypted secrets from Systems Manager
api_key = cf.get_param("OPENAI_API_KEY")
```

You can also run cells in parallel without changing code:
- **Single cell on cluster:** Set the cell target dropdown to **`Auto (Cluster)`** and press `Shift + Enter`.
- **Parallel multi-cell burst:** `Shift + Click` multiple cells in the left gutter and click **Distribute Selected Cells in Parallel**.

---

## Benchmarks & Test Coverage

- **AWS `c7i-flex.large` Parallel ML Training ([`computefabric/examples/aws_parallel_ml_training.ipynb`](computefabric/examples/aws_parallel_ml_training.ipynb)):** Live 2-node AWS EC2 benchmark demonstrating **100% peak CPU saturation** across both workers (`cf.submit` + `cf.gather` dual-model training in `6.47s` vs `10.04s` sequential) and a **`2.81×` speedup** (`5.42s` vs `15.25s`) on a 6-model `cf.map()` sweep.
- **Multi-Node Benchmark Notebook ([`computefabric/examples/heavy_cluster_benchmark.ipynb`](computefabric/examples/heavy_cluster_benchmark.ipynb)):** 5-stage LAN + Cloud workload covering 16-shard SVD/Gram profiling, 24-trial × 5-fold cross-validation (120 fits), 4-node concurrent RF/ExtraTrees/XGBoost/MLP ensembles, dense BLAS/QR bursts, and Monte Carlo simulations.
- **Automated Test Suites ([`computefabric/tests/`](computefabric/tests/)):**
  - `test_jupyter_features.py` — Kernel execution, MIME rendering, step debugger, checkpoints, exports, and integrated terminal.
  - `test_multihead_discovery.py` — Multi-Head UDP/HTTP discovery and zero-leakage SHA-256 token verification.
  - `test_app_launcher.py` — Collision-free port fallback, bundled runtime resolution, single-instance reuse, and clean shutdown.
  - `browser_e2e_suite.js` — Live Chrome end-to-end UI suite covering the full workbench.

---

## Repository Structure

```text
ComputeFabric/
├── computefabric/
│   ├── comm_server/            # Node.js coordinator, single-port gateway, scheduler & SQLite store
│   ├── ComputeFabricNotebook/  # Flask/Waitress notebook backend, IPython kernel & workbench UI
│   ├── ComputeAgent/           # Worker runtime, ProcessPoolExecutor, watchdog & cf-cloud-worker CLI
│   ├── computefabric_app/      # Native local Chrome desktop launcher & shortcut installer
│   ├── installer/windows/      # Self-contained Windows Setup (.exe) builder & Inno Setup script
│   ├── examples/               # Multi-node benchmark and ML training notebooks
│   ├── scripts/                # Setup helpers (e.g., setup_desktop_app.ps1)
│   ├── tests/                  # Kernel, launcher, multi-Head discovery & Chrome E2E suites
│   ├── architecture.md         # Deep-dive system architecture & protocol reference
│   └── docker-compose.*.yml    # Head, worker, cloud, and NVIDIA GPU Compose definitions
├── computefabric-website/      # Mirror of static showcase & documentation site (ComputeFabric-Website)
└── docs/assets/                # Architecture diagrams and demo preview assets
```

---

## Project Roadmap

See [ROADMAP.md](ROADMAP.md) for the full milestone plan. Key upcoming areas:

- **v0.2.0 (Shipped):** Single-file Win/macOS/Linux installers, Cloud Agent packages, SQLite experiment tracking & multi-run comparison, SHA-256 blob store, checkpointed `cf.map()`, `@cf.remote`, `cf.torchrun()`, cloud idle auto-stop, hash-chained audit log, scoped secrets, RBAC, and native TLS/mTLS.
- **v0.3.0 (Next):** Apple Silicon MPS & AMD ROCm GPU telemetry, direct S3/MinIO/R2 presigned blob transfers, Lambda Labs & GCE burst hooks, paginated CSV/Parquet previews, experiment tag filtering, and headless Chromium E2E CI.
- **v0.4.0+ (Planned):** Tag-affinity & priority scheduling, lightweight DAG workflow orchestration, OIDC/SSO login, and live historical cluster utilization charts.

---

## Contributing

Contributions are welcome—including from **SWOC**, **GSSoC**, and **Hacktoberfest** participants!

- Read [CONTRIBUTING.md](CONTRIBUTING.md) for local setup, testing commands, and PR guidelines.
- Review our [Code of Conduct](CODE_OF_CONDUCT.md) and [Security Policy](SECURITY.md).
- Browse open [`good first issue`](https://github.com/sRiSh-JaNa-tech/ComputeFabric/labels/good%20first%20issue) and [`help wanted`](https://github.com/sRiSh-JaNa-tech/ComputeFabric/labels/help%20wanted) issues to get started.

---

## Support ComputeFabric

If ComputeFabric saves you setup time or helps you squeeze real compute out of hardware you already own, consider sponsoring its ongoing development on [**GitHub Sponsors**](https://github.com/sponsors/sRiSh-JaNa-tech):

- **$5 / month — ComputeFabric Supporter:** Helps fund ongoing maintenance, bug fixes, and releases.
- **$15 / month — ComputeFabric Backer:** Priority issue triage, feature feedback, and early release previews.
- **$50 / month — ComputeFabric Core Sponsor:** Name/logo in this README + direct cluster architecture and deployment Q&A.
- **$10 / $50 one-time:** One-time boost to support testing and new scheduling/GPU features.

---

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
