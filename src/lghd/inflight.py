"""Pre-deployment check: can every unfinished thread in the checkpointer resume on the new graph?

LangGraph stores, in a thread's latest checkpoint, the channels that trigger the next nodes
("branch:to:<node>"). If a deployment renames or removes such a node, resuming the thread runs
nothing and the thread ends without booking or replying, without an error. This check lists those
threads so they can be finished on the old version or migrated first.
"""

from __future__ import annotations

from langgraph.checkpoint.postgres import PostgresSaver

from . import db


def pending_nodes(checkpoint: dict) -> set[str]:
    return {k.split(":", 2)[2] for k in checkpoint.get("channel_values", {}) if k.startswith("branch:to:")}


def unfinished_threads(saver: PostgresSaver) -> dict[str, set[str]]:
    with saver._cursor() as cur:  # noqa: SLF001 (the saver has no public "list threads")
        cur.execute("SELECT DISTINCT thread_id FROM checkpoints WHERE checkpoint_ns = ''")
        threads = [r["thread_id"] for r in cur.fetchall()]
    out = {}
    for t in sorted(threads):
        tup = saver.get_tuple({"configurable": {"thread_id": t}})
        nodes = pending_nodes(tup.checkpoint) if tup else set()
        if nodes:
            out[t] = nodes
    return out


def check_nodes(graph_nodes: set[str], saver: PostgresSaver) -> list[str]:
    problems = []
    for thread, nodes in unfinished_threads(saver).items():
        missing = sorted(nodes - graph_nodes)
        if missing:
            problems.append(f"thread {thread}: waits for node(s) {', '.join(missing)}, not in the new graph")
    return problems


def check(variant_name: str, dsn: str | None = None) -> list[str]:
    from .graph import VARIANTS, build
    with PostgresSaver.from_conn_string(dsn or db.DSN) as saver:
        g = build(VARIANTS[variant_name], saver)
        return check_nodes(set(g.nodes), saver)
