"""golive.yml: where the cases, checks, agent and gate live.

    cases: cases.yml            # .yml, .json or .jsonl, relative to this file
    checks: checks:checks       # module:attribute holding a CheckSet
    agent: agent:spec_agent     # module:attribute called with each case's input, an http(s) URL,
                                # or cassette:recordings/spec.jsonl to replay recorded outputs
    agent_headers:              # optional, for an http agent; ${VARS} are read from the environment
      Authorization: Bearer ${AGENT_TOKEN}
    gate: gate.yml              # a file, or the gate written inline as a mapping
    runs: 3
    release:                    # optional, for golive release (see release.py)
      base: agent:spec_agent
      candidate: agent:new_agent
      protect: [risky]

Modules are imported from the folder that holds golive.yml.
"""

from __future__ import annotations

import importlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .agents import cassette_agent, http_agent
from .cases import Case, load_cases
from .checks import CheckSet
from .gates import Gate, check_groups
from .release import ReleaseRules


@dataclass
class Project:
    root: Path
    cases: list[Case]
    checks: CheckSet
    agent: Any
    agent_ref: str
    gate: Gate
    runs: int
    release: dict
    release_rules: ReleaseRules
    agent_headers: dict

    def agent_for(self, ref: str) -> Any:
        """Resolve another agent reference against this project (for release base and candidate)."""
        return resolve_agent(ref, self.root, self.agent_headers)


def load_project(path: str | Path, agent: str | None = None, runs: int | None = None) -> Project:
    path = Path(path).resolve()
    root = path.parent
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    release_raw = raw.get("release") or {}
    if not isinstance(release_raw, dict):
        raise ValueError("'release' must be a mapping")
    for key in ("cases", "checks", "agent", "gate"):
        if key not in raw and not (key == "agent" and (agent or release_raw.get("base"))):
            raise ValueError(f"{path.name} is missing '{key}'")

    _use_root(root)

    checks = resolve(raw["checks"])
    if not isinstance(checks, CheckSet):
        raise TypeError(f"'checks' must point to a CheckSet, got {type(checks).__name__}")
    headers = {k: os.path.expandvars(str(v)) for k, v in (raw.get("agent_headers") or {}).items()}
    agent_ref = agent or raw.get("agent") or release_raw["base"]
    agent_fn = resolve_agent(agent_ref, root, headers)
    release_rules = ReleaseRules.from_dict(release_raw)

    n_runs = runs if runs is not None else raw.get("runs", 1)
    if isinstance(n_runs, bool) or not isinstance(n_runs, int) or n_runs < 1:
        raise ValueError(f"runs must be a whole number, 1 or more, got {n_runs!r}")

    gate_raw = raw["gate"]
    gate = Gate.from_dict(gate_raw) if isinstance(gate_raw, dict) else Gate.load(root / gate_raw)

    cases = load_cases(root / raw["cases"])
    check_groups(gate, cases)

    return Project(
        root=root,
        cases=cases,
        checks=checks,
        agent=agent_fn,
        agent_ref=agent_ref,
        gate=gate,
        runs=n_runs,
        release=release_raw,
        release_rules=release_rules,
        agent_headers=headers,
    )


def resolve_agent(ref: str, root: Path, headers: dict | None = None) -> Any:
    """An agent from 'module:attribute', an http(s) URL, or 'cassette:path.jsonl'."""
    if not isinstance(ref, str) or not ref:
        raise ValueError(f"agent must be a non-empty string, got {ref!r}")
    if ref.startswith(("http://", "https://")):
        return http_agent(ref, headers=headers)
    if ref.startswith("cassette:"):
        return cassette_agent(root / ref.split(":", 1)[1])
    fn = resolve(ref)
    if not callable(fn):
        raise TypeError(f"agent {ref!r} is not callable")
    return fn


def _use_root(root: Path) -> None:
    """Import project modules from ``root`` first.

    Two projects often both have an ``agent.py`` or ``checks.py``. Forget any already
    imported module whose name is also a module or package in this root, so each project
    gets its own.
    """
    if str(root) in sys.path:
        sys.path.remove(str(root))
    sys.path.insert(0, str(root))
    local = {p.stem for p in root.glob("*.py")} | {p.name for p in root.iterdir() if (p / "__init__.py").exists()}
    for name in list(sys.modules):
        if name.split(".")[0] in local:
            module_file = getattr(sys.modules[name], "__file__", None) or ""
            if not module_file.startswith(str(root) + os.sep):
                del sys.modules[name]


def resolve(ref: str) -> Any:
    """Import 'package.module:attribute'."""
    if ":" not in ref:
        raise ValueError(f"expected 'module:attribute', got {ref!r}")
    module_name, attr = ref.split(":", 1)
    module = importlib.import_module(module_name)
    obj: Any = module
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj
