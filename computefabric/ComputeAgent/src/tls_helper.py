"""Zero-Nginx TLS / mTLS certificate generator for ComputeFabric clusters."""

import argparse
import ipaddress
import os
import shutil
import subprocess
import sys


def _chmod_private(path: str):
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _format_san(entry: str) -> str:
    val = str(entry or "").strip()
    try:
        ipaddress.ip_address(val)
        return f"IP:{val}"
    except ValueError:
        return f"DNS:{val}"


def init_cluster_pki(
    out_dir: str,
    head_host: str = "localhost",
    days: int = 825,
    extra_sans: list[str] | None = None,
) -> dict:
    """Generate a local Cluster CA, Head TLS cert/key, and a worker mTLS client cert/key."""
    openssl = shutil.which("openssl")
    if not openssl:
        raise RuntimeError("openssl binary not found on PATH; install OpenSSL to generate cluster certificates.")

    out_abs = os.path.realpath(out_dir)
    os.makedirs(out_abs, exist_ok=True)
    if os.name != "nt":
        os.chmod(out_abs, 0o700)

    ca_key = os.path.join(out_abs, "ca.key")
    ca_crt = os.path.join(out_abs, "ca.crt")
    head_key = os.path.join(out_abs, "head.key")
    head_csr = os.path.join(out_abs, "head.csr")
    head_crt = os.path.join(out_abs, "head.crt")
    worker_key = os.path.join(out_abs, "worker.key")
    worker_csr = os.path.join(out_abs, "worker.csr")
    worker_crt = os.path.join(out_abs, "worker.crt")
    ext_file = os.path.join(out_abs, "head_ext.cnf")

    worker_ext_file = os.path.join(out_abs, "worker_ext.cnf")

    san_entries = ["DNS:localhost", "IP:127.0.0.1"]
    candidates = []
    if head_host and head_host not in ("localhost", "127.0.0.1"):
        candidates.append(head_host)
    for extra in (extra_sans or []):
        if extra and str(extra).strip():
            candidates.append(str(extra).strip())
    for host in candidates:
        formatted = _format_san(host)
        if formatted not in san_entries:
            san_entries.append(formatted)
    san = ",".join(san_entries)

    with open(ext_file, "w", encoding="utf-8") as fh:
        fh.write(f"subjectAltName={san}\nextendedKeyUsage=serverAuth\n")
    with open(worker_ext_file, "w", encoding="utf-8") as fh:
        fh.write("extendedKeyUsage=clientAuth\n")

    def _run(args):
        subprocess.run([openssl, *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    _run(["genrsa", "-out", ca_key, "2048"])
    _chmod_private(ca_key)
    _run(["req", "-x509", "-new", "-nodes", "-key", ca_key, "-sha256", "-days", str(days), "-subj", "/CN=ComputeFabric-Cluster-CA", "-out", ca_crt])

    _run(["genrsa", "-out", head_key, "2048"])
    _chmod_private(head_key)
    _run(["req", "-new", "-key", head_key, "-subj", f"/CN={head_host}", "-out", head_csr])
    _run(["x509", "-req", "-in", head_csr, "-CA", ca_crt, "-CAkey", ca_key, "-CAcreateserial", "-out", head_crt, "-days", str(days), "-sha256", "-extfile", ext_file])

    _run(["genrsa", "-out", worker_key, "2048"])
    _chmod_private(worker_key)
    _run(["req", "-new", "-key", worker_key, "-subj", "/CN=computefabric-worker", "-out", worker_csr])
    _run(["x509", "-req", "-in", worker_csr, "-CA", ca_crt, "-CAkey", ca_key, "-CAcreateserial", "-out", worker_crt, "-days", str(days), "-sha256", "-extfile", worker_ext_file])

    for tmp in (head_csr, worker_csr, ext_file, worker_ext_file):
        if os.path.exists(tmp):
            os.remove(tmp)

    return {
        "caCert": ca_crt,
        "headCert": head_crt,
        "headKey": head_key,
        "workerCert": worker_crt,
        "workerKey": worker_key,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(prog="cf-tls", description="ComputeFabric Cluster TLS/mTLS PKI Helper")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser("init", help="Generate local Cluster CA + Head/Worker TLS certificates")
    p_init.add_argument("out_dir", help="Output directory for generated certs/keys")
    p_init.add_argument("--host", default="localhost", help="Head hostname or LAN IP for SAN")
    p_init.add_argument("--san", action="append", default=[], help="Additional SAN DNS name or IP (repeatable)")
    p_init.add_argument("--days", type=int, default=825, help="Certificate validity in days")
    args = parser.parse_args(argv)

    if args.cmd == "init":
        info = init_cluster_pki(args.out_dir, head_host=args.host, days=args.days, extra_sans=args.san)
        print("Generated ComputeFabric TLS/mTLS PKI:")
        for k, v in info.items():
            print(f"  {k}: {v}")
        print("\nEnable on Head CommServer with:")
        print(f"  CF_TLS_CERT={info['headCert']}")
        print(f"  CF_TLS_KEY={info['headKey']}")
        print(f"  CF_TLS_CA={info['caCert']}")
        print("  CF_MTLS_REQUIRED=true")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
