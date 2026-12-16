"""Measurement harness: one run = one variant, one seed, all mails.

The harness resets the ERP and PostgreSQL, loads the mails into harness.inbox, starts a worker
process and restarts it whenever it dies (injected crash), kills it once while approvals are open
(a deployment), and plays the reviewers: every approval request that reaches the review queue is
answered after LGHD_REVIEW_DELAY seconds with the decision in the mail's expect.review. A reviewer who
gets a second request for a mail that is already decided counts it as a duplicate and answers nothing.
Afterwards it counts, per mail, orders, customer replies, approval requests and LLM calls in the ERP
and in PostgreSQL and compares them with what should exist.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import db, erp
from .graph import REVIEW_QUEUE, VARIANTS

ROOT = Path(__file__).resolve().parent.parent.parent
MAILS = ROOT / "data" / "mails.jsonl"
RESULTS = ROOT / "results"


def load_mails() -> list[dict]:
    return [json.loads(line) for line in MAILS.read_text().splitlines() if line.strip()]


class Reviewer(threading.Thread):
    def __init__(self, mails: dict, delay: float):
        super().__init__(daemon=True)
        self.mails, self.delay = mails, delay
        self.by_msg = {m["message_id"]: m for m in mails.values()}
        self.seen: set[str] = set()
        self.pending: dict[str, float] = {}
        self.stop = threading.Event()
        self.c = db.connect()

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                msgs = erp.all_messages()
            except Exception:
                time.sleep(0.2)
                continue
            now = time.monotonic()
            for msg in msgs:
                if msg["kind"] != "approval_request" or msg["ID"] in self.seen or msg["recipient"] != REVIEW_QUEUE:
                    continue
                self.seen.add(msg["ID"])
                mail = self.by_msg[msg["sourceMessage"]]
                self.pending.setdefault(mail["id"], now + self.delay)
            for mail_id, due in list(self.pending.items()):
                if due <= now:
                    decision = self.mails[mail_id]["expect"].get("review") or "approve"
                    self.c.execute("INSERT INTO harness.decisions (mail_id, decision, reviewer) VALUES (%s, %s, %s) "
                                   "ON CONFLICT DO NOTHING", (mail_id, decision, "reviewer-1"))
                    del self.pending[mail_id]
            time.sleep(0.1)


def start_worker(variant: str, seed: int, crash_p: float) -> subprocess.Popen:
    env = {**os.environ, "LGHD_SEED": str(seed), "LGHD_CRASH_P": str(crash_p),
           "PYTHONPATH": str(ROOT / "src") + os.pathsep + os.environ.get("PYTHONPATH", "")}
    return subprocess.Popen([sys.executable, "-m", "lghd.worker", variant], env=env, cwd=ROOT)


def run_once(variant: str, seed: int, crash_p: float, deploy: bool = True, timeout: float = 300,
             review_delay: float | None = None, only: list[str] | None = None) -> dict:
    mails = [m for m in load_mails() if only is None or m["id"] in only]
    by_id = {m["id"]: m for m in mails}
    erp.reset()
    db.reset_all()
    c = db.connect()
    with c.cursor() as cur:
        cur.executemany("INSERT INTO harness.inbox (mail_id, mail) VALUES (%s, %s)",
                        [(m["id"], json.dumps(m)) for m in mails])
    delay = float(os.environ.get("LGHD_REVIEW_DELAY", "1.0")) if review_delay is None else review_delay
    reviewer = Reviewer(by_id, delay)
    reviewer.start()
    t0 = time.monotonic()
    restarts = crashes = 0
    deployed = not deploy
    w = start_worker(variant, seed, crash_p)
    timed_out = False
    while True:
        rc = w.poll()
        if rc is not None:
            if rc == 0:
                break
            if rc == 137:
                crashes += 1
            else:
                raise RuntimeError(f"worker exited with {rc}")
            restarts += 1
            w = start_worker(variant, seed, crash_p)
        if not deployed:
            done, waiting = c.execute("SELECT count(*) FILTER (WHERE status = 'done'), "
                                      "count(*) FILTER (WHERE status = 'waiting') FROM harness.inbox").fetchone()
            if done >= len(mails) // 2 and waiting > 0:
                w.send_signal(signal.SIGKILL)
                w.wait()
                deployed = True
                restarts += 1
                w = start_worker(variant, seed, crash_p)
        if time.monotonic() - t0 > timeout:
            w.kill()
            w.wait()
            timed_out = True
            break
        time.sleep(0.05)
    wall = round(time.monotonic() - t0, 2)
    reviewer.stop.set()
    reviewer.join()
    return evaluate(variant, seed, crash_p, mails, c, wall, restarts, crashes, timed_out, deploy)


def expected(m: dict) -> dict:
    e = m["expect"]
    return {"orders": 1 if e["intent"] == "order" and e.get("review") != "reject" else 0,
            "replies": 1, "approval_requests": 1 if e.get("review") else 0}


def evaluate(variant, seed, crash_p, mails, c, wall, restarts, crashes, timed_out, deploy) -> dict:
    orders, msgs = erp.all_orders(), erp.all_messages()
    llm = dict(c.execute("SELECT mail_id, count(*) FROM harness.llm_calls GROUP BY mail_id").fetchall())
    status = dict(c.execute("SELECT mail_id, status FROM harness.inbox").fetchall())
    sites = [r[0] for r in c.execute("SELECT site FROM harness.crashes ORDER BY ts").fetchall()]
    cases = {}
    for m in mails:
        mid = m["message_id"]
        got = {"orders": sum(1 for o in orders if o["sourceMessage"] == mid),
               "replies": sum(1 for x in msgs if x["sourceMessage"] == mid and x["kind"] == "customer_reply"),
               "approval_requests": sum(1 for x in msgs if x["sourceMessage"] == mid and x["kind"] == "approval_request"),
               "llm_calls": llm.get(m["id"], 0), "status": status.get(m["id"])}
        cases[m["id"]] = got
    exp = {m["id"]: expected(m) for m in mails}

    def surplus(k):
        return sum(max(0, cases[i][k] - exp[i][k]) for i in cases)

    def missing(k):
        return sum(max(0, exp[i][k] - cases[i][k]) for i in cases)

    exact = sum(1 for i in cases if all(cases[i][k] == exp[i][k] for k in ("orders", "replies", "approval_requests")))
    return {"variant": variant, "seed": seed, "crash_p": crash_p, "deploy_restart": deploy, "mails": len(mails),
            "exact_cases": exact, "duplicate_orders": surplus("orders"), "missing_orders": missing("orders"),
            "duplicate_replies": surplus("replies"), "missing_replies": missing("replies"),
            "duplicate_approval_requests": surplus("approval_requests"),
            "missing_approval_requests": missing("approval_requests"),
            "llm_calls": sum(cases[i]["llm_calls"] for i in cases), "crashes": crashes, "restarts": restarts,
            "crash_sites": sites, "failed": sum(1 for s in status.values() if s == "failed"),
            "unfinished": sum(1 for s in status.values() if s not in ("done", "failed")),
            "timed_out": timed_out, "wall_s": wall, "cases": cases}
