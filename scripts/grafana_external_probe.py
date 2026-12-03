#!/usr/bin/env python3
"""Unauthenticated per-address external ALB/Grafana probe; never changes AWS."""
import argparse
import ipaddress
import json
import re
import socket
import subprocess
import sys


def dns(host):
    return sorted({x[4][0] for x in socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)})


def validate_host(host, alb=False):
    pattern = r"[A-Za-z0-9][A-Za-z0-9.-]*[A-Za-z0-9]"
    if not re.fullmatch(pattern, host) or ".." in host or "." not in host:
        raise ValueError("Invalid hostname")
    if alb and not host.endswith(".elb.amazonaws.com"):
        raise ValueError("Expected AWS ALB DNS name")


def run_probe(alb, domain=None, resolve=dns, run=subprocess.run):
    validate_host(alb, True)
    if domain:
        validate_host(domain)
    host = domain or alb
    scheme, port = ("https", 443) if domain else ("http", 80)
    addresses = resolve(alb)
    if not addresses or any(not ipaddress.IPv4Address(ip).is_global for ip in addresses):
        raise ValueError("ALB did not resolve exclusively to public IPv4 addresses")
    if domain:
        public = resolve(domain)
        if not public or any(not ipaddress.IPv4Address(ip).is_global for ip in public):
            raise ValueError("Approved domain has no public IPv4 resolution")
    results = []
    for ip in [None, *addresses]:
        args = ["curl", "--disable", "--noproxy", "*", "--silent", "--show-error",
                "--connect-timeout", "5", "--max-time", "15",
                "--write-out", "\n%{http_code} %{time_total}"]
        if ip:
            args += ["--resolve", f"{host}:{port}:{ip}"]
        for path in ("/grafana/login", "/grafana/api/health"):
            p = run(args + [f"{scheme}://{host}{path}"], capture_output=True, text=True, timeout=20)
            body, sep, tail = p.stdout.rpartition("\n")
            status, _, latency = tail.partition(" ")
            ok = p.returncode == 0 and sep and status == "200"
            if ok and path.endswith("/health"):
                try:
                    ok = json.loads(body).get("database") == "ok"
                except (ValueError, AttributeError):
                    ok = False
            results.append({"address": ip or "normal DNS", "path": path, "http": status if status.isdigit() else None,
                            "seconds": latency or None, "pass": bool(ok)})
    return {"scheme": scheme, "probe_scope": "single originating network; not multi-region",
            "status": "PASS" if all(r["pass"] for r in results) else "FAIL", "results": results}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--alb", required=True)
    p.add_argument("--domain", help="Approved HTTPS hostname; certificate validation stays enabled")
    a = p.parse_args()
    try:
        result = run_probe(a.alb, a.domain)
        print(json.dumps(result, indent=2))
        return 0 if result["status"] == "PASS" else 1
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print("External probe blocked: " + type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
