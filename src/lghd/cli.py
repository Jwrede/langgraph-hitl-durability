"""lghd: record LLM decisions, run the measurement, print the tables, check in-flight threads."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import erp, llm
from .harness import RESULTS, ROOT, expected, load_mails, run_once

CAP = ROOT / "cap"


def start_cap() -> subprocess.Popen | None:
    """Starts the CAP service unless LGHD_ODATA_URL points to a running one."""
    if os.environ.get("LGHD_ODATA_URL"):
        erp.wait_ready()
        return None
    port = erp.BASE.rsplit(":", 1)[1]
    p = subprocess.Popen(["npx", "cds-serve"], cwd=CAP, env={**os.environ, "PORT": port},
                         stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    erp.wait_ready()
    return p


def cmd_record(a) -> int:
    cap = start_cap()
    try:
        catalog = erp.products()
        jobs = []
        for m in load_mails():
            prompt = llm.user_prompt(m, erp.lookup_sender(m["from"]), catalog)
            for att in range(llm.ATTEMPTS):
                p = llm.recording_path(m["id"], att)
                if a.force or not p.exists() or json.loads(p.read_text())["key"] != llm.recording_key(att, prompt):
                    jobs.append((m["id"], att, prompt))
        print(f"recording {len(jobs)} calls with model {llm.MODEL}", flush=True)

        def one(j):
            for t in range(3):
                try:
                    r = llm.record(*j)
                    print(f"{j[0]} a{j[1]}: {r['output']['intent']} {len(r['output']['items'])} items {r['wall_s']}s", flush=True)
                    return
                except Exception as e:  # noqa: BLE001 (retried, then reported)
                    print(f"{j[0]} a{j[1]}: try {t + 1} failed: {e}", flush=True)
                    time.sleep(2)
        with ThreadPoolExecutor(a.parallel) as ex:
            list(ex.map(one, jobs))
    finally:
        if cap:
            cap.terminate()
    return 0


def cmd_measure(a) -> int:
    cap = start_cap()
    out = Path(a.out) if a.out else RESULTS / "runs.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        for crash_p in a.crash_p:
            for seed in a.seeds:
                for v in a.variants:
                    r = run_once(v, seed, crash_p, deploy=not a.no_deploy)
                    line = {k: r[k] for k in r if k != "cases"}
                    print(json.dumps(line), flush=True)
                    if a.save:
                        with out.open("a") as f:
                            f.write(json.dumps(r, sort_keys=True) + "\n")
    finally:
        if cap:
            cap.terminate()
    return 0


COLS = [("exact_cases", "cases exactly right"), ("duplicate_orders", "duplicate orders"),
        ("missing_orders", "missing orders"), ("duplicate_approval_requests", "duplicate approval requests"),
        ("duplicate_replies", "duplicate customer replies"), ("missing_replies", "missing replies"),
        ("llm_calls", "LLM calls"), ("crashes", "crashes")]


def summarize(rows: list[dict]) -> str:
    from .graph import VARIANTS
    groups: dict = {}
    for r in rows:
        groups.setdefault((r["crash_p"], r["deploy_restart"]), {}).setdefault(r["variant"], []).append(r)
    out = []
    for (p, dep), by_v in sorted(groups.items()):
        n_runs = max(len(v) for v in by_v.values())
        mails = next(iter(by_v.values()))[0]["mails"]
        out.append(f"crash probability per site {p}, deployment restart {'yes' if dep else 'no'}; "
                   f"{n_runs} seeds x {mails} mails, sums over all seeds\n")
        out.append("| variant | " + " | ".join(c[1] for c in COLS) + " |")
        out.append("|---|" + "---:|" * len(COLS))
        for v in VARIANTS:
            if v not in by_v:
                continue
            rs = by_v[v]
            cells = []
            for k, _ in COLS:
                s = sum(r[k] for r in rs)
                cells.append(f"{s}/{mails * len(rs)}" if k == "exact_cases" else str(s))
            out.append(f"| {v} | " + " | ".join(cells) + " |")
        out.append("")
    return "\n".join(out)


def cmd_report(a) -> int:
    rows = [json.loads(x) for x in (RESULTS / "runs.jsonl").read_text().splitlines() if x.strip()]
    text = summarize(rows)
    (RESULTS / "summary.md").write_text(text)
    print(text)
    return 0


def cmd_example(a) -> int:
    cap = start_cap()
    try:
        r = run_once(a.variant, a.seed, a.crash_p, deploy=True)
        print(json.dumps({k: r[k] for k in r if k not in ("cases", "crash_sites")}))
        print(f"crash sites: {', '.join(r['crash_sites']) or '-'}")
        mails = {m["id"]: m for m in load_mails()}
        for i, got in r["cases"].items():
            exp = expected(mails[i])
            if any(got[k] != exp[k] for k in exp) or got["llm_calls"] != 1:
                print(f"{i}: " + ", ".join(f"{k} {got[k]}" + (f" (expected {exp[k]})" if k in exp and got[k] != exp[k] else "")
                                         for k in ("orders", "replies", "approval_requests", "llm_calls")))
    finally:
        if cap:
            cap.terminate()
    return 0


def cmd_inflight(a) -> int:
    from .inflight import check
    problems = check(a.variant, a.dsn)
    for p in problems:
        print(p)
    print(f"{len(problems)} in-flight thread(s) cannot resume on this graph")
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    from .graph import VARIANTS
    ap = argparse.ArgumentParser(prog="lghd")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record", help="record LLM decisions with claude -p")
    r.add_argument("--parallel", type=int, default=6)
    r.add_argument("--force", action="store_true")
    m = sub.add_parser("measure", help="run variants x seeds x crash probabilities")
    m.add_argument("--variants", nargs="+", default=list(VARIANTS))
    m.add_argument("--seeds", nargs="+", type=int, default=[1, 2, 3])
    m.add_argument("--crash-p", nargs="+", type=float, default=[0.1])
    m.add_argument("--no-deploy", action="store_true", help="no deployment restart while approvals are open")
    m.add_argument("--save", action="store_true", help="append the runs to results/runs.jsonl")
    m.add_argument("--out", help="with --save: append to this file instead")
    sub.add_parser("report", help="summary tables from results/runs.jsonl")
    e = sub.add_parser("example", help="one run, printed")
    e.add_argument("--variant", default="hardened", choices=list(VARIANTS))
    e.add_argument("--seed", type=int, default=1)
    e.add_argument("--crash-p", type=float, default=0.1)
    i = sub.add_parser("inflight-check", help="list paused or unfinished threads whose next node is not in the graph")
    i.add_argument("--variant", default="hardened", choices=list(VARIANTS))
    i.add_argument("--dsn", default=None)
    a = ap.parse_args(argv)
    return {"record": cmd_record, "measure": cmd_measure, "report": cmd_report, "example": cmd_example,
            "inflight-check": cmd_inflight}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
