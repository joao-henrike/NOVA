#!/usr/bin/env python3
"""Read-only ACM preflight. No DNS, certificate or AWS changes."""
import argparse
import datetime as dt
import json
import re
import subprocess


def hostname(value):
    value = value.lower()
    if len(value) > 253 or len(value.split(".")) < 2 or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in value.split(".")
    ):
        raise ValueError("Invalid public hostname")
    return value


def covers(pattern, domain):
    pattern = pattern.lower().rstrip(".")
    if pattern.startswith("*."):
        return domain.count(".") == pattern.count(".") and domain.endswith(pattern[1:])
    return pattern == domain


def validate(cert, arn, domain, now):
    if cert.get("CertificateArn") != arn or cert.get("Status") != "ISSUED":
        raise ValueError("Certificate must be the requested ISSUED certificate")
    names = cert.get("SubjectAlternativeNames", [])
    if not any(covers(name, domain) for name in names):
        raise ValueError("Certificate SAN does not cover hostname")
    expires = dt.datetime.fromisoformat(cert["NotAfter"].replace("Z", "+00:00"))
    begins = dt.datetime.fromisoformat(cert["NotBefore"].replace("Z", "+00:00"))
    if not begins <= now < expires - dt.timedelta(days=7):
        raise ValueError("Certificate is not currently valid or expires within seven days")
    return expires


def aws(region, *args):
    result = subprocess.run(
        ["aws", *args, "--region", region, "--output", "json", "--no-cli-pager"],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account", required=True)
    p.add_argument("--region", required=True)
    p.add_argument("--certificate", required=True)
    p.add_argument("--domain", required=True)
    a = p.parse_args()
    try:
        domain = hostname(a.domain)
        if not re.fullmatch(r"[0-9]{12}", a.account) or a.region != "us-east-1":
            raise ValueError("Unsupported account or region")
        prefix = f"arn:aws:acm:{a.region}:{a.account}:certificate/"
        if not re.fullmatch(re.escape(prefix) + r"[0-9a-fA-F-]{36}", a.certificate):
            raise ValueError("Certificate ARN must match account and region")
        if aws(a.region, "sts", "get-caller-identity")["Account"] != a.account:
            raise ValueError("STS account mismatch")
        cert = aws(a.region, "acm", "describe-certificate", "--certificate-arn", a.certificate)["Certificate"]
        expires = validate(cert, a.certificate, domain, dt.datetime.now(dt.timezone.utc))
        print(f"ACM PASS: {domain}; expires {expires.isoformat()}")
    except (ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        p.exit(1, f"ACM preflight failed: {exc}\n")


if __name__ == "__main__":
    main()
