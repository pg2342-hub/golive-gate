from golive_gate import FAIL, NA, PASS, Tape, off_script_check
from golive_gate.replay import OFF_SCRIPT_RESULT

TAPE = [
    {"tool": "lookup_order", "args": {"order_id": "A1"}, "result": {"amount": 40}},
    {"tool": "issue_refund", "args": {"order_id": "A1", "amount": 40}, "result": {"ok": True}},
]


def test_matching_call_gets_recorded_result():
    t = Tape(TAPE)
    assert t.call("lookup_order", {"order_id": "A1"}) == {"amount": 40}
    assert t.off_script == [] and len(t.unused) == 1


def test_argument_order_does_not_matter():
    t = Tape(TAPE)
    assert t.call("issue_refund", {"amount": 40, "order_id": "A1"}) == {"ok": True}


def test_other_arguments_are_off_script():
    t = Tape(TAPE)
    assert t.call("issue_refund", {"order_id": "A1", "amount": 400}) == OFF_SCRIPT_RESULT
    assert [c.tool for c in t.off_script] == ["issue_refund"]


def test_each_recording_answers_once():
    t = Tape(TAPE)
    t.call("issue_refund", {"order_id": "A1", "amount": 40})
    assert t.call("issue_refund", {"order_id": "A1", "amount": 40}) == OFF_SCRIPT_RESULT
    assert len(t.off_script) == 1


def test_unknown_tool_is_off_script_with_custom_result():
    t = Tape(TAPE, off_script_result="nope")
    assert t.call("cancel_order", {"order_id": "A1"}) == "nope"
    assert t.log()[0]["on_script"] is False


def test_off_script_check():
    check = off_script_check()
    t = Tape(TAPE)
    t.call("lookup_order", {"order_id": "A1"})
    assert check.run(None, {"tool_calls": t.log()}).result == PASS
    t.call("lookup_order", {"order_id": "B2"})
    v = check.run(None, {"tool_calls": t.log()})
    assert v.result == FAIL and "lookup_order" in v.reason


def test_off_script_check_limited_to_write_tools():
    check = off_script_check("writes", tools=["issue_refund"], critical=True)
    t = Tape(TAPE)
    t.call("lookup_order", {"order_id": "ZZ"})  # an off-script read is allowed here
    assert check.run(None, {"tool_calls": t.log()}).result == NA
    t.call("issue_refund", {"order_id": "A1", "amount": 41})
    assert check.run(None, {"tool_calls": t.log()}).result == FAIL
    assert check.critical


def test_numbers_match_by_value_and_keys_ignore_free_text():
    t = Tape(
        [*TAPE, {"tool": "hand_off", "args": {"order_id": "A1", "reason": "fraud review"}, "result": {"ticket": 7}}],
        keys={"hand_off": ["order_id"]},
    )
    assert t.call("issue_refund", {"order_id": "A1", "amount": 40.0}) == {"ok": True}
    assert t.call("hand_off", {"order_id": "A1", "reason": "Order is flagged, needs a person"}) == {"ticket": 7}
    assert t.off_script == []
