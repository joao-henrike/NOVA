import hashlib
import os
import sys
import tempfile
from pathlib import Path
import boto3


def download(client, key, expected):
    response = client.get_object(
        Bucket=bucket_name(), Key=key,
        ExpectedBucketOwner=os.environ["NOVA_FINOPS_ACCOUNT_ID"])
    with response["Body"] as body:
        raw = body.read(1_000_001)
    if len(raw) > 1_000_000 or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("FinOps asset integrity check failed")
    return raw


def bucket_name():
    return os.environ["NOVA_FINOPS_REPORT_BUCKET"]


def main():
    client = boto3.client("s3", region_name=os.environ["NOVA_FINOPS_REGION"])
    directory = Path(tempfile.mkdtemp(prefix="nova-finops-", dir="/tmp"))
    for name, prefix in (("worker.py", "WORKER"), ("ecs_report.py", "RENDERER")):
        (directory / name).write_bytes(download(
            client, os.environ["NOVA_FINOPS_" + prefix + "_KEY"],
            os.environ["NOVA_FINOPS_" + prefix + "_SHA256"]))
    path = str(directory / "worker.py")
    os.execv(sys.executable, [sys.executable, "-u", path])


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("NOVA FinOps worker load failed: " + type(exc).__name__, flush=True)
        sys.exit(1)
