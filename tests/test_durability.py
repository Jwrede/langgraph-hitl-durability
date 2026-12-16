"""The graph against CAP and PostgreSQL, with recorded LLM decisions and forced crashes.

Each test runs the real worker process (python -m lghd.worker) through the harness."""

import pytest
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from lghd import db, erp, harness, inflight, llm
from lghd.graph import VARIANTS, State, build


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setenv("LGHD_REPLAY_SPEED", "0.01")
    monkeypatch.delenv("LGHD_CRASH_FORCE", raising=False)


def run(variant, only, force=None, deploy=False, review_delay=0.2, monkeypatch=None):
    if force:
        monkeypatch.setenv("LGHD_CRASH_FORCE", force)
    r = harness.run_once(variant, seed=0, crash_p=0.0, deploy=deploy, timeout=120, review_delay=review_delay, only=only)
    assert not r["timed_out"]
    return r


def test_all_kinds_of_mail_end_correctly(services):
    r = run("hardened", ["M001", "M002", "M006", "M023"])
    assert r["exact_cases"] == 4 and r["llm_calls"] == 4 and r["failed"] == 0
    approved = [o for o in erp.all_orders() if o["sourceMessage"].startswith("<m002")]
    assert len(approved) == 1 and approved[0]["approvedBy"] == "reviewer-1"
    assert r["cases"]["M023"]["orders"] == 0  # rejected by the reviewer
    assert r["cases"]["M006"]["orders"] == 0 and r["cases"]["M006"]["replies"] == 1


def test_request_before_interrupt_is_sent_again_on_resume(services):
    inline = run("pg-sync-inline", ["M002"])
    split = run("pg-sync", ["M002"])
    assert inline["cases"]["M002"]["approval_requests"] == 2
    assert split["cases"]["M002"]["approval_requests"] == 1
    assert inline["cases"]["M002"]["orders"] == split["cases"]["M002"]["orders"] == 1


def test_crash_after_order_write(services, monkeypatch):
    plain = run("pg-sync", ["M001"], force="M001@after:order", monkeypatch=monkeypatch)
    keyed = run("hardened", ["M001"], force="M001@after:order", monkeypatch=monkeypatch)
    assert plain["crashes"] == keyed["crashes"] == 1
    assert plain["cases"]["M001"]["orders"] == 2  # book re-ran after the restart
    assert keyed["cases"]["M001"]["orders"] == 1  # same Idempotency-Key, stored response
    assert plain["llm_calls"] == keyed["llm_calls"] == 1  # extract was checkpointed


def test_crash_after_llm_repeats_the_call_but_nothing_else(services, monkeypatch):
    r = run("hardened", ["M001"], force="M001@after:llm", monkeypatch=monkeypatch)
    assert r["llm_calls"] == 2 and r["exact_cases"] == 1


def test_durability_exit_starts_over(services, monkeypatch):
    r = run("pg-exit", ["M001"], force="M001@after:order", monkeypatch=monkeypatch)
    assert r["llm_calls"] == 2 and r["cases"]["M001"]["orders"] == 2


def test_restart_while_waiting_for_approval(services):
    # the harness kills the worker once while M002 waits for its reviewer (3 s)
    pilot = run("pilot", ["M001", "M002", "M003"], deploy=True, review_delay=3)
    durable = run("hardened", ["M001", "M002", "M003"], deploy=True, review_delay=3)
    assert pilot["restarts"] == durable["restarts"] == 1
    assert pilot["cases"]["M002"]["llm_calls"] == 2  # InMemorySaver: thread lost, mail processed again
    assert pilot["cases"]["M002"]["approval_requests"] >= 2
    assert durable["cases"]["M002"] == {"orders": 1, "replies": 1, "approval_requests": 1, "llm_calls": 1,
                                        "status": "done"}


def test_inflight_check_finds_threads_waiting_for_a_renamed_node(clean):
    m = next(x for x in harness.load_mails() if x["id"] == "M002")
    cfg = {"configurable": {"thread_id": "M002"}}
    with PostgresSaver.from_conn_string(db.DSN) as saver:
        g = build(VARIANTS["hardened"], saver)
        out = g.invoke({"mail": m}, cfg, durability="sync")
        assert out["__interrupt__"]
        assert inflight.check_nodes(set(g.nodes), saver) == []
        # version 2 of the graph renames "approve" to "human_review"
        b = StateGraph(State)
        for n in ["load_context", "extract", "price", "request_approval", "book", "reply"]:
            b.add_node(n, g.builder.nodes[n].runnable)
        b.add_node("human_review", lambda s: {"review": interrupt({})})
        for a, z in [(START, "load_context"), ("load_context", "extract"), ("extract", "price"),
                     ("price", "request_approval"), ("request_approval", "human_review"), ("human_review", "book"),
                     ("book", "reply"), ("reply", END)]:
            b.add_edge(a, z)
        g2 = b.compile(checkpointer=saver)
        assert inflight.check_nodes(set(g2.nodes), saver) == [
            "thread M002: waits for node(s) approve, not in the new graph"]
        # what happens without the check: the resume runs nothing and the thread ends without an order
        out = g2.invoke(Command(resume={"decision": "approve", "reviewer": "r"}), cfg, durability="sync")
        assert "outcome" not in out and g2.get_state(cfg).next == ()
        assert erp.all_orders() == []


def test_recordings_match_the_current_prompt(services):
    catalog = erp.products()
    for m in harness.load_mails():
        prompt = llm.user_prompt(m, erp.lookup_sender(m["from"]), catalog)
        for a in range(llm.ATTEMPTS):
            llm.load(m["id"], a, prompt)
