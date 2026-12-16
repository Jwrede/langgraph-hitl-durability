"""The LLM step of the agent: one mail plus ERP context -> a structured decision via claude -p.

Live mode calls `claude -p` (no tools, JSON schema output). Every mail is recorded twice (attempt 0
and 1), because a repeated call after a crash gets a fresh answer that can differ from the first.
Replay returns recording number (calls so far for this mail) mod 2 and sleeps for the recorded wall
time times LGHD_REPLAY_SPEED, so the measurement runs without an LLM but with the measured timing.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
RECORDINGS = ROOT / "recordings"
ATTEMPTS = 2
MODEL = os.environ.get("LGHD_MODEL", "haiku")

PROMPT = """You read incoming mails to the order desk of a wholesaler for heating, plumbing and cooling
supplies and decide what the desk does. The desk executes your decision; you do not write anything.
You get the sender's customer record (or "unknown") and the product catalog. Rules:
- Purchase orders (intent "order"): map every line to a product ID from the catalog and give the
  quantity. reference is the customer's purchase order number from the mail, empty if there is none.
- Questions (intent "question"): no items. Answer briefly from the catalog; if you do not know, say
  that a colleague will reply within one working day.
- Unknown sender or anything else: intent "other", no items.
- reply_body: the reply in German to the sender, without subject. For orders it confirms the items
  and must contain the placeholder {order_id} where the ERP order number goes."""

SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": ["order", "question", "other"]},
        "reference": {"type": "string"},
        "items": {"type": "array", "items": {"type": "object", "properties": {
            "product_id": {"type": "string"}, "quantity": {"type": "integer"}}, "required": ["product_id", "quantity"]}},
        "reply_body": {"type": "string"},
    },
    "required": ["intent", "reference", "items", "reply_body"],
}


def user_prompt(mail: dict, customer: dict | None, catalog: list[dict]) -> str:
    cust = json.dumps(customer, ensure_ascii=False) if customer else "unknown"
    cat = "\n".join(f"{p['ID']}: {p['name']} ({p['unit']}, {p['listPrice']:.2f} EUR)" for p in catalog)
    return (f"Customer record of the sender: {cust}\n\nProduct catalog:\n{cat}\n\n"
            f"Mail (Message-ID {mail['message_id']}):\nFrom: {mail['from']}\nDate: {mail['date']}\n"
            f"Subject: {mail['subject']}\n\n{mail['body']}\n")


def recording_key(attempt: int, prompt: str) -> str:
    h = hashlib.sha256()
    for part in (PROMPT, json.dumps(SCHEMA, sort_keys=True), MODEL, str(attempt), prompt):
        h.update(part.encode())
        h.update(b"\0")
    return h.hexdigest()[:16]


def recording_path(mail_id: str, attempt: int) -> Path:
    return RECORDINGS / MODEL / f"{mail_id}-a{attempt}.json"


class ReplayMissing(Exception):
    pass


def load(mail_id: str, attempt: int, prompt: str) -> dict:
    p = recording_path(mail_id, attempt)
    if not p.exists():
        raise ReplayMissing(f"no recording {p}")
    rec = json.loads(p.read_text())
    if rec["key"] != recording_key(attempt, prompt):
        raise ReplayMissing(f"recording {p} is stale (prompt, schema, model, catalog or mail changed): record again")
    return rec


def call_claude(prompt: str, timeout: int = 180) -> tuple[dict, float, dict]:
    cmd = ["claude", "-p", "--model", MODEL, "--tools", "", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
           "--setting-sources", "", "--no-session-persistence", "--system-prompt", PROMPT,
           "--output-format", "json", "--json-schema", json.dumps(SCHEMA), "--max-budget-usd", "0.30"]
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="lghd-") as tmp:
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=tmp)
    wall = round(time.monotonic() - t0, 2)
    out = json.loads(p.stdout)
    if out.get("is_error") or out.get("structured_output") is None:
        raise RuntimeError(str(out.get("result") or out.get("subtype"))[:300])
    return out["structured_output"], wall, out


def record(mail_id: str, attempt: int, prompt: str) -> dict:
    output, wall, raw = call_claude(prompt)
    rec = {"key": recording_key(attempt, prompt), "mail": mail_id, "attempt": attempt, "model": MODEL,
           "resolved_models": sorted((raw.get("modelUsage") or {}).keys()), "output": output, "wall_s": wall,
           "cost_usd": raw.get("total_cost_usd")}
    path = recording_path(mail_id, attempt)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return rec


def decide(mail: dict, customer: dict | None, catalog: list[dict], call_no: int) -> tuple[dict, float]:
    """Returns (decision, seconds). call_no counts earlier calls for this mail in this run."""
    prompt = user_prompt(mail, customer, catalog)
    if os.environ.get("LGHD_LLM", "replay") == "live":
        out, wall, _ = call_claude(prompt)
        return out, wall
    rec = load(mail["id"], call_no % ATTEMPTS, prompt)
    time.sleep(rec["wall_s"] * float(os.environ.get("LGHD_REPLAY_SPEED", "0.05")))
    return rec["output"], rec["wall_s"]
