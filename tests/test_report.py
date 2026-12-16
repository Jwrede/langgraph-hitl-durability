"""The summary tables are computed from the raw runs, and the README shows the current ones."""

import json

from lghd.cli import summarize
from lghd.harness import RESULTS, ROOT


def test_summary_matches_raw_runs():
    rows = [json.loads(x) for x in (RESULTS / "runs.jsonl").read_text().splitlines() if x.strip()]
    text = summarize(rows)
    assert (RESULTS / "summary.md").read_text() == text
    readme = (ROOT / "README.md").read_text()
    for block in text.strip().split("\n\n"):
        assert block in readme
