# ComputeFabric Roadmap

This roadmap tracks shipped milestones and upcoming priorities for **ComputeFabric**. Community contributions are welcome—see [CONTRIBUTING.md](CONTRIBUTING.md) and our [open issues](https://github.com/sRiSh-JaNa-tech/ComputeFabric/issues) to get involved.

---

## Shipped (`v0.2.0`)

- [x] **Zero-Prerequisite Desktop Installers**: Self-contained Windows (`.exe`), macOS Apple Silicon & Intel (`.dmg`), and Linux (`.run` / `.deb`) packages bundling Python 3.11 and Node.js 22 LTS.
- [x] **One-Command Cloud & GPU Agent Packages**: Standalone Linux `.run`, `.deb`, Python wheel (`.whl`), and npm CLI (`computefabric-agent`) with CUDA/PyTorch auto-detection.
- [x] **Experiment Tracking & Multi-Run Comparison**: Local SQLite tracking (`cf.start_run`, `log_param`, `log_metric`, `log_artifact`), Experiments sidebar with sparklines, split-pane artifact downloads, overlay SVG comparison charts, and CSV/MLflow JSON export.
- [x] **Fault-Tolerant Distributed Execution**: Checkpointed resumable `cf.map(checkpoint_id=...)`, `@cf.remote` zero-cold-start decorator, SHA-256 content-addressed Blob Store (`cf.put_blob` / `cf.get_blob`), `cf.map_parquet()`, and multi-node PyTorch `cf.torchrun()`.
- [x] **Cloud GPU Burst & Cost Protection**: Idle VM auto-shutdown monitor, AWS EC2 / RunPod / Vast.ai / custom hooks, Cloud Burst UI tab, and SHA-256-verified cloud-init bootstrap generator.
- [x] **Enterprise Security Controls**: Tamper-evident SHA-256 hash-chained Audit Log (SIEM `.jsonl` export), tag/node-scoped encrypted Parameter Store, opt-in multi-user RBAC (`admin` / `developer` / `viewer`), and native TLS/mTLS (`cf-tls init`).

---

## Near-Term (`v0.3.0`)

- [ ] **Non-NVIDIA Accelerator Telemetry**: Apple Silicon Metal/MPS and AMD ROCm (`rocm-smi`) GPU reporting in `ComputeAgent` ([#22](https://github.com/sRiSh-JaNa-tech/ComputeFabric/issues/22)).
- [ ] **Direct S3 / MinIO / Cloudflare R2 Blob Driver**: SigV4 presigned `PUT`/`GET` transfers so large multi-GB datasets bypass the Head node ([#23](https://github.com/sRiSh-JaNa-tech/ComputeFabric/issues/23)).
- [ ] **Expanded Cloud Burst Providers**: Native Lambda Labs and Google Cloud Compute Engine (GCE) burst & idle-stop hooks ([#24](https://github.com/sRiSh-JaNa-tech/ComputeFabric/issues/24)).
- [ ] **Richer Workbench & Experiment UX**: Paginated CSV/Parquet split-view previews ([#20](https://github.com/sRiSh-JaNa-tech/ComputeFabric/issues/20)), server-side experiment tag/status filtering ([#21](https://github.com/sRiSh-JaNa-tech/ComputeFabric/issues/21)), Audit Log modal search/filter ([#18](https://github.com/sRiSh-JaNa-tech/ComputeFabric/issues/18)), and quick artifact reference copy ([#19](https://github.com/sRiSh-JaNa-tech/ComputeFabric/issues/19)).
- [ ] **CLI Diagnostics & Headless Browser CI**: `cf-cloud-worker doctor --json` ([#17](https://github.com/sRiSh-JaNa-tech/ComputeFabric/issues/17)), `computefabric doctor`, and automated Playwright/Chromium execution of `browser_e2e_suite.js` in GitHub Actions ([#25](https://github.com/sRiSh-JaNa-tech/ComputeFabric/issues/25)).

---

## Medium-Term (`v0.4.0+`)

- [ ] **Affinity & Priority Scheduling**: Worker affinity tags (`@tag:a100`), custom scoring weights, and queue priorities for `cf.map()` and `@cf.remote`.
- [ ] **DAG Pipeline Orchestration**: Lightweight Python workflow graphs with automatic caching and visual run status in the notebook workbench.
- [ ] **Multi-Head Federation & SSO**: Optional OIDC/OAuth2 login alongside existing token RBAC and cross-team cluster sharing.
- [ ] **Live Cluster Metrics Dashboard**: Real-time historical CPU, RAM, GPU utilization, and task throughput charts in the Cluster modal.

---

Have an idea for the roadmap? Open a [Feature Request](https://github.com/sRiSh-JaNa-tech/ComputeFabric/issues/new?template=feature_request.md)!
