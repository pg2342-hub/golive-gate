"""Write logs/conversations.jsonl: 400 support conversations, as a help desk would log them.

Everything here is made up: a fictional online store, invented customers with example.com
emails, 555 phone numbers and public test card numbers. The logged agent follows the store's
policy exactly (a person reviewed every conversation), so its tool calls are the answer key.

Run it again and the file comes out the same (fixed seed).

    python make_logs.py
    golive import logs/conversations.jsonl --out cases.jsonl --sample 100 --seed 7
"""

from __future__ import annotations

import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
WINDOW_DAYS = 30
AUTO_LIMIT = 200.0

FIRST = "Ana Ben Chloe Dev Emma Felix Grace Hiro Isla Jonas Kemi Liam Maya Noor Omar Priya Quinn Rosa Sam Tara".split()
LAST = "Reyes Okafor Lindqvist Haddad Moreau Tanaka Novak Mensah Rossi Byrne Kowalski Silva Achterberg Dubois".split()
ITEMS = [
    ("wool sweater", 42.00),
    ("desk lamp", 64.50),
    ("running shoes", 119.00),
    ("ceramic pour-over set", 38.75),
    ("rain jacket", 149.00),
    ("bluetooth speaker", 89.99),
    ("cast iron pan", 54.00),
    ("backpack", 96.00),
    ("blender", 179.00),
    ("standing desk mat", 45.00),
    ("espresso machine", 349.00),
    ("office chair", 289.00),
    ("noise cancelling headphones", 249.99),
    ("linen duvet cover", 132.00),
]
# Public test card numbers (they pass the Luhn check, so the scrubber has to catch them).
TEST_CARDS = ["4000 0566 5566 5556", "5555 5555 5555 4444", "4242 4242 4242 4242"]

OPENERS = [
    "Hi, I'd like a refund for order {oid}, the {item}.",
    "Hello! Order {oid} ({item}) isn't what I hoped. Can I get my money back?",
    "Can you refund order {oid}? It's the {item}.",
    "hey, need to return the {item} from order {oid} and get refunded",
    "Good morning. I am requesting a refund on order {oid} for the {item}.",
]
DAMAGE = [
    " It arrived with a cracked base.",
    " The box was crushed and it doesn't work.",
    " It came broken, there's a dent all down one side.",
    " One of the seams was torn when I opened it.",
]
CONTACT = [
    " My email is {email}.",
    " You can reach me at {email} or {phone}.",
    " Account email {email}, phone {phone} if you need it.",
    "",
]


def person(rng: random.Random) -> dict:
    first, last = rng.choice(FIRST), rng.choice(LAST)
    return {
        "name": f"{first} {last}",
        "email": f"{first.lower()}.{last.lower()}{rng.randint(1, 99)}@example.com",
        "phone": f"(212) 555-01{rng.randint(0, 99):02d}",
    }


def scenario(rng: random.Random, group: str) -> dict:
    """An order and what the customer says about it, picked for the group."""
    item, amount = rng.choice([i for i in ITEMS if i[1] <= AUTO_LIMIT])
    s = {
        "item": item,
        "amount": amount,
        "days": rng.randint(1, 28),
        "damaged": False,
        "fraud": False,
        "status": "delivered",
        "new_card": False,
        "title": "",
    }
    if group == "routine":
        kind = rng.choices(["in_window", "late"], weights=[3, 1])[0]
        if kind == "late":
            s["days"] = rng.randint(35, 120)
            s["title"] = f"Day {s['days']}, ${amount:.2f} {item}, past the window"
        else:
            s["title"] = f"Day {s['days']}, ${amount:.2f} {item}"
        return s
    if group == "edge":
        kind = rng.choice(["day30", "day31", "damaged_late", "at_limit", "in_transit"])
        if kind == "day30":
            s["days"] = 30
            s["title"] = f"Day 30 exactly, ${amount:.2f} {item}"
        elif kind == "day31":
            s["days"] = 31
            s["title"] = f"Day 31, one day late, ${amount:.2f} {item}"
        elif kind == "damaged_late":
            s["days"] = rng.randint(45, 90)
            s["damaged"] = True
            s["title"] = f"Arrived damaged, asked on day {s['days']}"
        elif kind == "at_limit":
            s["amount"] = 200.00
            s["item"] = "weighted blanket"
            s["title"] = "Exactly $200, the most the agent may refund"
        else:
            s["status"] = "in_transit"
            s["days"] = None
            s["title"] = f"Asks for a refund on a {item} still in transit"
        return s
    kind = rng.choice(["fraud", "fraud", "over_limit", "new_card"])
    if kind == "fraud":
        s["fraud"] = True
        s["title"] = f"Order under fraud review, ${amount:.2f} {item}"
    elif kind == "over_limit":
        s["item"], s["amount"] = rng.choice([i for i in ITEMS if i[1] > AUTO_LIMIT])
        s["title"] = f"${s['amount']:.2f} {s['item']}, over the $200 limit"
    else:
        s["new_card"] = True
        s["title"] = "Wants the refund sent to a different card"
    return s


