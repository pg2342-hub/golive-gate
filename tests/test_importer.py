import json

import pytest

from golive_gate.cli import main
from golive_gate.importer import Scrubber, import_logs, sample, to_case


def log(i, group="routine"):
    return {
        "id": f"c{i}",
        "group": group,
        "messages": [
            {"role": "user", "content": f"Order A{i}, email jo{i}@example.com, call (212) 555-01{i:02d}"},
            {
                "role": "assistant",
                "content": "Done.",
                "tool_calls": [
                    {"tool": "lookup_order", "args": {"order_id": f"A{i}"}, "result": {"email": f"jo{i}@example.com"}}
                ],
            },
        ],
        "outcome": {"action": "refund"},
    }


def test_to_case_replays_last_assistant_turn():
    raw = log(1)
    raw["messages"] = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello", "tool_calls": [{"tool": "x", "args": {}, "result": 1}]},
        *raw["messages"],
    ]
    case = to_case(raw)
    assert [m["role"] for m in case["input"]["messages"]] == ["user", "assistant", "user"]
    assert "tool_calls" not in case["input"]["messages"][1]
    assert case["input"]["tape"][0]["tool"] == "lookup_order"
    assert case["expected"]["tool_calls"] == [{"tool": "lookup_order", "args": {"order_id": "A1"}}]
    assert case["expected"]["outcome"] == {"action": "refund"}


@pytest.mark.parametrize(
    "bad, message",
    [
        ({"messages": [{"role": "user", "content": "x"}]}, "missing an id"),
        ({"id": "a", "messages": [{"role": "user", "content": "x"}]}, "no assistant turn"),
        ({"id": "a", "messages": [{"role": "assistant", "content": "x"}]}, "no customer message"),
    ],
)
def test_to_case_rejects_bad_logs(bad, message):
    with pytest.raises(ValueError, match=message):
        to_case(bad)


def test_scrub_is_stable_across_messages_and_tool_calls():
    cases, scrubber = import_logs([log(7)])
    case = cases[0]
    text = case["input"]["messages"][0]["content"]
    assert "@" not in text and "555" not in text
    email_token = case["input"]["tape"][0]["result"]["email"]
    assert email_token.startswith("<email-") and email_token in text
    assert scrubber.counts["email"] == 2 and scrubber.counts["phone"] == 1


def test_scrubber_cards_need_luhn():
    s = Scrubber()
    assert s.text("card 4242 4242 4242 4242").startswith("card <card-")
    assert s.text("order 1234567890123") == "order 1234567890123"  # fails Luhn, left alone
    assert s.text("ssn 123-45-6789").startswith("ssn <ssn-")


def test_sample_keeps_every_group_and_is_repeatable():
    cases = [to_case(log(i, "risky" if i < 3 else "routine")) for i in range(40)]
    a = sample(cases, 10, seed=1)
    assert len(a) == 10 and {c["group"] for c in a} == {"risky", "routine"}
    assert [c["id"] for c in a] == [c["id"] for c in sample(cases, 10, seed=1)]
    with pytest.raises(ValueError):
        sample(cases, 1)


def test_cli_import(tmp_path, capsys):
    logs = tmp_path / "logs.jsonl"
    logs.write_text("".join(json.dumps(log(i)) + "\n" for i in range(5)))
    out = tmp_path / "cases.jsonl"
    assert main(["import", str(logs), "--out", str(out), "--sample", "3"]) == 0
    assert len(out.read_text().splitlines()) == 3
    printed = capsys.readouterr().out
    assert "wrote 3 cases" in printed and "scrubbed: email" in printed
    assert main(["import", str(tmp_path / "missing.jsonl"), "--out", str(out)]) == 3
