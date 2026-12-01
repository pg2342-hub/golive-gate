"""Command line.

    golive run [golive.yml]          run every case, grade it, apply the gate
    golive ablate [golive.yml]       which checks the gate actually depends on
    golive diff BEFORE AFTER         compare two results.json files
    golive release [golive.yml]      run base and candidate on the same cases: ship, hold or block
    golive import LOGS --out FILE    logged conversations to scrubbed, sampled cases

Exit codes for run: 0 go, 1 no-go, 2 partial when --strict is set (partial exits 0
otherwise), 3 config error. With --baseline, a regression against the baseline also
exits 1. diff exits 1 when anything regressed. release exits 0 ship, 1 block, 2 hold
when --strict is set (hold exits 0 otherwise), 3 config error.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__, html, report
from .agents import Cassette
from .analysis import ablate, ablation_markdown, check_results, diff, diff_markdown
from .config import load_project
from .gates import NO_GO, PARTIAL, evaluate
from .importer import import_logs, read_logs, write_cases
from .release import BLOCK, HOLD, compare
from .release import to_markdown as release_markdown
from .runner import run_eval

CONFIG_ERRORS = (ValueError, TypeError, ImportError, AttributeError, FileNotFoundError, KeyError)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="golive", description="Run agent evals against a go-live gate.")
    parser.add_argument("--version", action="version", version=f"golive-gate {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run every case, grade it, and apply the gate")
    _project_args(run)
    run.add_argument("--out", default=None, help="folder for report.md and results.json")
    run.add_argument("--strict", action="store_true", help="exit 2 on a partial result")
    run.add_argument("--baseline", help="an earlier results.json to diff against; a regression exits 1")
    run.add_argument("--record", help="append every agent output to this cassette (.jsonl) for replay later")

    abl = sub.add_parser("ablate", help="switch off each check in turn and show what the gate would say")
    _project_args(abl)
    abl.add_argument("--out", default=None, help="folder for ablation.md")

    dif = sub.add_parser("diff", help="compare two results.json files")
    dif.add_argument("before")
    dif.add_argument("after")

    rel = sub.add_parser("release", help="run base and candidate on the same cases: ship, hold or block")
    rel.add_argument("config", nargs="?", default="golive.yml", help="path to golive.yml")
    rel.add_argument("--base", help="the agent in production (default: release.base in golive.yml)")
    rel.add_argument("--candidate", help="the agent to ship (default: release.candidate in golive.yml)")
    rel.add_argument("--base-results", help="a stored results.json for the base, instead of running it")
    rel.add_argument("--runs", type=int, help="override the number of runs")
    rel.add_argument("--out", default=None, help="folder for the release report (default reports/release)")
    rel.add_argument("--title", default="Release gate", help="heading for the report")
    rel.add_argument("--strict", action="store_true", help="exit 2 on hold")

    imp = sub.add_parser("import", help="turn logged conversations (JSONL) into scrubbed, sampled cases")
    imp.add_argument("logs", help="JSONL, one conversation per line")
    imp.add_argument("--out", required=True, help="cases file to write (.jsonl or .json)")
    imp.add_argument("--sample", type=int, help="keep this many, in proportion per group")
    imp.add_argument("--seed", type=int, default=0, help="seed for the sample")
    imp.add_argument("--no-scrub", action="store_true", help="keep emails, phones, cards and SSNs as logged")

    args = parser.parse_args(argv)
    if args.command == "diff":
        return _diff(args)
    if args.command == "import":
        return _import(args)
    if args.command == "release":
        return _release(args)

    try:
        project = load_project(args.config, agent=args.agent, runs=args.runs)
        baseline = json.loads(Path(args.baseline).read_text()) if getattr(args, "baseline", None) else None
        if baseline is not None:
            check_results(baseline, f"baseline {args.baseline}")
    except CONFIG_ERRORS as exc:
        print(f"golive: config error: {exc}", file=sys.stderr)
        return 3

    agent_fn = project.agent
    if getattr(args, "record", None):
        agent_fn = Cassette(args.record).recorder(agent_fn)
    result = run_eval(agent_fn, project.cases, project.checks, runs=project.runs)
    out_dir = Path(args.out) if args.out else project.root / "reports"

    if args.command == "ablate":
        decision, rows = ablate(project.gate, result)
        text = ablation_markdown(decision, rows)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "ablation.md").write_text(text, encoding="utf-8")
        print(text, end="")
        return 0

    outcome = evaluate(project.gate, result)
    paths = report.write(out_dir, result, project.gate, outcome, agent=project.agent_ref)
    print(f"{project.gate.name}: {outcome.decision.upper()}")
    for r in outcome.reasons:
        print(f"  {r}")
    print(f"report: {paths['markdown']}")

    regressed = False
    if baseline is not None:
        d = diff(baseline, report.to_dict(result, project.gate, outcome, agent=project.agent_ref))
        print(diff_markdown(d), end="")
        regressed = d.has_regressions

    if outcome.decision == NO_GO or regressed:
        return 1
    if outcome.decision == PARTIAL and args.strict:
        return 2
    return 0


def _project_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("config", nargs="?", default="golive.yml", help="path to golive.yml")
    p.add_argument("--agent", help="override the agent: module:attribute or an http(s) URL")
    p.add_argument("--runs", type=int, help="override the number of runs")


def _import(args: argparse.Namespace) -> int:
    try:
        cases, scrubber = import_logs(read_logs(args.logs), n=args.sample, seed=args.seed, scrub=not args.no_scrub)
        write_cases(cases, args.out)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"golive: cannot import: {exc}", file=sys.stderr)
        return 3
    groups: dict[str, int] = {}
    for c in cases:
        groups[c["group"]] = groups.get(c["group"], 0) + 1
    print(f"wrote {len(cases)} cases to {args.out}: " + ", ".join(f"{g} {n}" for g, n in sorted(groups.items())))
    if not args.no_scrub:
        found = ", ".join(f"{k} {n}" for k, n in sorted(scrubber.counts.items())) or "nothing"
        print(f"scrubbed: {found}")
    return 0


def _release(args: argparse.Namespace) -> int:
    try:
        # The project's own agent is not used here, so do not load it when either side is given.
        project = load_project(args.config, agent=args.candidate or args.base, runs=args.runs)
        base_ref = args.base or project.release.get("base")
        cand_ref = args.candidate or project.release.get("candidate")
        if not cand_ref:
            raise ValueError("no candidate: pass --candidate or set release.candidate in golive.yml")
        if not base_ref and not args.base_results:
            raise ValueError("no base: pass --base, --base-results, or set release.base in golive.yml")
        candidate = project.agent_for(cand_ref)
        base = None if args.base_results else project.agent_for(base_ref)
        stored = json.loads(Path(args.base_results).read_text()) if args.base_results else None
        if stored is not None:
            check_results(stored, f"base results {args.base_results}")
    except CONFIG_ERRORS as exc:
        print(f"golive: config error: {exc}", file=sys.stderr)
        return 3

    out_dir = Path(args.out) if args.out else project.root / "reports" / "release"
    sides = {}
    for name, ref, fn in (("base", base_ref, base), ("candidate", cand_ref, candidate)):
        if fn is None:
            sides[name] = stored
            continue
        result = run_eval(fn, project.cases, project.checks, runs=project.runs)
        outcome = evaluate(project.gate, result)
        report.write(out_dir / name, result, project.gate, outcome, agent=ref)
        sides[name] = report.to_dict(result, project.gate, outcome, agent=ref)
    try:
        outcome = compare(sides["base"], sides["candidate"], project.release_rules)
    except ValueError as exc:
        print(f"golive: config error: {exc}", file=sys.stderr)
        return 3

    data = outcome.to_dict()
    text = release_markdown(outcome, args.title)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "release.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (out_dir / "release.md").write_text(text, encoding="utf-8")
    (out_dir / "index.html").write_text(html.render_release(data, args.title), encoding="utf-8")
    print(f"{args.title}: {outcome.decision.upper()}")
    for r in outcome.reasons:
        print(f"  {r}")
    print(f"report: {out_dir / 'release.md'}")
    if outcome.decision == BLOCK:
        return 1
    if outcome.decision == HOLD and args.strict:
        return 2
    return 0


def _diff(args: argparse.Namespace) -> int:
    try:
        before = json.loads(Path(args.before).read_text())
        after = json.loads(Path(args.after).read_text())
        d = diff(before, after)
    except (OSError, ValueError, KeyError) as exc:
        print(f"golive: cannot diff: {exc}", file=sys.stderr)
        return 3
    print(diff_markdown(d), end="")
    return 1 if d.has_regressions else 0


if __name__ == "__main__":
    raise SystemExit(main())
