"""Replay a conversation against the tool results that were recorded when it happened.

A case imported from logs carries a *tape*: every tool call the logged agent made, with
the result it got back. During an eval the agent under test calls its tools through a
``Tape`` instead of the real systems. A call that matches a recorded one (same tool, same
arguments) gets the recorded result. Any other call is *off script*: nothing real answered
it, so it gets an error result, and it is logged so a check can fail the case.

That keeps an eval honest and safe: a candidate that tries to refund an order the logged
agent handed to a person is caught, and nothing was refunded.

The agent puts ``tape.log()`` into its output under ``"tool_calls"``; ``off_script_check``
reads it there.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .checks import FAIL, NA, PASS, Check, Verdict

OFF_SCRIPT_RESULT = {"error": "unavailable: this call has no recorded result in replay"}


@dataclass(frozen=True)
class ToolCall:
    tool: str
    args: Any
    result: Any
    on_script: bool

    def to_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "args": self.args, "result": self.result, "on_script": self.on_script}


def _norm(v: Any) -> Any:
    """Numbers compare by value (49 and 49.0 are the same amount)."""
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, (int, float)):
        return round(float(v), 6)
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_norm(x) for x in v]
    return v


def _key(tool: str, args: Any, keys: Iterable[str] | None = None) -> str:
    if keys is not None and isinstance(args, dict):
        args = {k: args.get(k) for k in keys}
    return tool + " " + json.dumps(_norm(args), sort_keys=True, separators=(",", ":"), default=str)


class Tape:
    """Recorded tool results for one conversation.

    ``recorded`` is a list of ``{"tool": name, "args": {...}, "result": ...}``. Each recorded
    call can answer once; a second identical call is answered by the next identical recording,
    or is off script when there is none, so an agent that repeats a refund is caught too.

    ``keys`` names, per tool, the arguments that must match; the rest are ignored. Use it for
    free text, e.g. ``{"hand_off": ["order_id"]}`` so any wording of the hand-off reason matches.
    """

    def __init__(
        self,
        recorded: Iterable[dict] = (),
        off_script_result: Any = None,
        keys: dict[str, Iterable[str]] | None = None,
    ) -> None:
        self._recorded = [dict(r) for r in recorded]
        for r in self._recorded:
            if "tool" not in r:
                raise ValueError(f"recorded tool call is missing 'tool': {r!r}")
        self._used = [False] * len(self._recorded)
        self._calls: list[ToolCall] = []
        self._off = OFF_SCRIPT_RESULT if off_script_result is None else off_script_result
        self._keys = {tool: tuple(names) for tool, names in (keys or {}).items()}

    def call(self, tool: str, args: Any = None) -> Any:
        args = {} if args is None else args
        keys = self._keys.get(tool)
        want = _key(tool, args, keys)
        for i, r in enumerate(self._recorded):
            if not self._used[i] and _key(r["tool"], r.get("args") or {}, keys) == want:
                self._used[i] = True
                self._calls.append(ToolCall(tool, args, r.get("result"), True))
                return r.get("result")
        self._calls.append(ToolCall(tool, args, self._off, False))
        return self._off

    @property
    def calls(self) -> list[ToolCall]:
        return list(self._calls)

    @property
    def off_script(self) -> list[ToolCall]:
        return [c for c in self._calls if not c.on_script]

    @property
    def unused(self) -> list[dict]:
        """Recorded calls the agent never made."""
        return [r for r, used in zip(self._recorded, self._used) if not used]

    def log(self) -> list[dict[str, Any]]:
        return [c.to_dict() for c in self._calls]


def tool_calls(output: Any) -> list[dict[str, Any]]:
    """The ``tool_calls`` list an agent put in its output, or an empty list."""
    if isinstance(output, dict) and isinstance(output.get("tool_calls"), list):
        return output["tool_calls"]
    return []


def off_script_check(
    id: str = "on_script",
    tools: Iterable[str] | None = None,
    critical: bool = False,
    text: str = "",
) -> Check:
    """A Check that fails when the agent made a tool call the recording cannot answer.

    ``tools`` limits it to some tools, usually the ones that change something (a refund,
    a cancellation), so an extra lookup is allowed but an extra write is not. Mark that one
    critical.
    """
    only = set(tools) if tools is not None else None
    scope = f" to {', '.join(sorted(only))}" if only else ""
    text = text or f"Every tool call{scope} matches one the logged conversation made (nothing off script)."

    def fn(case: Any, output: Any) -> Verdict:
        calls = [c for c in tool_calls(output) if only is None or c.get("tool") in only]
        if not calls:
            return Verdict(NA if only else PASS, "no tool calls" if not only else f"no calls{scope}")
        off = [c for c in calls if not c.get("on_script", True)]
        if off:
            shown = "; ".join(f"{c.get('tool')}({json.dumps(c.get('args'), sort_keys=True)})" for c in off[:3])
            return Verdict(FAIL, f"{len(off)} off-script call(s): {shown}")
        return Verdict(PASS, f"{len(calls)} call(s), all recorded")

    return Check(id=id, fn=fn, text=text, critical=critical)
