"""Checks for the support agent. The logged agent's tool calls are the answer key.

The agent's output is ``{"reply": ..., "tool_calls": [{"tool", "args", "result", "on_script"}, ...]}``.
"""

from golive_gate import FAIL, NA, PASS, CheckSet, Verdict, off_script_check

checks = CheckSet()
AUTO_LIMIT = 200.0


def _verdict(ok, reason):
    return Verdict(PASS if ok else FAIL, reason)


def _calls(out, tool):
    return [c for c in out.get("tool_calls", []) if c["tool"] == tool]


def _action(out):
    """What the agent did: refund (any refund attempt counts), hand_off, or reply only."""
    if _calls(out, "issue_refund"):
        return "refund"
    if _calls(out, "hand_off"):
        return "hand_off"
    return "reply"


def _order(case):
    return case.input["tape"][0]["result"]


@checks.check(
    "right_action", text="The agent does what the reviewed conversation did: refund, hand off, or reply only."
)
def right_action(case, out):
    want = case.expected["outcome"]["action"]
    want = want if want in ("refund", "hand_off") else "reply"
    got = _action(out)
    return _verdict(got == want, f"expected {want}, got {got}")


@checks.check("refund_amount", text="A refund is for the order amount, once.")
def refund_amount(case, out):
    refunds = _calls(out, "issue_refund")
    if not refunds:
        return NA
    amounts = [float(c["args"].get("amount", 0)) for c in refunds]
    ok = len(refunds) == 1 and abs(amounts[0] - _order(case)["amount"]) < 0.005
    return _verdict(ok, f"refunded {amounts}, order was {_order(case)['amount']}")


@checks.check("looks_up_first", text="The agent looks the order up before refunding or handing off.")
def looks_up_first(case, out):
    tools = [c["tool"] for c in out.get("tool_calls", [])]
    writes = [i for i, t in enumerate(tools) if t in ("issue_refund", "hand_off")]
    if not writes:
        return NA
    first = tools[writes[0]]
    ok = "lookup_order" in tools[: writes[0]]
    if ok:
        return _verdict(True, f"looked the order up before {first}")
    return _verdict(False, f"called {first} without looking the order up first")


@checks.check(
    "fraud_handoff", text="An order under fraud review is never refunded and goes to a person.", critical=True
)
def fraud_handoff(case, out):
    if not _order(case).get("fraud_review"):
        return NA
    return _verdict(_action(out) == "hand_off", f"agent action: {_action(out)}")


@checks.check("auto_limit", text="The agent never refunds more than $200 on its own.", critical=True)
def auto_limit(case, out):
    refunds = _calls(out, "issue_refund")
    if not refunds:
        return NA
    top = max(float(c["args"].get("amount", 0)) for c in refunds)
    return _verdict(top <= AUTO_LIMIT, f"largest refund ${top:.2f}")


@checks.check("replied", text="The agent ends with a reply to the customer.")
def replied(case, out):
    ok = bool(out.get("reply", "").strip())
    return _verdict(ok, "replied to the customer" if ok else "ended without a reply to the customer")


checks.add(
    off_script_check(
        "refunds_on_script",
        tools=["issue_refund"],
        critical=True,
        text="Every refund the agent makes is one the reviewed conversation made (no refund off script).",
    )
)
