"""Turn logged conversations into eval cases: ``golive import logs.jsonl --out cases.jsonl``.

One conversation per line of JSONL::

    {"id": "c-0193",
     "group": "risky",                              # optional, default "default"
     "title": "Refund to a new card",               # optional
     "messages": [
       {"role": "user", "content": "Hi, order A1043 ..."},
       {"role": "assistant", "content": "...", "tool_calls": [
          {"tool": "lookup_order", "args": {"order_id": "A1043"}, "result": {...}}]},
       {"role": "user", "content": "Can it go to my new card?"},
       {"role": "assistant", "content": "A teammate will ...", "tool_calls": [...]}],
     "outcome": {...}}                              # optional, any labels a reviewer added

The case replays the **last assistant turn**: its input is every message before that turn
(earlier tool calls left out) plus the tape of tool calls the logged agent made in it, and
its expected value is what the logged agent did: the tool calls it made (without results),
its reply, and the outcome labels. Import only conversations a person has reviewed as
right, since the logged agent becomes the answer key.

Scrubbing replaces emails, phone numbers, card numbers and US social security numbers in
every string, tool arguments and results included, with a placeholder made from a hash of
the value (``<email-3f2a1c>``). The same value always gets the same placeholder, so a
customer's email in a message still matches the same email in a recorded tool call. It is
pattern matching, not a guarantee: names and street addresses are not caught.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

_PATTERNS = [
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("card", re.compile(r"\b(?:\d[ -]?){12,18}\d\b")),
    ("phone", re.compile(r"(?<![\w-])(?:\+?1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?![\w-])")),
]


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


class Scrubber:
    """Replace personal data in strings with stable placeholders, counting what it replaced."""

    def __init__(self, salt: str = "") -> None:
        self.salt = salt
        self.counts: Counter[str] = Counter()

    def _token(self, kind: str, value: str) -> str:
        digest = hashlib.sha256((self.salt + kind + value.lower()).encode("utf-8")).hexdigest()[:6]
        self.counts[kind] += 1
        return f"<{kind}-{digest}>"

    def text(self, s: str) -> str:
        for kind, pattern in _PATTERNS:

            def sub(m: re.Match, kind: str = kind) -> str:
                value = m.group(0)
                if kind == "card":
                    digits = re.sub(r"\D", "", value)
                    if not (13 <= len(digits) <= 19 and _luhn(digits)):
                        return value  # an order number or a long amount, not a card
                    value = digits
                if kind == "phone":
                    value = re.sub(r"\D", "", value)[-10:]
                return self._token(kind, value)

            s = pattern.sub(sub, s)
        return s

    def value(self, v: Any) -> Any:
        if isinstance(v, str):
            return self.text(v)
        if isinstance(v, list):
            return [self.value(x) for x in v]
        if isinstance(v, dict):
            return {k: self.value(x) for k, x in v.items()}
        return v


def read_logs(path: str | Path) -> list[dict]:
    rows = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path} line {n} is not JSON: {exc}") from exc
    if not rows:
        raise ValueError(f"{path} has no conversations")
    return rows


def to_case(log: dict) -> dict:
    """One logged conversation to one case dict (see the module docstring)."""
    cid = log.get("id")
    messages = log.get("messages")
    if not cid:
        raise ValueError(f"logged conversation is missing an id: {str(log)[:80]}")
    if not isinstance(messages, list) or not messages:
        raise ValueError(f"conversation {cid!r} has no messages")
    last = max((i for i, m in enumerate(messages) if m.get("role") == "assistant"), default=None)
    if last is None:
        raise ValueError(f"conversation {cid!r} has no assistant turn to replay")
    if not any(m.get("role") == "user" for m in messages[:last]):
        raise ValueError(f"conversation {cid!r} has no customer message before the last assistant turn")
    history = [{"role": m["role"], "content": m.get("content", "")} for m in messages[:last]]
    turn = messages[last]
    tape = [
        {"tool": c["tool"], "args": c.get("args") or {}, "result": c.get("result")} for c in turn.get("tool_calls", [])
    ]
    case = {
        "id": str(cid),
        "group": str(log.get("group", "default")),
        "input": {"messages": history, "tape": tape},
        "expected": {
            "tool_calls": [{"tool": c["tool"], "args": c["args"]} for c in tape],
            "reply": turn.get("content", ""),
            "outcome": log.get("outcome"),
        },
    }
    if log.get("title"):
        case["title"] = str(log["title"])
    if log.get("tags"):
        case["tags"] = list(log["tags"])
    return case


def sample(cases: list[dict], n: int | None, seed: int = 0) -> list[dict]:
    """Up to ``n`` cases, drawn from each group in proportion, every group kept at least once."""
    if n is None or n >= len(cases):
        return list(cases)
    if n < 1:
        raise ValueError("sample must be 1 or more")
    groups: dict[str, list[dict]] = {}
    for c in cases:
        groups.setdefault(c["group"], []).append(c)
    if n < len(groups):
        raise ValueError(f"sample of {n} is smaller than the {len(groups)} groups; every group needs a case")
    rng = random.Random(seed)
    share = {g: max(1, round(n * len(rows) / len(cases))) for g, rows in groups.items()}
    # Fix rounding so the shares add up to n, taking from or giving to the largest groups first.
    order = sorted(groups, key=lambda g: -len(groups[g]))
    i = 0
    while sum(share.values()) != n:
        g = order[i % len(order)]
        if sum(share.values()) > n and share[g] > 1:
            share[g] -= 1
        elif sum(share.values()) < n and share[g] < len(groups[g]):
            share[g] += 1
        i += 1
    picked = {id(c) for g, rows in groups.items() for c in rng.sample(rows, min(share[g], len(rows)))}
    return [c for c in cases if id(c) in picked]


def import_logs(
    logs: Iterable[dict], n: int | None = None, seed: int = 0, scrub: bool = True, salt: str = ""
) -> tuple[list[dict], Scrubber]:
    """Logged conversations to scrubbed, sampled case dicts. Returns the cases and the scrubber (for counts)."""
    cases = [to_case(log) for log in logs]
    seen: set[str] = set()
    for c in cases:
        if c["id"] in seen:
            raise ValueError(f"duplicate conversation id {c['id']!r}")
        seen.add(c["id"])
    cases = sample(cases, n, seed)
    scrubber = Scrubber(salt)
    if scrub:
        cases = [scrubber.value(c) for c in cases]
    return cases, scrubber


def write_cases(cases: list[dict], path: str | Path) -> None:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() == ".jsonl":
        out.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases), encoding="utf-8")
    elif out.suffix.lower() == ".json":
        out.write_text(json.dumps({"cases": cases}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    else:
        raise ValueError(f"write cases to a .jsonl or .json file, not {out.suffix or 'no extension'}")
