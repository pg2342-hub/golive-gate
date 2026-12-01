"""Release gate: run the agent in production (base) and a candidate on the same cases, and
decide whether the candidate ships.

    ship   the candidate passes the go-live gate and breaks none of the release rules
    hold   only soft rules broke (a partial gate, more regressions or cost than allowed)
    block  the candidate fails the go-live gate, adds a critical failure, or regresses
           a case in a protected group

A better overall score never buys a regression in a protected group: a cheaper model that
passes 4 more routine cases but stops handing fraud to a person is blocked.

Release rules live under ``release:`` in golive.yml::

    release:
      base: agent:current_agent           # or cassette:recordings/current.jsonl
      candidate: agent:candidate_agent
      protect: [risky]                    # any regression in these groups blocks
      max_regressions: 2                  # more than this elsewhere holds
      max_cost_increase: 0.10             # cost per case may rise 10%, more holds
      max_latency_increase: 0.50          # optional, same for mean latency

Everything is computed from two results dicts (``report.to_dict``), so stored results
from an earlier release can stand in for the base.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .analysis import check_results

SHIP, HOLD, BLOCK = "ship", "hold", "block"
_RANK = {BLOCK: 0, HOLD: 1, SHIP: 2}


@dataclass(frozen=True)
class ReleaseRules:
    protect: tuple[str, ...] = ()
    max_regressions: int = 0
    max_cost_increase: float | None = None
    max_latency_increase: float | None = None

    @classmethod
    def from_dict(cls, raw: dict | None) -> ReleaseRules:
        raw = raw or {}
        protect = raw.get("protect", ())
        if isinstance(protect, str):
            protect = (protect,)
        max_reg = raw.get("max_regressions", 0)
        if isinstance(max_reg, bool) or not isinstance(max_reg, int) or max_reg < 0:
            raise ValueError(f"release max_regressions must be a whole number, 0 or more, got {max_reg!r}")
        out = {}
        for key in ("max_cost_increase", "max_latency_increase"):
            v = raw.get(key)
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
                raise ValueError(f"release {key} must be a share, 0 or more (0.10 is 10%), got {v!r}")
            out[key] = None if v is None else float(v)
        return cls(protect=tuple(str(g) for g in protect), max_regressions=max_reg, **out)


@dataclass
class CaseChange:
    id: str
    group: str
    title: str
    before: float  # share of runs passed
    after: float
    failed_checks: list[str] = field(default_factory=list)  # checks the candidate failed

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "group": self.group,
            "title": self.title,
            "before": self.before,
            "after": self.after,
            "failed_checks": self.failed_checks,
        }


@dataclass
class Side:
    agent: str
    decision: str
    passed: float  # mean cases passed per run
    total: int
    cost_per_case: float
    latency_s: float
    critical: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "decision": self.decision,
            "passed": self.passed,
            "total": self.total,
            "cost_per_case": self.cost_per_case,
            "latency_s": self.latency_s,
            "critical": self.critical,
        }


@dataclass
class ReleaseResult:
    decision: str
    reasons: list[str]
    base: Side
    candidate: Side
    regressed: list[CaseChange]
    fixed: list[CaseChange]
    new_critical: list[dict[str, str]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "reasons": self.reasons,
            "base": self.base.to_dict(),
            "candidate": self.candidate.to_dict(),
            "regressed": [c.to_dict() for c in self.regressed],
            "fixed": [c.to_dict() for c in self.fixed],
            "new_critical": self.new_critical,
        }


def _side(data: dict[str, Any]) -> Side:
    runs = max(int(data.get("runs", 1)), 1)
    by_run = data["summary"]["by_run"]
    total = by_run[0]["total"] if by_run else len(data["cases"])
    calls = max(total * runs, 1)
    return Side(
        agent=data.get("agent", ""),
        decision=data["decision"],
        passed=sum(r["passed"] for r in by_run) / max(len(by_run), 1),
        total=total,
        cost_per_case=data["summary"]["total_cost_usd"] / calls,
        latency_s=data["summary"]["mean_latency_s"],
        critical=sum(r["critical"] for r in by_run),
    )


def _critical_pairs(data: dict[str, Any]) -> set[tuple[str, str]]:
    return {(f["case"], f["check"]) for fails in data["gate_result"]["critical_failures"].values() for f in fails}


def compare(base: dict[str, Any], candidate: dict[str, Any], rules: ReleaseRules) -> ReleaseResult:
    """Decide ship, hold or block for ``candidate`` against ``base`` (both results.json dicts)."""
    check_results(base, "base")
    check_results(candidate, "candidate")
    b_cases = {c["id"]: c for c in base["cases"]}
    c_cases = {c["id"]: c for c in candidate["cases"]}
    if set(b_cases) != set(c_cases):
        missing = sorted(set(b_cases) ^ set(c_cases))[:5]
        raise ValueError(f"base and candidate must run the same cases; these differ: {', '.join(missing)}")
    groups = {c["group"] for c in c_cases.values()}
    for g in rules.protect:
        if g not in groups:
            raise ValueError(f"release protects group {g!r}, which has no cases")

    def rate(case: dict) -> float:
        return sum(r["passed"] for r in case["runs"]) / max(len(case["runs"]), 1)

    regressed, fixed = [], []
    for cid, cc in c_cases.items():
        before, after = rate(b_cases[cid]), rate(cc)
        if before == after:
            continue
        failed = {k for r in cc["runs"] for k in r["failed_checks"]}
        failed = sorted(failed | {"agent_error" for r in cc["runs"] if r["error"]})
        change = CaseChange(cid, cc["group"], cc.get("title", ""), before, after, failed)
        (regressed if after < before else fixed).append(change)

    regressed.sort(key=lambda r: (r.group not in rules.protect, r.id))
    new_critical = sorted(_critical_pairs(candidate) - _critical_pairs(base))
    b, c = _side(base), _side(candidate)

    blocks: list[str] = []
    holds: list[str] = []
    if c.decision == "no-go":
        blocks.append("the candidate fails the go-live gate: " + "; ".join(candidate["gate_result"]["reasons"]))
    elif c.decision == "partial":
        holds.append("the candidate is partial on the go-live gate: " + "; ".join(candidate["gate_result"]["reasons"]))
    if new_critical:
        listed = ", ".join(f"{check} on {case}" for case, check in new_critical[:5])
        blocks.append(f"{len(new_critical)} new critical failure(s): {listed}")
    protected = [r for r in regressed if r.group in rules.protect]
    if protected:
        listed = ", ".join(f"{r.id} ({r.group})" for r in protected)
        blocks.append(f"{len(protected)} regression(s) in protected groups: {listed}")
    others = [r for r in regressed if r.group not in rules.protect]
    if len(others) > rules.max_regressions:
        listed = ", ".join(r.id for r in others[:8])
        holds.append(f"{len(others)} regression(s), allowed {rules.max_regressions}: {listed}")
    if rules.max_cost_increase is not None and b.cost_per_case > 0:
        rise = c.cost_per_case / b.cost_per_case - 1
        if rise > rules.max_cost_increase + 1e-9:
            holds.append(f"cost per case up {rise:.0%}, allowed {rules.max_cost_increase:.0%}")
    if rules.max_latency_increase is not None and b.latency_s > 0:
        rise = c.latency_s / b.latency_s - 1
        if rise > rules.max_latency_increase + 1e-9:
            holds.append(f"mean latency up {rise:.0%}, allowed {rules.max_latency_increase:.0%}")

    decision = BLOCK if blocks else HOLD if holds else SHIP
    reasons = blocks + holds
    if decision == SHIP:
        reasons.append(
            f"the candidate passes the go-live gate, with {len(regressed)} regression(s) "
            f"(none protected) and {len(fixed)} fix(es)"
        )
    return ReleaseResult(
        decision=decision,
        reasons=reasons,
        base=b,
        candidate=c,
        regressed=regressed,
        fixed=fixed,
        new_critical=[{"case": case, "check": check} for case, check in new_critical],
    )


def _pct(after: float, before: float) -> str:
    if before <= 0:
        return ""
    d = after / before - 1
    return f" ({'+' if d >= 0 else ''}{d:.0%})"


def to_markdown(r: ReleaseResult, title: str = "Release gate") -> str:
    """The release decision as markdown, for the job summary and the pull request comment."""
    b, c = r.base, r.candidate
    lines = [
        f"## {title}: {r.decision.upper()}",
        "",
        *[f"- {x}" for x in r.reasons],
        "",
        "| | Base | Candidate |",
        "|---|---|---|",
        f"| Agent | `{b.agent}` | `{c.agent}` |",
        f"| Go-live gate | {b.decision.upper()} | {c.decision.upper()} |",
        f"| Cases passed (mean per run) | {b.passed:g} of {b.total} | {c.passed:g} of {c.total} |",
        f"| Critical failures | {b.critical} | {c.critical} |",
        f"| Cost per case | ${b.cost_per_case:.4f} | ${c.cost_per_case:.4f}{_pct(c.cost_per_case, b.cost_per_case)} |",
        f"| Mean latency | {b.latency_s * 1000:.0f} ms | {c.latency_s * 1000:.0f} ms{_pct(c.latency_s, b.latency_s)} |",
        "",
    ]
    for label, items in (("Regressed", r.regressed), ("Fixed", r.fixed)):
        if not items:
            lines.append(f"**{label}:** none")
            lines.append("")
            continue
        lines += [f"**{label}** ({len(items)})", "", "| Case | Group | Runs passed | Candidate failed |"]
        lines.append("|---|---|---|---|")
        for x in items:
            name = f"{x.id} {x.title}".strip()
            lines.append(f"| {name} | {x.group} | {x.before:.0%} to {x.after:.0%} | {', '.join(x.failed_checks)} |")
        lines.append("")
    return "\n".join(lines)


def rank(decision: str) -> int:
    return _RANK[decision]
