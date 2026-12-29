import crypto from 'crypto';

/**
 * Generate a hardened Linux bootstrap script for cloud GPU burst instances
 * (AWS EC2 UserData, RunPod startup script, or Vast.ai onstart script).
 * Verifies SHA256SUMS-cloud.txt before executing the self-contained .run installer
 * and exports the freshly minted per-node token via environment (never process argv).
 */
export function buildCloudBurstBootstrapScript(opts: {
  nodeName: string;
  nodeToken: string;
  listenPort?: number;
  releaseBaseUrl?: string;
}): string {
  const safeName = String(opts.nodeName || 'cf-burst-gpu').replace(/[^A-Za-z0-9._-]/g, '-');
  const safeToken = String(opts.nodeToken || crypto.randomBytes(24).toString('hex')).replace(/[^A-Za-z0-9._-]/g, '');
  const port = Math.min(Math.max(Number(opts.listenPort || 8765), 1024), 65535);
  const rawBaseUrl = (
    opts.releaseBaseUrl ||
    process.env.CF_RELEASE_BASE_URL ||
    'https://github.com/sRiSh-JaNa-tech/ComputeFabric/releases/latest/download'
  )
    .trim()
    .replace(/\/$/, '');
  const parsedBase = new URL(rawBaseUrl);
  if (parsedBase.protocol !== 'https:' && process.env.CF_ALLOW_INSECURE_HTTP !== 'true') {
    throw new Error('releaseBaseUrl must use https://');
  }
  const baseUrl = parsedBase.toString().replace(/\/$/, '').replace(/["$`\\\r\n]/g, '');

  return [
    '#!/usr/bin/env bash',
    'set -euo pipefail',
    `BASE_URL="${baseUrl}"`,
    'TMP_DIR="$(mktemp -d /tmp/cf-burst.XXXXXX)"',
    'trap \'rm -rf "$TMP_DIR"\' EXIT',
    'curl -fSL "$BASE_URL/computefabric-agent-linux-x86_64.run" -o "$TMP_DIR/computefabric-agent-linux-x86_64.run"',
    'curl -fSL "$BASE_URL/SHA256SUMS-cloud.txt" -o "$TMP_DIR/SHA256SUMS-cloud.txt"',
    '(cd "$TMP_DIR" && grep -E "[[:space:]]\\*?computefabric-agent-linux-x86_64\\.run$" SHA256SUMS-cloud.txt | sha256sum -c -)',
    'chmod +x "$TMP_DIR/computefabric-agent-linux-x86_64.run"',
    `export CF_CLUSTER_TOKEN="${safeToken}"`,
    `"$TMP_DIR/computefabric-agent-linux-x86_64.run" --install-service --mode server --listen-port ${port} --name "${safeName}"`,
    '',
  ].join('\n');
}
