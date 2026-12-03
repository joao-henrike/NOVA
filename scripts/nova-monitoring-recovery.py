#!/usr/bin/env python3
"""Retired direct ECS hotfix. Use reviewed Terraform and read-only status."""
import sys

if __name__ == "__main__":
    print("Legacy hotfix disabled; use recover-monitoring-auth.sh status and reviewed deployment.", file=sys.stderr)
    sys.exit(2)
