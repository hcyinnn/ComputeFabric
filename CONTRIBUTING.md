# Contributing to ComputeFabric

Thanks for your interest in contributing to **ComputeFabric**! Whether you are fixing a bug, improving documentation, adding tests, or building new distributed compute features—including through open-source programs like **Social Winter of Code (SWOC)**, **GSSoC**, or **Hacktoberfest**—we welcome your pull requests.

Please read our [Code of Conduct](CODE_OF_CONDUCT.md) before participating.

---

## Repository Structure

| Directory | Stack | Purpose |
| --- | --- | --- |
| `computefabric/comm_server/` | TypeScript, Node.js 22, Express, `ws`, `node:sqlite` | Head coordinator, task scheduler, WebSocket gateway, SQLite store, Blob store, Cloud hooks, Audit log |
| `computefabric/ComputeFabricNotebook/` | Python 3.11+, Flask, IPython, Vanilla JS/CSS | Notebook backend, multi-session kernel manager, `cf` client SDK, web workbench UI |
| `computefabric/ComputeAgent/` | Python 3.11+, `websockets`, `cloudpickle` | Self-healing LAN & Cloud worker agent, supervisor, CLI (`cf-cloud-worker`, `cf-tls`) |
| `computefabric/computefabric_app/` | Python 3.11+ | Native desktop launcher (`computefabric` CLI) |
| `computefabric/tests/` & `computefabric/ComputeFabricNotebook/tests/` | Python `unittest`, JS E2E | Automated unit, integration, and security test suites |
| `computefabric-website/` | HTML, CSS, Vanilla JS | Landing page and documentation site |

---

## Local Development Setup

### Prerequisites
- **Node.js 22+** (required for built-in `node:sqlite` in `comm_server`)
- **Python 3.10+** (3.11 recommended)
- **Git**

### 1. Fork & Clone
```bash
git clone https://github.com/<your-username>/ComputeFabric.git
cd ComputeFabric/computefabric
```

### 2. Build the Head Coordinator (`comm_server`)
```bash
cd comm_server
npm ci
npm run build
cd ..
```

### 3. Install Python Dependencies
Create a virtual environment (recommended) and install ComputeFabric in editable mode:
```bash
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
# .\.venv\Scripts\Activate.ps1

pip install -e . pandas
```

### 4. Run Locally
```bash
# Start ComputeFabric Head & Notebook locally (loopback-only by default)
python -m computefabric_app start

# Check status or view service logs
python -m computefabric_app status
python -m computefabric_app logs

# Stop background servers
python -m computefabric_app stop
```

---

## Running Tests & Checks

Before opening a pull request, make sure all local checks pass (these match our GitHub Actions CI in `.github/workflows/ci.yml`):

```bash
# 1. TypeScript build & dependency audit
cd computefabric/comm_server
npm run build
npm audit --omit=dev --audit-level=high

# 2. Frontend JavaScript syntax check
cd ../ComputeFabricNotebook/static/js
for f in *.js; do node --check "$f"; done

# 3. Python unit & integration tests (from computefabric/)
cd ../../..
python -m unittest discover -s tests -v
python -m unittest discover -s ComputeFabricNotebook/tests -v
```

On Windows PowerShell:
```powershell
cd computefabric\comm_server; npm.cmd run build
cd ..\ComputeFabricNotebook\static\js; Get-ChildItem *.js | ForEach-Object { node --check $_.FullName }
cd ..\..\..; python -m unittest discover -s tests -v; python -m unittest discover -s ComputeFabricNotebook\tests -v
```

---

## Open-Source Programs (SWOC, GSSoC, Hacktoberfest)

If you are contributing through **SWOC** or another open-source program:

1. **Browse Open Issues**: Filter by [`good first issue`](https://github.com/sRiSh-JaNa-tech/ComputeFabric/labels/good%20first%20issue), [`swoc`](https://github.com/sRiSh-JaNa-tech/ComputeFabric/labels/swoc), or difficulty labels (`level-1`, `level-2`, `level-3`).
2. **Ask Before Starting**: Comment on the issue with a brief summary of your approach so a maintainer can assign it to you and prevent duplicate work.
3. **One Issue per PR**: Keep pull requests focused on a single issue so reviews stay fast and clear.
4. **Stay Active**: If you are blocked or need guidance, comment on the issue—we are happy to help! Assigned issues with no activity for 7+ days may be reassigned.

---

## Pull Request Workflow

1. Sync your fork with `upstream/main` and create a descriptive feature branch:
   ```bash
   git checkout -b feat/short-description
   # or fix/short-description, docs/short-description
   ```
2. Keep changes minimal and consistent with existing code style:
   - Use **LF** line endings for `.sh` scripts and CLI entrypoints.
   - Do not commit `node_modules/`, `dist/`, `build/`, `.db` files, or secrets/tokens.
   - Add or update unit tests for new behavior or bug fixes.
3. Use clear [Conventional Commit](https://www.conventionalcommits.org/) messages (e.g., `feat(ui): add audit log search filter`, `fix(worker): handle missing nvidia-smi output`, `docs: add experiment tracking examples`).
4. Fill out the Pull Request template, link the related issue (`Closes #<issue-number>`), and ensure all CI checks pass.

---

## Reporting Bugs & Suggesting Features

- **Bugs**: Open an issue using the [Bug Report](.github/ISSUE_TEMPLATE/bug_report.md) template with OS, Python/Node version, reproduction steps, and relevant logs (`computefabric logs`).
- **Feature Requests**: Open a [Feature Request](.github/ISSUE_TEMPLATE/feature_request.md) describing the use case and proposed API or UI behavior.
- **Security Vulnerabilities**: Please do **not** open a public issue—follow [SECURITY.md](SECURITY.md) instead.
