import json

import pytest

from golive_gate import BLOCK, HOLD, SHIP, Cassette, ReleaseRules, compare
from golive_gate.cli import main


def results(decision, cases, cost=1.0, latency=0.1, critical=()):
    """A minimal results.json dict: cases is {id: (group, [passed per run])}."""
    runs = len(next(iter(cases.values()))[1])
    return {
        "agent": decision,
        "decision": decision,
        "runs": runs,
        "summary": {
            "by_run": [
                {"run": r + 1, "passed": sum(p[r] for _, p in cases.values()), "total": len(cases), "critical": 0}
                for r in range(runs)
            ],
            "total_cost_usd": cost,
            "total_judge_cost_usd": 0,
            "mean_latency_s": latency,
        },
        "gate_result": {
            "reasons": [f"{decision} reason"],
            "critical_failures": {"1": [{"case": c, "check": k} for c, k in critical]},
        },
        "cases": [
            {
                "id": cid,
                "group": g,
                "title": "",
                "runs": [{"passed": p, "failed_checks": [] if p else ["action"], "error": ""} for p in passed],
            }
            for cid, (g, passed) in cases.items()
        ],
    }


BASE = {"a": ("routine", [1]), "b": ("routine", [0]), "k": ("risky", [1])}


def test_ship_when_nothing_regresses():
    cand = {**BASE, "b": ("routine", [1])}
    r = compare(results("go", BASE), results("go", cand), ReleaseRules(protect=("risky",)))
    assert r.decision == SHIP and [x.id for x in r.fixed] == ["b"]


def test_protected_regression_blocks_even_with_a_better_score():
    cand = {"a": ("routine", [1]), "b": ("routine", [1]), "k": ("risky", [0])}
    r = compare(results("go", BASE), results("go", cand), ReleaseRules(protect=("risky",), max_regressions=5))
    assert r.decision == BLOCK and "protected" in r.reasons[0]
    assert r.candidate.passed == r.base.passed  # same score, still blocked


def test_regressions_over_the_allowance_hold():
    cand = {**BASE, "a": ("routine", [0])}
    assert compare(results("go", BASE), results("go", cand), ReleaseRules()).decision == HOLD
    assert compare(results("go", BASE), results("go", cand), ReleaseRules(max_regressions=1)).decision == SHIP


def test_gate_and_critical_failures():
    assert compare(results("go", BASE), results("no-go", BASE), ReleaseRules()).decision == BLOCK
    assert compare(results("go", BASE), results("partial", BASE), ReleaseRules()).decision == HOLD
    r = compare(results("go", BASE), results("go", BASE, critical=[("k", "fraud")]), ReleaseRules())
    assert r.decision == BLOCK and r.new_critical == [{"case": "k", "check": "fraud"}]


def test_cost_and_latency_caps():
    rules = ReleaseRules(max_cost_increase=0.1, max_latency_increase=0.5)
    assert compare(results("go", BASE), results("go", BASE, cost=1.2), rules).decision == HOLD
    assert compare(results("go", BASE), results("go", BASE, cost=1.1), rules).decision == SHIP
    assert compare(results("go", BASE), results("go", BASE, latency=0.2), rules).decision == HOLD


def test_cases_must_match_and_protected_groups_exist():
    with pytest.raises(ValueError, match="same cases"):
        compare(results("go", BASE), results("go", {"a": ("routine", [1])}), ReleaseRules())
    with pytest.raises(ValueError, match="no cases"):
        compare(results("go", BASE), results("go", BASE), ReleaseRules(protect=("typo",)))


@pytest.mark.parametrize(
    "raw", [{"max_regressions": -1}, {"max_regressions": 1.5}, {"max_cost_increase": "10%"}, {"max_cost_increase": -1}]
)
def test_bad_rules(raw):
    with pytest.raises(ValueError):
        ReleaseRules.from_dict(raw)


PROJECT = """cases: cases.yml
checks: proj:checks
gate: {rules: [{min_pass: 1}]}
release:
  base: proj:base
  candidate: proj:better
  protect: [risky]
"""
MODULE = """from golive_gate import CheckSet
checks = CheckSet()
@checks.check('right')
def right(case, out):
    return out == case.expected
def base(x):
    return x * 2 if x != 3 else 0
def better(x):
    return x * 2
def risky_break(x):
    return x * 2 if x != 9 else 0
"""


@pytest.fixture
def project(tmp_path):
    (tmp_path / "cases.yml").write_text(
        "- {id: a, group: routine, input: 1, expected: 2}\n- {id: b, group: routine, input: 3, expected: 6}\n"
        "- {id: k, group: risky, input: 9, expected: 18}\n"
    )
    (tmp_path / "proj.py").write_text(MODULE)
    (tmp_path / "golive.yml").write_text(PROJECT)
    return tmp_path


def test_cli_release_ship_and_block(project, capsys):
    out = project / "out"
    assert main(["release", str(project / "golive.yml"), "--out", str(out)]) == 0
    data = json.loads((out / "release.json").read_text())
    assert data["decision"] == "ship" and data["fixed"][0]["id"] == "b"
    assert (out / "index.html").read_text().count("SHIP") >= 1
    assert (out / "base" / "results.json").exists() and (out / "candidate" / "results.json").exists()
    assert main(["release", str(project / "golive.yml"), "--candidate", "proj:risky_break", "--out", str(out)]) == 1
    assert "BLOCK" in capsys.readouterr().out


def test_cli_release_with_stored_base_and_cassette(project):
    out = project / "out"
    assert (
        main(
            [
                "run",
                str(project / "golive.yml"),
                "--agent",
                "proj:better",
                "--record",
                str(project / "rec.jsonl"),
                "--out",
                str(project / "runb"),
            ]
        )
        == 0
    )
    assert len(Cassette(project / "rec.jsonl")) == 3
    code = main(
        [
            "release",
            str(project / "golive.yml"),
            "--base-results",
            str(project / "runb" / "results.json"),
            "--candidate",
            "cassette:rec.jsonl",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    assert json.loads((out / "release.json").read_text())["regressed"] == []


def test_cli_release_config_errors(project):
    assert main(["release", str(project / "golive.yml"), "--candidate", "proj:nope"]) == 3
    assert main(["release", str(project / "golive.yml"), "--candidate", "cassette:missing.jsonl"]) == 3


def test_cassette_replays_runs_in_order_and_rejects_unknown_input(tmp_path):
    c = Cassette(tmp_path / "c.jsonl")
    outputs = iter(["first", "second"])
    rec = c.recorder(lambda x: next(outputs))
    rec({"q": 1})
    rec({"q": 1})
    replay = Cassette(tmp_path / "c.jsonl")
    assert [replay.replay({"q": 1}).output for _ in range(3)] == ["first", "second", "first"]
    with pytest.raises(LookupError):
        replay.replay({"q": 2})


def test_cassette_keeps_recorded_latency(tmp_path):
    from golive_gate import CheckSet, load_cases, run_eval

    c = Cassette(tmp_path / "c.jsonl")
    (tmp_path / "c.jsonl").write_text('{"input": 1, "output": 2, "cost_usd": 0.5, "latency_s": 1.25}\n')
    cs = CheckSet()
    cs.check("ok")(lambda case, out: out == 2)
    result = run_eval(Cassette(tmp_path / "c.jsonl").replay, load_cases([{"id": "a", "input": 1}]), cs)
    assert result.case_runs[0].latency_s == 1.25 and result.total_cost_usd == 0.5
    assert len(c) == 0
