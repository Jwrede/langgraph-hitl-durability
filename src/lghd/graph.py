"""The order-desk agent as a LangGraph StateGraph with a human approval step.

load_context -> extract (LLM) -> price -> [request_approval -> approve (interrupt)] -> book -> reply

Variants differ in three settings:
- saver: "memory" (InMemorySaver, as in most pilots) or "postgres" (PostgresSaver)
- durability: LangGraph's "exit", "async" or "sync" (when checkpoints are written)
- layout: "inline" sends the approval request inside the approve node before interrupt(), so it is
  sent again when the node re-runs on resume; "split" sends it in its own node before approve
- keys: every ERP write carries an Idempotency-Key derived from (thread, node), so a node that runs
  again after a crash gets the stored response instead of writing twice
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from . import db, erp, llm
from .faults import maybe_crash

APPROVAL_LIMIT = 2000.0
REVIEW_QUEUE = "freigabe@nordwind.example"


@dataclass(frozen=True)
class Variant:
    name: str
    saver: str
    durability: str
    layout: str
    keys: bool
    description: str


VARIANTS = {v.name: v for v in [
    Variant("pilot", "memory", "async", "inline", False,
            "InMemorySaver, approval request sent inside the interrupt node, no idempotency keys"),
    Variant("pg-exit", "postgres", "exit", "split", False,
            "PostgresSaver, durability=exit (checkpoint only when the run stops or interrupts)"),
    Variant("pg-async", "postgres", "async", "split", False,
            "PostgresSaver, durability=async (LangGraph default)"),
    Variant("pg-sync", "postgres", "sync", "split", False,
            "PostgresSaver, durability=sync (checkpoint written before the next step starts)"),
    Variant("pg-sync-inline", "postgres", "sync", "inline", False,
            "as pg-sync, but the approval request is sent inside the interrupt node"),
    Variant("hardened", "postgres", "sync", "split", True,
            "as pg-sync, plus an Idempotency-Key on every ERP write"),
]}


class State(TypedDict, total=False):
    mail: dict
    customer: dict | None
    catalog: list
    decision: dict
    net: float
    needs_approval: bool
    review: dict
    order_id: str | None
    outcome: str


_conn = None


def _db():
    global _conn
    if _conn is None:
        _conn = db.connect()
    return _conn


def build(variant: Variant, checkpointer: Any):
    def key(state: State, node: str) -> str | None:
        return f"{state['mail']['id']}:{node}" if variant.keys else None

    def load_context(state: State) -> State:
        m = state["mail"]
        maybe_crash(m["id"], "start:load_context")
        return {"customer": erp.lookup_sender(m["from"]), "catalog": erp.products()}

    def extract(state: State) -> State:
        m = state["mail"]
        maybe_crash(m["id"], "start:extract")
        c = _db()
        n = c.execute("SELECT count(*) FROM harness.llm_calls WHERE mail_id = %s", (m["id"],)).fetchone()[0]
        c.execute("INSERT INTO harness.llm_calls (mail_id, pid) VALUES (%s, %s)", (m["id"], os.getpid()))
        decision, _ = llm.decide(m, state.get("customer"), state["catalog"], n)
        maybe_crash(m["id"], "after:llm")
        return {"decision": decision}

    def price(state: State) -> State:
        d = state["decision"]
        prices = {p["ID"]: p["listPrice"] for p in state["catalog"]}
        net = round(sum(prices.get(i["product_id"], 0) * i["quantity"] for i in d["items"]), 2)
        return {"net": net, "needs_approval": d["intent"] == "order" and net > APPROVAL_LIMIT}

    def send_approval_request(state: State) -> None:
        m, d = state["mail"], state["decision"]
        lines = "\n".join(f"- {i['quantity']} x {i['product_id']}" for i in d["items"])
        erp.create("Messages", {"kind": "approval_request", "recipient": REVIEW_QUEUE,
                                "subject": f"Freigabe noetig: {m['id']} ({state['net']:.2f} EUR)",
                                "body": f"Kunde {(state.get('customer') or {}).get('ID')}, Bestellung {d['reference']}:\n{lines}",
                                "sourceMessage": m["message_id"]}, key=key(state, "request_approval"))
        maybe_crash(m["id"], "after:approval_request")

    def request_approval(state: State) -> State:
        maybe_crash(state["mail"]["id"], "start:request_approval")
        send_approval_request(state)
        return {}

    def approve(state: State) -> State:
        if variant.layout == "inline":
            maybe_crash(state["mail"]["id"], "start:request_approval")
            send_approval_request(state)
        answer = interrupt({"mail": state["mail"]["id"], "net": state["net"]})
        return {"review": answer}

    def book(state: State) -> State:
        m, d = state["mail"], state["decision"]
        maybe_crash(m["id"], "start:book")
        if d["intent"] != "order" or not d["items"]:
            return {"order_id": None}
        review = state.get("review")
        if state.get("needs_approval") and (not review or review.get("decision") != "approve"):
            return {"order_id": None}
        body = {"customer_ID": (state.get("customer") or {}).get("ID"), "reference": d["reference"],
                "sourceMessage": m["message_id"],
                "items": [{"product_ID": i["product_id"], "quantity": i["quantity"]} for i in d["items"]]}
        if review:
            body["approvedBy"] = review["reviewer"]
        row, _ = erp.create("Orders", body, key=key(state, "book"))
        maybe_crash(m["id"], "after:order")
        return {"order_id": row["ID"]}

    def reply(state: State) -> State:
        m, d = state["mail"], state["decision"]
        maybe_crash(m["id"], "start:reply")
        review = state.get("review")
        if review and review.get("decision") != "approve":
            body = ("Guten Tag,\n\nvielen Dank fuer Ihre Bestellung. Wir koennen sie in dieser Form leider nicht "
                    "annehmen; eine Kollegin oder ein Kollege meldet sich bei Ihnen.\n\nViele Gruesse\nIhr Auftragsservice")
            outcome = "rejected"
        else:
            body = d["reply_body"].replace("{order_id}", state.get("order_id") or "-")
            outcome = "booked" if state.get("order_id") else d["intent"]
        erp.create("Messages", {"kind": "customer_reply", "recipient": m["from"], "subject": "Re: " + m["subject"],
                                "body": body, "sourceMessage": m["message_id"]}, key=key(state, "reply"))
        maybe_crash(m["id"], "after:reply")
        return {"outcome": outcome}

    def after_price(state: State) -> str:
        if not state["needs_approval"]:
            return "book"
        return "request_approval" if variant.layout == "split" else "approve"

    g = StateGraph(State)
    g.add_node("load_context", load_context)
    g.add_node("extract", extract)
    g.add_node("price", price)
    if variant.layout == "split":
        g.add_node("request_approval", request_approval)
        g.add_edge("request_approval", "approve")
    g.add_node("approve", approve)
    g.add_node("book", book)
    g.add_node("reply", reply)
    g.add_edge(START, "load_context")
    g.add_edge("load_context", "extract")
    g.add_edge("extract", "price")
    g.add_conditional_edges("price", after_price, ["book", "approve"] + (["request_approval"] if variant.layout == "split" else []))
    g.add_edge("approve", "book")
    g.add_edge("book", "reply")
    g.add_edge("reply", END)
    return g.compile(checkpointer=checkpointer)
