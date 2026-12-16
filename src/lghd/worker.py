"""Worker process: runs the graph for mails from harness.inbox and resumes approved threads.

On start it recovers what an earlier process left behind:
- saver "memory": nothing survives, so mails in "running" or "waiting" start again from the mail;
- saver "postgres": it reads the thread's last checkpoint. An interrupt pending -> "waiting";
  a checkpoint with next nodes -> resume with invoke(None); no checkpoint -> start from the mail.
Exits 0 when every mail is done or failed.
"""

from __future__ import annotations

import sys
import time

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from . import db, erp
from .graph import VARIANTS, build


def cfg(mail_id: str) -> dict:
    return {"configurable": {"thread_id": mail_id}}


def set_status(c, mail_id: str, status: str, error: str | None = None) -> None:
    c.execute("UPDATE harness.inbox SET status = %s, error = %s, updated_at = now() WHERE mail_id = %s",
              (status, error, mail_id))


def run(c, graph, variant, mail_id: str, payload) -> None:
    set_status(c, mail_id, "running")
    try:
        out = graph.invoke(payload, cfg(mail_id), durability=variant.durability)
    except erp.ODataError as e:
        set_status(c, mail_id, "failed", str(e))
        return
    set_status(c, mail_id, "waiting" if out.get("__interrupt__") else "done")


def recover(c, graph, variant) -> None:
    rows = c.execute("SELECT mail_id, mail, status FROM harness.inbox WHERE status IN ('running', 'waiting') "
                     "ORDER BY mail_id").fetchall()
    for mail_id, mail, status in rows:
        if variant.saver == "memory":
            set_status(c, mail_id, "new")
            continue
        st = graph.get_state(cfg(mail_id))
        if st.interrupts:
            set_status(c, mail_id, "waiting")
        elif st.next:
            run(c, graph, variant, mail_id, None)
        elif st.values.get("outcome"):
            set_status(c, mail_id, "done")
        else:
            set_status(c, mail_id, "new")


def loop(c, graph, variant, idle_exit: float = 0) -> None:
    while True:
        row = c.execute("SELECT i.mail_id, d.decision, d.reviewer FROM harness.inbox i JOIN harness.decisions d "
                        "USING (mail_id) WHERE i.status = 'waiting' ORDER BY d.decided_at LIMIT 1").fetchone()
        if row:
            mail_id, decision, reviewer = row
            if variant.saver == "memory" and not graph.get_state(cfg(mail_id)).interrupts:
                set_status(c, mail_id, "new")  # thread lost: start over
                continue
            run(c, graph, variant, mail_id, Command(resume={"decision": decision, "reviewer": reviewer}))
            continue
        row = c.execute("SELECT mail_id, mail FROM harness.inbox WHERE status = 'new' ORDER BY mail_id LIMIT 1").fetchone()
        if row:
            run(c, graph, variant, row[0], {"mail": row[1]})
            continue
        open_ = c.execute("SELECT count(*) FROM harness.inbox WHERE status NOT IN ('done', 'failed')").fetchone()[0]
        if open_ == 0:
            return
        time.sleep(0.05)


def main(variant_name: str) -> int:
    variant = VARIANTS[variant_name]
    c = db.connect()
    if variant.saver == "postgres":
        from langgraph.checkpoint.postgres import PostgresSaver
        with PostgresSaver.from_conn_string(db.DSN) as saver:
            graph = build(variant, saver)
            recover(c, graph, variant)
            loop(c, graph, variant)
    else:
        graph = build(variant, InMemorySaver())
        recover(c, graph, variant)
        loop(c, graph, variant)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
