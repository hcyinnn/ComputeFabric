import fs from 'fs';
import http from 'http';
import https from 'https';
import type { Express } from 'express';

export interface ServerBundle {
  server: http.Server | https.Server;
  isTls: boolean;
  mtlsRequired: boolean;
}

/**
 * Create an HTTPS (optionally mTLS) server when CF_TLS_CERT and CF_TLS_KEY are configured,
 * otherwise fall back to standard HTTP so local single-user installs stay zero-config.
 */
export function createHttpOrHttpsServer(
  handler: Express | http.RequestListener
): ServerBundle {
  const certPath = (process.env.CF_TLS_CERT || '').trim();
  const keyPath = (process.env.CF_TLS_KEY || '').trim();
  const caPath = (process.env.CF_TLS_CA || '').trim();
  const mtlsRequired = String(process.env.CF_MTLS_REQUIRED || 'false').trim().toLowerCase() === 'true';

  if (certPath && keyPath) {
    const tlsOptions: https.ServerOptions = {
      cert: fs.readFileSync(certPath),
      key: fs.readFileSync(keyPath),
      minVersion: 'TLSv1.2',
    };
    if (caPath) {
      tlsOptions.ca = fs.readFileSync(caPath);
    }
    if (mtlsRequired) {
      tlsOptions.requestCert = true;
      tlsOptions.rejectUnauthorized = true;
    }
    return {
      server: https.createServer(tlsOptions, handler),
      isTls: true,
      mtlsRequired,
    };
  }

  return {
    server: http.createServer(handler),
    isTls: false,
    mtlsRequired: false,
  };
}
