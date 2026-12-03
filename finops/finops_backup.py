#!/usr/bin/env python3
"""Consistent SQLite backup to new private durable directory; no AWS calls."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from finops import ACCOUNT, REGION, DB


def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for data in iter(lambda:f.read(1024*1024),b""):
            h.update(data)
    return h.hexdigest()


def check_db(db,account,region):
    if db.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
        raise ValueError("SQLite integrity failure")
    if db.execute("SELECT value FROM meta WHERE key='account_scope'").fetchone()!=(account+":"+region,):
        raise ValueError("Database account mismatch")


def private(path):
    if path.is_symlink() or path.stat().st_uid!=os.getuid() or path.stat().st_mode & 0o077:
        raise ValueError("Private owned path required")


def readonly(path):
    private(path)
    if not path.is_file():
        raise ValueError("Database file required")
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=30)


def backup(source,dest,account,region):
    private(source.parent)
    with readonly(source) as src:
        check_db(src,account,region)
        dest.mkdir(mode=0o700,exist_ok=False)
        target=dest/"data.sqlite3"
        with sqlite3.connect(target,timeout=30) as db:
            src.backup(db,pages=128,sleep=.1)
            check_db(db,account,region)
            db.execute("PRAGMA journal_mode=DELETE")
        os.chmod(target,0o600)
    result={"account":account,"region":region,"sha256":digest(target)}
    with (dest/"manifest.json").open("x") as f:
        json.dump(result,f,sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    return result


def verify(dest,account,region):
    private(dest)
    manifest=dest/"manifest.json"
    private(manifest)
    info=json.loads(manifest.read_text())
    target=dest/"data.sqlite3"
    private(target)
    if info["account"]!=account or info["region"]!=region or digest(target)!=info["sha256"]:
        raise ValueError("Backup scope or hash mismatch")
    with readonly(target) as db:
        check_db(db,account,region)
    return info


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["backup","verify"])
    p.add_argument("--account",required=True)
    p.add_argument("--directory",type=Path,required=True)
    p.add_argument("--source",type=Path,default=DB)
    a=p.parse_args()
    os.umask(0o077)
    try:
        if a.account!=ACCOUNT:
            raise ValueError("Account mismatch")
        if a.directory.resolve().is_relative_to(Path(__file__).resolve().parents[1]) and not a.directory.resolve().is_relative_to(Path(__file__).resolve().parents[1]/".deploy"):
            raise ValueError("Do not place database backups in tracked files")
        result=backup(a.source,a.directory,ACCOUNT,REGION) if a.action=="backup" else verify(a.directory,ACCOUNT,REGION)
        print(json.dumps(result))
        return 0
    except (OSError,ValueError,KeyError,sqlite3.Error) as exc:
        print("FinOps backup blocked: "+type(exc).__name__,file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
