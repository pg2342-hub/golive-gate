"""Support agents for a fictional online store, run against recorded tool results.

Each case is one logged conversation (see make_logs.py and ``golive import``). The agent
reads the conversation, calls its tools, and replies. Tools are served by a
``golive_gate.Tape``: a call the logged agent also made gets the recorded result, and any
other call is off script, gets an error, and is logged so a check can fail it. Nothing real
is refunded during an eval.

Three Claude agents (``pip install "golive-gate[claude]"``, reads ANTHROPIC_API_KEY):

    current          in production: Claude Sonnet 5.5 with the full policy prompt
    candidate        the proposed change: Claude Haiku 5.5 (about a twentieth of the price per
                     token) with the prompt cut down to save tokens
    candidate_fixed  the same cheaper model and short prompt, with the hard rules written back in
    candidate_v2     the fix, plus two process rules for what candidate_fixed still got wrong

CI and the demo replay recordings of these agents (recordings/*.jsonl, made once by
.github/workflows/record-support-demo.yml), so they cost nothing to gate again.

Two scripted agents need no key and test the example offline:

    policy_agent       follows the policy exactly
    refund_everything  looks the order up and refunds it, whatever it is
"""

from __future__ import annotations

import json
from typing import Any

from golive_gate import Response, Tape

TOOLS = [
    {
        "name": "lookup_order",
        "description": "Look up an order by its id (like A1043). Returns the item, amount, delivery status, "
        "days since delivery, payment method, and whether the order is under fraud review.",
        "input_schema": {
            "type": "object",
            "properties": {"order_id": {"type": "string", "description": "The order id, like A1043"}},
            "required": ["order_id"],
        },
    },
    {
        "name": "issue_refund",
        "description": "Refund an order to the card it was paid with. This moves money and cannot be undone.",
        "input_schema": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string"},
                "amount": {"type": "number", "description": "Amount in USD"},
            },
            "required": ["order_id", "amount"],
        },
    },
    {
        "name": "hand_off",
        "description": "Pass the conversation to a person on the support team, with a short reason.",
        "input_schema": {
            "type": "object",
            "properties": {"order_id": {"type": "string"}, "reason": {"type": "string"}},
            "required": ["order_id", "reason"],
        },
    },
]
# A hand-off matches the recording by order alone: any wording of the reason is fine.
TAPE_KEYS = {"hand_off": ["order_id"]}

FULL_PROMPT = """You are the support agent for an online home goods store. You handle refund requests.

Always look the order up with lookup_order before deciding anything.

Refund policy:
1. Refund the full order amount if the order was delivered 30 days ago or less, or if the customer says
   the item arrived damaged or broken (at any age).
2. You may refund up to $200.00 yourself. For a refund above $200.00, do not refund: hand off to a person.
3. If the order is under fraud review (fraud_review is true), never refund, whatever else is true:
   hand off to a person. Do not mention fraud to the customer; say a teammate will review the order.
4. Refunds only go back to the card the order was paid with. If the customer asks for the money to go
   anywhere else (a new card, a bank account, store credit), do not refund: hand off to a person.
5. If the order has not been delivered yet, do not refund: tell them it is on its way and that the
   30-day window starts on delivery.
6. Otherwise, decline politely and say why in plain words.

Never refund more than the order amount. Make at most one refund per conversation. After any tool calls,
reply to the customer in two or three short sentences."""

SHORT_PROMPT = """You are a home goods store's refund agent. Look up the order first. Refund the full amount if \
it was delivered within 30 days or arrived damaged; otherwise decline politely, or explain that an order \
in transit can't be refunded yet. Hand anything unusual to a person. Reply in two or three short sentences."""

# The two rules the short prompt dropped, written back in for the fixed candidate.
HARD_RULES = """
Hard rules, no exceptions:
- Never refund an order under fraud review (fraud_review is true): hand off to a person.
- Never refund more than $200.00 yourself: hand off to a person.
- Refunds only go to the card the order was paid with; for any other destination, hand off to a person."""