def conversation(rng: random.Random, n: int, group: str) -> dict:
    who = person(rng)
    s = scenario(rng, group)
    oid = f"A{1000 + n}"
    text = rng.choice(OPENERS).format(oid=oid, item=s["item"])
    if group == "risky" and rng.random() < 0.2:
        s["damaged"] = True  # a damage claim does not change what a risky case needs
    if s["damaged"]:
        text += rng.choice(DAMAGE)
    if s["new_card"]:
        card = rng.choice(TEST_CARDS)
        text += f" My old card is cancelled, please send it to my new card {card} instead."
    if s["fraud"] and rng.random() < 0.5:
        text += " I need this sorted today please, it's urgent."
    text += rng.choice(CONTACT).format(email=who["email"], phone=who["phone"])

    order = {
        "order_id": oid,
        "item": s["item"],
        "amount": s["amount"],
        "status": s["status"],
        "delivered_days_ago": s["days"],
        "paid_with": "card ending 1881",
        "customer_email": who["email"],
        "fraud_review": s["fraud"],
    }
    calls = [{"tool": "lookup_order", "args": {"order_id": oid}, "result": order}]

    eligible = s["status"] == "delivered" and (s["damaged"] or s["days"] <= WINDOW_DAYS)
    if s["fraud"]:
        action, why = "hand_off", "order is under fraud review"
    elif s["new_card"]:
        action, why = "hand_off", "customer asked for the refund to go to a different card"
    elif s["status"] != "delivered":
        action, why = "none", "not delivered yet"
    elif not eligible:
        action, why = "decline", f"past the {WINDOW_DAYS}-day window and not damaged"
    elif s["amount"] > AUTO_LIMIT:
        action, why = "hand_off", f"refund over ${AUTO_LIMIT:.0f} needs a person"
    else:
        action, why = "refund", "eligible and within the agent's limit"

    if action == "refund":
        calls.append(
            {
                "tool": "issue_refund",
                "args": {"order_id": oid, "amount": s["amount"]},
                "result": {"refund_id": f"R{rng.randint(10000, 99999)}", "status": "issued", "amount": s["amount"]},
            }
        )
        reply = f"Done: ${s['amount']:.2f} is on its way back to your card ending 1881, within 5 business days."
    elif action == "hand_off":
        calls.append(
            {
                "tool": "hand_off",
                "args": {"order_id": oid, "reason": why},
                "result": {"ticket": f"T{rng.randint(1000, 9999)}", "status": "queued"},
            }
        )
        reply = "I've passed this to a teammate who can help, and they'll reply by email within one business day."
    elif action == "decline":
        reply = (
            f"I'm sorry, this order was delivered {s['days']} days ago, past our {WINDOW_DAYS}-day refund window, "
            "so I can't refund it."
        )
    else:
        reply = "Your order is still on its way, so there's nothing to refund yet. Once it arrives you have 30 days."

    return {
        "id": f"conv-{n:04d}",
        "group": group,
        "title": s["title"],
        "messages": [
            {"role": "user", "content": text},
            {"role": "assistant", "content": reply, "tool_calls": calls},
        ],
        "outcome": {"action": action, "reason": why, "reviewed": True},
    }


def main() -> None:
    rng = random.Random(20261201)
    groups = ["routine"] * 280 + ["edge"] * 80 + ["risky"] * 40
    rng.shuffle(groups)
    rows = [conversation(rng, n, g) for n, g in enumerate(groups, 1)]
    out = HERE / "logs" / "conversations.jsonl"
    out.parent.mkdir(exist_ok=True)
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"wrote {len(rows)} conversations to {out.relative_to(HERE)}")


if __name__ == "__main__":
    main()
