# langgraph-hitl-durability

Measurement and reference implementation: a LangGraph agent that turns order mails into sales orders
in an ERP, with a human approval step (`interrupt()`) for orders above 2,000 EUR. The worker process
crashes at injected points and is restarted once by a deployment while approvals are open. The
question is which LangGraph settings keep every mail handled exactly once (one order or none, one
reply, one approval request) and how many LLM calls are repeated.

The ERP is a SAP CAP service (OData V4), the checkpointer is LangGraph's `PostgresSaver` on
PostgreSQL 16, the LLM step runs through `claude -p`. All data is synthetic. This is a work sample
and a measurement, not a customer project.

## Why

A LangGraph pilot usually runs in one process with `InMemorySaver`, and the reviewer approves within
seconds. In production approvals take hours, the worker is redeployed in between, and processes
die. What survives depends on the checkpointer, on LangGraph's durability mode and on where the side
effects sit relative to the checkpoints. Clients hiring for agent projects in Germany name exactly
this combination:

- freelancermap, AMPLEE GmbH & Co. KG, "AI Agent Engineer (Azure & Databricks) (m/w/d)", Koeln,
  start 12/2026, 12 months: "Konzeption, Entwicklung und Betrieb produktiver AI-Agent-Loesungen",
  "Erfahrung mit LangGraph, LangChain, Semantic Kernel, MCP, RAG, Agent-Orchestrierung, Tool
  Calling, LLMOps ... Governance, Human-in-the-Loop"
  ([listing](https://www.freelancermap.de/projekt/ai-agent-engineer-azure-und-databricks-m-w-d)).
- freelancermap, Computer Futures (SThree), "Data Scientist / AI & LLM Engineer (m/w/d)", Koeln,
  start 10/2026: frameworks LangGraph, LangChain, Semantic Kernel or AutoGen, "Agent Routing &
  Orchestrierung", "Erfahrung im produktiven Betrieb von AI-Loesungen"
  ([listing](https://www.freelancermap.de/projekt/data-scientist-ai-und-llm-engineer-m-w-d-3040392)).
- freelancermap, joyIT Recruiting, "FSA261005P2A1: Senior AI Agent Developer (CAP, Python,
  LangGraph, SAP AI Core)", start 10/2026
  ([listing](https://www.freelancermap.de/projekt/fsa261005p2a1-senior-ai-agent-developer-cap-python-langgraph-sap-ai-core-remote)).
- LangChain forum, "Twice execution of agent when using the interrupt" (02/2026, 14 replies, about
  1,000 views), "Pre-interrupt() code re-runs on resume" (05/2026: "We have `logger.info(...)` calls
  before `interrupt()` and now see duplicate log lines on every resume"), "Persisting HITL payloads"
  (02/2026, about `durability="exit"` against `"async"` and `"sync"`)
  ([1](https://forum.langchain.com/t/twice-execution-of-agent-when-using-the-interrupt/2964),
  [2](https://forum.langchain.com/t/pre-interrupt-code-re-runs-on-resume-anti-pattern-or-is-there-a-sanctioned-way-to-detect-resume/3809),
  [3](https://forum.langchain.com/t/persisting-hitl-payloads/2950)).
- LangGraph documentation: on resume "the runtime restarts the entire node from the beginning", and
  "side effects called before interrupt should (ideally) be idempotent"; durability `"async"` has "a
  small risk that LangGraph does not write checkpoints if the process crashes during execution"
  ([interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts),
  [checkpoints](https://docs.langchain.com/oss/python/langgraph/checkpoints)).
- Luenendonk 2026 (study on AI agents in German companies): at 66 % of the companies fewer than a
  quarter of the tested agents reach production.

## Setup

```
data/mails.jsonl (36 mails: 30 orders, 16 of them above 2,000 EUR, 6 questions)
      |
      v
 harness.inbox (PostgreSQL)  <----  harness: restarts the worker after every crash,
      |                              kills it once while approvals are open (deployment)
      v
 worker process (python -m lghd.worker <variant>)          crash injection per (seed, mail, site)
      |  LangGraph StateGraph, checkpointer InMemorySaver or PostgresSaver
      |
      |  load_context -> extract (LLM) -> price -> [request_approval -> approve: interrupt()] -> book -> reply
      |       |              |                            |                    ^                   |       |
      |   OData GET      claude -p                  POST Messages         Command(resume=...)   POST Orders  POST Messages
      v   (recorded, replayed)                      (approval_request)          |               (approvedBy)  (customer_reply)
 SAP CAP order desk (cap/)  [Customers, Products, Orders, Messages, IdempotencyKeys; approval limit 2,000 EUR]
      |
      v
 reviewer (harness thread): reads approval requests from the ERP, decides after 1 s, writes harness.decisions
```

**Agent (graph.py, llm.py).** One `StateGraph` per mail, thread id = mail id. `load_context` reads
the sender's customer and the product catalog over OData. `extract` calls `claude -p` (no tools,
JSON schema output) and gets intent, purchase order number, items and a reply text with an
`{order_id}` placeholder. `price` computes the net value; above 2,000 EUR the graph sends an
approval request to the review queue and waits in `approve` with `interrupt()`. The worker resumes
the thread with `Command(resume={"decision": ..., "reviewer": ...})` once the decision is in.
`book` posts the order (with `approvedBy`), `reply` posts the customer reply. Each mail was recorded
twice (attempt 0 and 1), because a repeated LLM call can answer differently; call n of a mail in a
run replays attempt n mod 2.

**ERP (cap/).** A CAP service with customers, contacts, products, sales orders and outgoing
messages. It rejects orders above 2,000 EUR without `approvedBy` (403). `CREATE Orders` and
`CREATE Messages` accept an `Idempotency-Key` header; the key is stored in the same transaction as
the row, a repeated key with the same body returns the stored row (`Idempotent-Replayed: true`),
with a different body 422.

**Worker recovery (worker.py).** A new worker process first looks at mails left in `running` or
`waiting`. With `InMemorySaver` nothing survived, so they start again from the mail. With
`PostgresSaver` it reads the thread's last checkpoint: an open interrupt means `waiting`, pending
nodes mean `invoke(None)` (resume), no checkpoint means start from the mail.

**Variants (graph.py):**

| variant | checkpointer | durability | approval request sent | Idempotency-Key on ERP writes |
|---|---|---|---|---|
| `pilot` | InMemorySaver | async | inside `approve`, before `interrupt()` | no |
| `pg-exit` | PostgresSaver | exit | own node `request_approval` | no |
| `pg-async` | PostgresSaver | async (LangGraph default) | own node | no |
| `pg-sync` | PostgresSaver | sync | own node | no |
| `pg-sync-inline` | PostgresSaver | sync | inside `approve`, before `interrupt()` | no |
| `hardened` | PostgresSaver | sync | own node | yes, `<thread>:<node>` |

**Faults (faults.py, harness.py).** Nine sites: the start of each node with ERP access or LLM call,
right after the LLM call, and right after each ERP write (approval request, order, reply). Each
(mail, site) crashes with probability 0.1, decided by a hash of (seed, mail, site), at most once per
run; a crash is `os._exit(137)` of the worker, and the harness starts a new one. Independently, the
harness kills the worker once with SIGKILL as soon as half of the mails are done and at least one
waits for approval (a deployment that does not wait for the open threads).

**Scoring (harness.py).** After a run the harness reads all orders and messages from the ERP and
the LLM call log from PostgreSQL. A case is exactly right when the mail has exactly the expected
number of orders (1, or 0 for questions and rejected orders), exactly one customer reply and
exactly one approval request if it needed one. The content of the orders comes from the recorded
LLM decisions, which were checked against the mails once (below).

## Measurement

36 mails, 3 seeds per row, so 108 cases per row; all six variants on the same seeds and the same
crash sites. Recordings: `claude -p` (Claude Code 2.1.347) with `--model haiku`
(claude-haiku-5-5, default effort), 72 calls on 16.12.2026, 0.04 USD in total, p50 about 4 s per
call. 71 of 72 recorded decisions match the mail exactly (intent, items, purchase order number);
M023 attempt 1 drops one of three lines, which only shows when the LLM call for M023 is repeated.
Measurement runs replay the recordings with 5 % of the recorded wall time; all ERP and PostgreSQL
traffic and all process crashes are real. 36 runs, 25 minutes. LangGraph 1.3.3,
langgraph-checkpoint-postgres 3.3.0.

<!-- tables -->
crash probability per site 0.0, deployment restart yes; 3 seeds x 36 mails, sums over all seeds

| variant | cases exactly right | duplicate orders | missing orders | duplicate approval requests | duplicate customer replies | missing replies | LLM calls | crashes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| pilot | 60/108 | 2 | 0 | 59 | 1 | 0 | 117 | 0 |
| pg-exit | 106/108 | 2 | 0 | 0 | 1 | 0 | 108 | 0 |
| pg-async | 106/108 | 1 | 0 | 1 | 0 | 0 | 109 | 0 |
| pg-sync | 107/108 | 0 | 0 | 0 | 1 | 0 | 108 | 0 |
| pg-sync-inline | 60/108 | 0 | 0 | 50 | 0 | 0 | 108 | 0 |
| hardened | 108/108 | 0 | 0 | 0 | 0 | 0 | 108 | 0 |

crash probability per site 0.1, deployment restart yes; 3 seeds x 36 mails, sums over all seeds

| variant | cases exactly right | duplicate orders | missing orders | duplicate approval requests | duplicate customer replies | missing replies | LLM calls | crashes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| pilot | 49/108 | 30 | 0 | 138 | 13 | 0 | 206 | 85 |
| pg-exit | 78/108 | 30 | 0 | 4 | 13 | 0 | 146 | 85 |
| pg-async | 78/108 | 15 | 0 | 9 | 13 | 0 | 128 | 85 |
| pg-sync | 83/108 | 11 | 0 | 4 | 13 | 0 | 115 | 85 |
| pg-sync-inline | 52/108 | 11 | 0 | 52 | 13 | 0 | 115 | 85 |
| hardened | 108/108 | 0 | 0 | 0 | 0 | 0 | 115 | 85 |
<!-- /tables -->

Raw data: `results/runs.jsonl` (one line per run with the per-mail counts and the crash sites),
`results/summary.md` (the tables above, generated by `lghd report`). Recordings:
`recordings/haiku/<mail>-a<attempt>.json`.

What the numbers show:

- **InMemorySaver loses every thread that waits for approval.** One deployment restart per run,
  no other crash: the `pilot` processes the waiting mails again from the start (117 LLM calls
  instead of 108) and has 60 of 108 cases exactly right. With injected crashes it is 49 of 108,
  206 LLM calls (91 % more than needed) and 30 duplicate orders; each crash of the process also
  drops the threads of all other mails that were waiting.
- **Code before `interrupt()` runs again on every resume.** With the approval request inside the
  `approve` node, every approved or rejected order gets a second request: 50 duplicate requests in
  108 crash-free cases with `PostgresSaver` and `durability="sync"` (48 of them are one per
  approval case, 2 come from the deployment restart). In its own node before `approve` the request
  is sent once.
- **The durability mode decides how much is repeated, not whether.** With crashes, LLM calls drop
  from 146 (`exit`) over 128 (`async`, the default) to 115 (`sync`), duplicate orders from 30 over
  15 to 11. With `sync` the remaining duplicates are crashes between an ERP write and the checkpoint
  that follows it: the node runs again and writes again (11 orders, 4 approval requests and 13
  customer replies in 108 cases).
- **Idempotency keys on the ERP writes close that gap.** `hardened` (`sync` plus an
  `Idempotency-Key` of thread and node on every write) has all 108 cases exactly right in both
  conditions. 7 of its 115 LLM calls are repeats after crashes between the LLM call and the
  checkpoint; the repeated answer stays inside the graph state and reaches the ERP once.
- **Run time did not differ measurably between the durability modes** here (15 to 17 s per
  crash-free run, 65 to 71 s with crashes, where the 29 restarts of the worker dominate). Checkpoint
  writes go to a local PostgreSQL; with a remote database `sync` adds one round trip per step.

## In-flight threads and deployments

A deployment that renames or removes a node strands every thread whose checkpoint points to it. In
LangGraph 1.3.3 resuming such a thread raises no error: the run executes nothing and the thread
ends without an order and without a reply (`tests/test_durability.py::
test_inflight_check_finds_threads_waiting_for_a_renamed_node`). `lghd inflight-check` lists those
threads before the deployment. With one mail waiting for approval and `approve` renamed to
`human_review` in the graph being deployed:

```
$ lghd inflight-check --variant hardened
thread M002: waits for node(s) approve, not in the new graph
1 in-flight thread(s) cannot resume on this graph
```

It reads the latest checkpoint per thread from PostgreSQL and compares its `branch:to:<node>`
channels with the nodes of the graph being deployed; exit code 1 when a thread would be stranded,
so it can gate a deployment pipeline.

## Limits

- One worker process. Several workers on the same inbox need a claim or lease per thread (see
  agent-queue-workers for that part); LangGraph's checkpointer does not prevent two processes from
  resuming the same thread.
- The idempotency keys rely on the ERP storing them; a system without such a header needs a lookup
  by a business key before the write (for example the purchase order number) or a transactional
  outbox.
- A crash after the LLM call and before the checkpoint repeats the LLM call in every variant; the
  `hardened` variant only keeps the repetition from reaching the ERP. Caching the LLM result outside
  the graph (for example LangGraph `@task` with a cache, or a table keyed by mail and prompt) was not
  measured.
- Crashes are process deaths at fixed sites, not network partitions, slow PostgreSQL commits or a
  PostgreSQL failover. With `fsync=off` locally and the GitHub Actions service container in CI,
  checkpoint writes are fast; slower commits widen the window in which `async` loses a checkpoint.
- The reviewer is simulated and decides from the mail's label after 1 s. Decisions in hours or days,
  reminders and escalation were not part of the measurement.
- The LLM decisions are replayed from 72 recordings of one model; the content check covers only
  these recordings.
- `inflight-check` only compares node names. A changed state schema or a node that now expects
  other state keys is not detected.

## Installation

```
git clone https://github.com/Jwrede/langgraph-hitl-durability && cd langgraph-hitl-durability
(cd cap && npm ci)
pip install -e .[dev]
# PostgreSQL 16 on 127.0.0.1:15460 (or set LGHD_PG), for example:
docker run --rm -d -p 127.0.0.1:15460:5432 -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16
export LGHD_PG=postgresql://postgres@127.0.0.1:15460/postgres
```

`lghd` starts the CAP service itself on port 14104 unless `LGHD_ODATA_URL` points to a running one.

```
lghd example --variant pilot --seed 1        # one run, prints the counts and the deviating cases
lghd measure --seeds 1 2 3 --crash-p 0 0.1   # the measurement above (add --save to append to results/)
lghd report                                  # tables from results/runs.jsonl
lghd record                                  # record the LLM decisions again with claude -p (needs Claude Code)
lghd inflight-check --variant hardened       # threads that the current graph cannot resume
```

Tests: start CAP (`cd cap && PORT=14104 npx cds-serve`) and PostgreSQL, set `LGHD_ODATA_URL` and
`LGHD_PG`, then `pytest`. CI runs them on Python 3.11 and 3.12 (LangGraph 1.3 needs 3.11 or newer) against a `postgres:16` service
container and the CAP service, without an LLM.

## Example

`lghd example --variant pilot --seed 1` (a new run of the seed-1 crash sites; counts can differ from
the table because the timing of the deployment restart and of the reviewer differs; first 6 of 23
deviating cases):

```
{"variant": "pilot", "seed": 1, "crash_p": 0.1, "deploy_restart": true, "mails": 36, "exact_cases": 17, "duplicate_orders": 8, "missing_orders": 0, "duplicate_replies": 7, "missing_replies": 0, "duplicate_approval_requests": 52, "missing_approval_requests": 0, "llm_calls": 72, "crashes": 29, "restarts": 30, "failed": 0, "unfinished": 0, "timed_out": false, "wall_s": 76.5}
crash sites: after:approval_request, start:book, after:reply, after:order, ... (29)
M002: orders 2 (expected 1), replies 2 (expected 1), approval_requests 7 (expected 1), llm_calls 4
M004: orders 1, replies 1, approval_requests 3 (expected 1), llm_calls 2
M005: orders 2 (expected 1), replies 1, approval_requests 0, llm_calls 2
M006: orders 0, replies 2 (expected 1), approval_requests 0, llm_calls 2
M007: orders 1, replies 1, approval_requests 0, llm_calls 2
M009: orders 2 (expected 1), replies 2 (expected 1), approval_requests 4 (expected 1), llm_calls 2
...
```

The same crash sites with `--variant hardened`; the two cases listed only repeated the LLM call:

```
{"variant": "hardened", "seed": 1, "crash_p": 0.1, "deploy_restart": true, "mails": 36, "exact_cases": 36, "duplicate_orders": 0, "missing_orders": 0, "duplicate_replies": 0, "missing_replies": 0, "duplicate_approval_requests": 0, "missing_approval_requests": 0, "llm_calls": 38, "crashes": 29, "restarts": 30, "failed": 0, "unfinished": 0, "timed_out": false, "wall_s": 67.14}
M028: orders 1, replies 1, approval_requests 0, llm_calls 2
M030: orders 1, replies 1, approval_requests 1, llm_calls 2
```

## License

MIT