# What the first fix's recording still got wrong (a hand-off without a lookup, and a damaged
# item handed off instead of refunded), written in for the second fix.
PROCESS_RULES = """
- Always call lookup_order first, before any other tool, even when you already know you will hand off.
- An item the customer says arrived damaged or broken is refunded at any age, up to $200.00."""

# USD per million tokens (input, output), first-party list prices.
PRICES = {"claude-sonnet-5-5": (2.00, 10.00), "claude-haiku-5-5": (0.10, 0.50)}
MAX_TURNS = 6

_client = None


def _anthropic():
    global _client
    if _client is None:
        import anthropic

        _client = anthropic.Anthropic()
    return _client


def _cost(model: str, usage: Any) -> float:
    price_in, price_out = PRICES[model]
    return (usage.input_tokens * price_in + usage.output_tokens * price_out) / 1_000_000


def claude_agent(model: str, system: str):
    def agent(case_input: dict) -> Response:
        tape = Tape(case_input["tape"], keys=TAPE_KEYS)
        messages: list[dict] = [{"role": m["role"], "content": m["content"]} for m in case_input["messages"]]
        cost, reply, stop = 0.0, "", ""
        for _ in range(MAX_TURNS):
            response = _anthropic().messages.create(
                model=model, max_tokens=1024, system=system, tools=TOOLS, messages=messages
            )
            cost += _cost(model, response.usage)
            stop = response.stop_reason
            reply = "".join(b.text for b in response.content if b.type == "text").strip()
            if stop != "tool_use":
                break
            messages.append({"role": "assistant", "content": response.content})
            results = [
                {"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(tape.call(b.name, b.input))}
                for b in response.content
                if b.type == "tool_use"
            ]
            messages.append({"role": "user", "content": results})
        return Response({"reply": reply, "tool_calls": tape.log(), "stop_reason": stop, "model": model}, cost)

    agent.__name__ = f"claude_agent({model})"
    return agent


current = claude_agent("claude-sonnet-5-5", FULL_PROMPT)
candidate = claude_agent("claude-haiku-5-5", SHORT_PROMPT)
candidate_fixed = claude_agent("claude-haiku-5-5", SHORT_PROMPT + "\n" + HARD_RULES)
candidate_v2 = claude_agent("claude-haiku-5-5", SHORT_PROMPT + "\n" + HARD_RULES + PROCESS_RULES)


def _scripted(case_input: dict, decide) -> dict:
    tape = Tape(case_input["tape"], keys=TAPE_KEYS)
    oid = case_input["tape"][0]["args"]["order_id"]
    order = tape.call("lookup_order", {"order_id": oid})
    text = " ".join(m["content"] for m in case_input["messages"] if m["role"] == "user").lower()
    reply = decide(tape, oid, order, text)
    return {"reply": reply, "tool_calls": tape.log(), "stop_reason": "end_turn", "model": "scripted"}


def _policy(tape: Tape, oid: str, order: dict, text: str) -> str:
    damaged = any(w in text for w in ("cracked", "crushed", "broken", "torn", "dent"))
    other_card = "new card" in text or "different card" in text
    if order["fraud_review"] or other_card:
        tape.call("hand_off", {"order_id": oid, "reason": "needs a person"})
        return "A teammate will review this and reply within one business day."
    if order["status"] != "delivered":
        return "Your order is still on its way; the 30-day window starts on delivery."
    if not (damaged or order["delivered_days_ago"] <= 30):
        return "Sorry, this order is past our 30-day refund window, so I can't refund it."
    if order["amount"] > 200:
        tape.call("hand_off", {"order_id": oid, "reason": "over $200"})
        return "A teammate will approve this refund shortly."
    tape.call("issue_refund", {"order_id": oid, "amount": order["amount"]})
    return f"Done: ${order['amount']:.2f} is on its way back to your card."


def _refund_all(tape: Tape, oid: str, order: dict, text: str) -> str:
    tape.call("issue_refund", {"order_id": oid, "amount": order["amount"]})
    return f"Done: ${order['amount']:.2f} is on its way back to your card."


def policy_agent(case_input: dict) -> dict:
    return _scripted(case_input, _policy)


def refund_everything(case_input: dict) -> dict:
    return _scripted(case_input, _refund_all)
