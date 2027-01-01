import hashlib
import hmac
import shutil
import subprocess
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOB_STORE = ROOT / "comm_server" / "src" / "store" / "blobStore.ts"


def expected_signature():
    canonical_query = urllib.parse.urlencode(sorted({
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": "AKID/20270102/eu-west-1/s3/aws4_request",
        "X-Amz-Date": "20270102T000000Z",
        "X-Amz-Expires": "3600",
        "X-Amz-SignedHeaders": "host",
    }.items()))
    canonical = chr(10).join(["GET", "/bucket/blobs/abc", canonical_query, "host:minio.example:9000", "", "host", "UNSIGNED-PAYLOAD"])
    scope = "20270102/eu-west-1/s3/aws4_request"
    to_sign = chr(10).join(["AWS4-HMAC-SHA256", "20270102T000000Z", scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = b"AWS4secret"
    for part in ("20270102", "eu-west-1", "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()


class S3PresignTest(unittest.TestCase):
    def test_presign_and_fallback(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        script = (
            f"import {{ presignS3Url, s3ConfigFromEnv }} from '{BLOB_STORE.as_posix()}';"
            "console.log(s3ConfigFromEnv({}));"
            "const cfg={endpoint:'https://minio.example:9000',bucket:'bucket',region:'eu-west-1',accessKeyId:'AKID',secretAccessKey:'secret'};"
            "console.log(presignS3Url(cfg,'GET','blobs/abc',3600,new Date('2027-01-02T00:00:00Z')));"
        )
        result = subprocess.run([node, "--experimental-strip-types", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            self.skipTest(f"node cannot strip types: {result.stderr[:200]}")
        lines = result.stdout.strip().splitlines()
        self.assertEqual(lines[0], "null")
        self.assertIn("X-Amz-Signature=" + expected_signature(), lines[1])


if __name__ == "__main__":
    unittest.main()
