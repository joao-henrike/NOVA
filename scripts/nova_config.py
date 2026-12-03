"""Read non-secret NOVA deployment metadata without executing shell code."""
import os
import re
from pathlib import Path

def load_config(path=None):
    path = Path(path or os.environ.get("NOVA_CONFIG_ENV") or
                Path(__file__).resolve().parents[1] / "config" / "dev.env")
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or key in values:
            raise ValueError("Invalid or duplicate NOVA metadata")
        values[key] = value.strip()
    if not re.fullmatch(r"[0-9]{12}", values.get("EXPECTED_AWS_ACCOUNT_ID", "")):
        raise ValueError("Missing or invalid AWS account in NOVA metadata")
    if values.get("AWS_REGION") != "us-east-1":
        raise ValueError("Only us-east-1 is currently supported by NOVA dev")
    return values
