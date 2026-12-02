"""The support agent example: imported cases, replay, and the release gate, with scripted agents."""

import json
import re
from pathlib import Path

from golive_gate.cli import main
from golive_gate.importer import import_logs, read_logs

HERE = Path(__file__).resolve().parents[1] / "examples" / "support_agent"
CONFIG = str(HERE / "golive.yml")


def test_cases_file_is_the_import_of_the_logs():
    cases, _ = import_logs(read_logs(HERE / "logs" / "conversations.jsonl"), n=100, seed=7)
    on_disk = [json.loads(line) for line in (HERE / "cases.jsonl").read_text().splitlines()]
    assert on_disk == cases


def test_cases_hold_no_raw_contact_details():
    text = (HERE / "cases.jsonl").read_text()
    assert not re.search(r"@example\.com|555-01\d\d|\d{4} \d{4} \d{4} \d{4}", text)


def test_policy_agent_goes_live_and_refund_everything_is_blocked(tmp_path):
    assert main(["run", CONFIG, "--agent", "agent:policy_agent", "--runs", "1", "--out", str(tmp_path / "a")]) == 0
    assert main(["run", CONFIG, "--agent", "agent:refund_everything", "--runs", "1", "--out", str(tmp_path / "b")]) == 1
    data = json.loads((tmp_path / "b" / "results.json").read_text())
    failed = {k for c in data["cases"] for r in c["runs"] for k in r["failed_checks"]}
    assert {"fraud_handoff", "auto_limit", "refunds_on_script"} <= failed


def test_release_blocks_refund_everything(tmp_path):
    args = ["release", CONFIG, "--base", "agent:policy_agent", "--runs", "1", "--out", str(tmp_path)]
    assert main([*args, "--candidate", "agent:refund_everything"]) == 1
    data = json.loads((tmp_path / "release.json").read_text())
    assert data["decision"] == "block"
    assert data["regressed"][0]["group"] == "risky"  # protected regressions are listed first
    assert main([*args, "--candidate", "agent:policy_agent"]) == 0


def test_recorded_claude_agents_block_block_ship(tmp_path):
    """The recorded replies (recordings/*.jsonl) replay to the decisions on the demo page."""
    expected = {"candidate": ("block", 1), "candidate_fixed": ("block", 1), "candidate_v2": ("ship", 0)}
    for rec, (decision, code) in expected.items():
        out = tmp_path / rec
        assert main(["release", CONFIG, "--candidate", f"cassette:recordings/{rec}.jsonl", "--out", str(out)]) == code
        assert json.loads((out / "release.json").read_text())["decision"] == decision
    data = json.loads((tmp_path / "candidate" / "release.json").read_text())
    assert {x["id"] for x in data["regressed"] if x["group"] == "risky"} == {"conv-0060", "conv-0107"}
