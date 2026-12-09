#!/usr/bin/env python3
"""Verify declared VOLUMEs and actual writable Docker mounts; no cloud operations."""
import argparse
import json
import sys

PATHS = {
    "zabbix-server": [
        "/etc/zabbix",
        "/run/zabbix",
        "/tmp",
        "/var/lib/zabbix"
    ],
    "zabbix-web": [
        "/etc/zabbix",
        "/etc/nginx",
        "/etc/ssl/nginx",
        "/var/lib/nginx",
        "/var/lib/php/session",
        "/run",
        "/tmp"
    ],
    "grafana": [
        "/var/lib/grafana",
        "/tmp"
    ]
}

def check(component, value, mounts=False):
    expected = set(PATHS[component])
    if mounts:
        actual = {item["Destination"] for item in value if item.get("RW") is True}
    else:
        actual = set(value or {})
    if not expected <= actual:
        raise ValueError("Missing expected volume paths")
    return True

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("component", choices=PATHS)
    p.add_argument("--mounts", action="store_true")
    a = p.parse_args()
    try:
        check(a.component, json.load(sys.stdin), a.mounts)
        print("PASS: " + a.component + (" writable mounts" if a.mounts else " VOLUME declarations"))
        return 0
    except (ValueError, TypeError, KeyError) as exc:
        print("Volume contract failed: " + type(exc).__name__, file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
