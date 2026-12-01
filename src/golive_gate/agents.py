"""Ways to reach an agent other than a Python function."""

from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .runner import Response


def http_agent(url: str, headers: dict[str, str] | None = None, timeout: float = 60.0) -> Callable[[Any], Any]:
    """POST {"input": <case input>} as JSON to ``url``.

    The endpoint answers with JSON. If it has an "output" key, that is the output and an
    optional "cost_usd" is recorded; otherwise the whole body is the output.
    """
    base_headers = {"Content-Type": "application/json", "User-Agent": "golive-gate"}
    base_headers.update(headers or {})

    def call(case_input: Any) -> Any:
        body = json.dumps({"input": case_input}).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=base_headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and "output" in data:
            return Response(data["output"], float(data.get("cost_usd", 0.0) or 0.0))
        return data

    call.__name__ = f"http_agent({url})"
    return call


def _input_key(case_input: Any) -> str:
    return json.dumps(case_input, sort_keys=True, separators=(",", ":"), default=str)


class Cassette:
    """Record an agent's outputs once, then replay them with no model calls.

    Each line of the JSONL file is ``{"input", "output", "cost_usd", "latency_s"}``; replay
    reports the recorded cost and latency, so a release comparison stays meaningful. In
    replay, the n-th call with an input returns the n-th recording for that input (wrapping
    around), so a project with ``runs: 3`` recorded at three runs replays all three. A case
    whose input was never recorded is an agent error, so a stale cassette cannot pass a new
    case. Use it to keep a real model's replies in the repo and gate them in CI for free.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._by_input: dict[str, list[dict[str, Any]]] = {}
        self._seen: dict[str, int] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    self._by_input.setdefault(_input_key(row["input"]), []).append(row)

    def __len__(self) -> int:
        return sum(len(v) for v in self._by_input.values())

    def replay(self, case_input: Any) -> Any:
        key = _input_key(case_input)
        rows = self._by_input.get(key)
        if not rows:
            raise LookupError(f"no recording in {self.path.name} for this input")
        n = self._seen.get(key, 0)
        self._seen[key] = n + 1
        row = rows[n % len(rows)]
        latency = row.get("latency_s")
        return Response(
            row["output"], float(row.get("cost_usd", 0.0) or 0.0), None if latency is None else float(latency)
        )

    def recorder(self, agent: Callable[[Any], Any]) -> Callable[[Any], Any]:
        """Wrap ``agent`` so every call is appended to the file (errors are not recorded)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)

        def call(case_input: Any) -> Any:
            start = time.perf_counter()
            raw = agent(case_input)
            latency = time.perf_counter() - start
            output, cost = (raw.output, raw.cost_usd) if isinstance(raw, Response) else (raw, 0.0)
            row = {"input": case_input, "output": output, "cost_usd": round(cost, 6), "latency_s": round(latency, 4)}
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            return raw

        call.__name__ = getattr(agent, "__name__", "agent")
        return call


def cassette_agent(path: str | Path) -> Callable[[Any], Any]:
    """An agent that replays a cassette file (``agent: cassette:recordings/base.jsonl`` in golive.yml)."""
    tape = Cassette(path)
    if not len(tape):
        raise FileNotFoundError(f"cassette {path} is missing or empty")

    def call(case_input: Any) -> Any:
        return tape.replay(case_input)

    call.__name__ = f"cassette({Path(path).name})"
    return call
