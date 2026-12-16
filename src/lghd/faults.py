"""Crash injection: the worker process dies (os._exit) at a named site with probability p.

Each (mail, site) crashes at most once per run, decided by a hash of (seed, mail, site), so a run is
reproducible and always terminates. The crash is recorded in harness.crashes before the process exits.
LGHD_CRASH_FORCE="M002@after:order,..." crashes exactly at the listed (mail, site) pairs instead (tests).
"""

from __future__ import annotations

import hashlib
import os

from . import db

_conn = None


def _p() -> float:
    return float(os.environ.get("LGHD_CRASH_P", "0"))


def roll(seed: int, mail_id: str, site: str) -> float:
    h = hashlib.sha256(f"{seed}|{mail_id}|{site}".encode()).digest()
    return int.from_bytes(h[:8], "big") / 2**64


def maybe_crash(mail_id: str, site: str) -> None:
    force = os.environ.get("LGHD_CRASH_FORCE")
    if force:
        if f"{mail_id}@{site}" not in force.split(","):
            return
    else:
        p = _p()
        if p <= 0:
            return
        if roll(int(os.environ.get("LGHD_SEED", "0")), mail_id, site) >= p:
            return
    global _conn
    if _conn is None:
        _conn = db.connect()
    cur = _conn.execute("INSERT INTO harness.crashes (mail_id, site) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        (mail_id, site))
    if cur.rowcount == 1:
        os._exit(137)
