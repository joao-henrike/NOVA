import hashlib
import os
import sys
import tempfile
import boto3

def main():
    bucket = os.environ["NOVA_FINOPS_REPORT_BUCKET"]
    key = os.environ["NOVA_FINOPS_WORKER_KEY"]
    expected = os.environ["NOVA_FINOPS_WORKER_SHA256"]
    response = boto3.client("s3", region_name=os.environ["NOVA_FINOPS_REGION"]).get_object(
        Bucket=bucket, Key=key, ExpectedBucketOwner=os.environ["NOVA_FINOPS_ACCOUNT_ID"])
    with response["Body"] as body:
        raw = body.read(1_000_001)
    if len(raw) > 1_000_000 or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("FinOps worker integrity check failed")
    fd, path = tempfile.mkstemp(prefix="nova-finops-", suffix=".py", dir="/tmp")
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw)
    os.execv(sys.executable, [sys.executable, "-u", path])

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("NOVA FinOps worker load failed: " + type(exc).__name__, flush=True)
        sys.exit(1)
