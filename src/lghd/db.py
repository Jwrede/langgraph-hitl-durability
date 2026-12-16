"""PostgreSQL: the LangGraph checkpointer tables and the harness schema (inbox, decisions, counters)."""

from __future__ import annotations

import os

import psycopg

DSN = os.environ.get("LGHD_PG", "postgresql://postgres@127.0.0.1:15460/postgres")

HARNESS_SCHEMA = """
CREATE SCHEMA IF NOT EXISTS harness;
CREATE TABLE IF NOT EXISTS harness.inbox (
  mail_id text PRIMARY KEY, mail jsonb NOT NULL,
  status text NOT NULL DEFAULT 'new',            -- new | running | waiting | done | failed
  error text, updated_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS harness.decisions (     -- what the reviewer decided, one per mail
  mail_id text PRIMARY KEY, decision text NOT NULL, reviewer text NOT NULL,
  decided_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS harness.llm_calls (     -- one row per LLM call the agent started
  id bigserial PRIMARY KEY, mail_id text NOT NULL, pid int NOT NULL, ts timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS harness.crashes (       -- injected crashes, at most one per (mail, site)
  mail_id text NOT NULL, site text NOT NULL, ts timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (mail_id, site));
"""


def connect() -> psycopg.Connection:
    return psycopg.connect(DSN, autocommit=True)


def reset_all() -> None:
    """Drops the checkpointer tables and the harness schema, then creates them again."""
    from langgraph.checkpoint.postgres import PostgresSaver
    with connect() as c:
        c.execute("DROP SCHEMA IF EXISTS harness CASCADE")
        for t in ("checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"):
            c.execute(f"DROP TABLE IF EXISTS public.{t} CASCADE")
        c.execute(HARNESS_SCHEMA)
    with PostgresSaver.from_conn_string(DSN) as saver:
        saver.setup()
