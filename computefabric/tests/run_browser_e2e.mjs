// Headless runner for browser_e2e_suite.js (CI + local).
// Boots ComputeFabric with isolated temp data/workspace dirs, authenticates,
// runs runComputeFabricBrowserE2E(), exits non-zero on any failed test, and stops cleanly.
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const pythonBin = process.env.PYTHON || 'python';
const port = Number(process.env.CF_E2E_PORT || 19840);
const token = process.env.CF_NOTEBOOK_TOKEN || 'cf-e2e-token-0123456789abcdef';
const base = `http://127.0.0.1:${port}`;
const workspace = mkdtempSync(path.join(tmpdir(), 'cf-e2e-ws-'));
const dataDir = mkdtempSync(path.join(tmpdir(), 'cf-e2e-data-'));

const childEnv = {
  ...process.env,
  CF_DATA_DIR: dataDir,
  CF_WORKSPACE_DIR: workspace,
  CF_NOTEBOOK_TOKEN: token,
  CF_CLUSTER_TOKEN: process.env.CF_CLUSTER_TOKEN || 'cf-e2e-cluster-token-0123456789abcdef',
};

const startRes = spawnSync(
  pythonBin,
  ['-m', 'computefabric_app', 'start', '--no-browser', '--port', String(port), '--workspace', workspace],
  { cwd: root, env: childEnv, stdio: 'inherit', timeout: 60000 },
);
if (startRes.status !== 0) {
  throw new Error(`ComputeFabric launcher failed to start (exit ${startRes.status})`);
}

async function waitForHealth(timeoutMs = 60000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`${base}/health`);
      if (res.ok) return;
    } catch {}
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error('ComputeFabric did not become healthy in time');
}

let browser;
try {
  await waitForHealth();
  browser = await chromium.launch();
  const page = await browser.newPage();
  page.on('console', (msg) => console.log(`[browser] ${msg.text()}`));
  await page.goto(`${base}/?token=${encodeURIComponent(token)}`, { waitUntil: 'networkidle' });
  await page.addScriptTag({ path: path.join(here, 'browser_e2e_suite.js') });
  const summary = await page.evaluate(() => runComputeFabricBrowserE2E());
  console.log(JSON.stringify(summary, null, 2));
  if (!summary || typeof summary.total !== 'number' || summary.total === 0) {
    throw new Error('Browser E2E suite returned empty or invalid summary');
  }
  if (summary.failed > 0) {
    throw new Error(`${summary.failed}/${summary.total} browser E2E test(s) failed`);
  }
} finally {
  if (browser) await browser.close();
  spawnSync(pythonBin, ['-m', 'computefabric_app', 'stop'], { cwd: root, env: childEnv, stdio: 'inherit', timeout: 15000 });
  rmSync(workspace, { recursive: true, force: true });
  rmSync(dataDir, { recursive: true, force: true });
}
