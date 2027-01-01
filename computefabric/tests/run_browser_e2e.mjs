// Headless runner for browser_e2e_suite.js (CI + local).
// Boots ComputeFabric, authenticates, injects the suite, exits non-zero on failure.
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const port = Number(process.env.CF_E2E_PORT || 18000);
const token = process.env.CF_NOTEBOOK_TOKEN || 'cf-e2e-token';
const base = `http://127.0.0.1:${port}`;
const workspace = mkdtempSync(path.join(tmpdir(), 'cf-e2e-ws-'));

const server = spawn(
  process.env.PYTHON || 'python',
  ['-m', 'computefabric_app', 'start', '--no-browser', '--port', String(port), '--workspace', workspace],
  {
    cwd: root,
    env: {
      ...process.env,
      CF_NOTEBOOK_TOKEN: token,
      CF_CLUSTER_TOKEN: process.env.CF_CLUSTER_TOKEN || 'cf-e2e-cluster-token-0123456789abcdef',
    },
    stdio: 'inherit',
  },
);

async function waitForHealth(timeoutMs = 120000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`${base}/health`);
      if (res.ok) return;
    } catch {}
    await new Promise((r) => setTimeout(r, 1000));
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
  const results = await page.evaluate(() => runComputeFabricBrowserE2E());
  console.log(JSON.stringify(results, null, 2));
  const failed = Array.isArray(results) ? results.filter((r) => r && r.pass === false) : [];
  if (failed.length) throw new Error(`${failed.length} browser E2E assertion(s) failed`);
} finally {
  if (browser) await browser.close();
  server.kill('SIGTERM');
}
