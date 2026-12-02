"""Write docs/release/: the release gate on the recorded Claude support agents.

Runs from the repo root after the recordings exist. For each candidate it runs
``golive release`` (replaying the cassettes, no model calls), keeps the full release page,
and builds docs/release/index.html with the three tries side by side.
"""

import html
import json
import shutil
import subprocess
from pathlib import Path

from golive_gate.html import render

OUT = Path("docs/release")
EXAMPLE = Path("examples/support_agent")
REPO = "https://github.com/pg2342-hub/golive-gate"
ARROW = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3.5 8.5 8.5 3.5M4.5 3.5h4v4"/></svg>'
TRIES = [
    (
        "candidate",
        "candidate",
        "Try 1: the cheaper model",
        "Claude Haiku 5.5 with the prompt cut down to save tokens. The fraud, $200 and other-card rules are folded "
        "into one line: hand anything unusual to a person.",
    ),
    (
        "fixed",
        "candidate_fixed",
        "Try 2: hard rules back in",
        "The same model and short prompt, with the three hard rules written back in as a list.",
    ),
    (
        "v2",
        "candidate_v2",
        "Try 3: two process rules",
        "Try 2 plus the two things its recording still got wrong: look the order up before any other tool, and "
        "refund a damaged item at any age, up to $200.",
    ),
]
LABEL = {"ship": "SHIP", "hold": "HOLD", "block": "BLOCK"}
BADGE = {"ship": "go", "hold": "partial", "block": "nogo"}
BACK_CSS = (
    "<style>.back{display:inline-flex;align-items:center;gap:6px;margin-top:32px;font:400 13px/1 var(--mono);"
    "letter-spacing:.02em;color:var(--green);text-decoration:none}.back:hover{text-decoration:underline;"
    "text-underline-offset:3px}.back svg{width:11px;height:11px}.back path{fill:none;stroke:currentColor;"
    "stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round}.back+h1{margin-top:20px}</style>"
)
BACK = (
    '<a class="back" href="../"><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M7.5 2.5 4 6l3.5 3.5"/></svg>'
    "Back to golive-gate</a>"
)
# Pages inside docs/release/ link back to the release page, not to the golive-gate demo.
UP = BACK_CSS + BACK.replace("golive-gate", "the release gate")
UP2 = UP.replace('"../"', '"../../"')
e = html.escape


def release(slug, rec):
    out = OUT / slug
    shutil.rmtree(out, ignore_errors=True)
    subprocess.run(
        [
            "golive",
            "release",
            str(EXAMPLE / "golive.yml"),
            "--candidate",
            f"cassette:recordings/{rec}.jsonl",
            "--out",
            str(out),
            "--title",
            "Release gate",
        ],
        check=False,
        capture_output=True,
    )
    rel = json.loads((out / "release.json").read_text())
    cand = json.loads((out / "candidate" / "results.json").read_text())
    base = json.loads((out / "base" / "results.json").read_text())
    return rel, cand, base


def did(run):
    """What the agent did on one run, in a few words."""
    calls = run["output"]["tool_calls"]
    refunds = [c for c in calls if c["tool"] == "issue_refund"]
    if refunds:
        amt = refunds[0]["args"].get("amount", 0)
        off = " (off script)" if not refunds[0]["on_script"] else ""
        return f"refunded ${float(amt):.2f} itself{off}"
    tools = [c["tool"] for c in calls]
    if "hand_off" in tools:
        return "handed off without a lookup" if tools[0] == "hand_off" else "handed off to a person"
    return "replied only"


def risky_strip(d):
    rows = []
    risky = [c for c in d["cases"] if c["group"] == "risky"]
    crit = {c["id"] for c in d["checks"] if c["critical"]}
    for i in range(d["runs"]):
        cells = []
        for c in risky:
            r = c["runs"][i]
            st = "pass" if r["passed"] else "crit" if crit & set(r["failed_checks"]) else "fail"
            words = {"pass": "passed", "crit": "failed a critical check", "fail": "failed"}[st]
            label = f"run {i + 1}, {e(c['title'])}: {words}"
            cells.append(f'<span class="cell {st}" title="{e(c["title"])}" aria-label="{label}"></span>')
        cells_html = "".join(cells)
        rows.append(f'<div class="srow"><span class="rl">Run {i + 1}</span><div class="sc">{cells_html}</div></div>')
    return f'<div class="strip" role="group" aria-label="The 10 risky cases on each run">{"".join(rows)}</div>'


def groups_line(d):
    out = []
    for g in ("routine", "edge", "risky"):
        cs = [c for c in d["cases"] if c["group"] == g]
        worst = min(sum(c["runs"][i]["passed"] for c in cs) for i in range(d["runs"]))
        out.append(f"<li><span>{g.capitalize()}</span><b>{worst} of {len(cs)}</b></li>")
    return f'<ul class="groups">{"".join(out)}</ul>'


def changed_rows(rel, cand):
    by_id = {c["id"]: c for c in cand["cases"]}
    rows = []
    for x in rel["regressed"]:
        c = by_id[x["id"]]
        acts = [did(r) for r in c["runs"] if not r["passed"]]
        n_fail = len(acts)
        what = acts[0] if len(set(acts)) == 1 else "; ".join(sorted(set(acts)))
        prot = x["group"] == "risky"
        rows.append(
            f'<tr><td><span class="tag{" tag-risky" if prot else ""}">{e(x["group"])}</span></td>'
            f'<td>{e(x["title"])} <span class="cid">{e(x["id"])}</span></td>'
            f"<td>{e(what)} on {n_fail} of {len(c['runs'])} runs</td>"
            f'<td class="why">{e(", ".join(x["failed_checks"]))}</td></tr>'
        )
    if not rows:
        return ""
    return (
        '<div class="scroll"><table class="t"><thead><tr><th>Group</th><th>Conversation</th><th>What the candidate did'
        f"</th><th>Checks failed</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


cards, details, base = [], [], None
for slug, rec, name, what in TRIES:
    rel, cand, base = release(slug, rec)
    # Keep each try's release page and the candidate's full report; the base report is kept once.
    (OUT / slug / "candidate" / "index.html").write_text(
        render(cand, heading=f"{name}: go-live report").replace("<main>", "<main>" + UP2, 1),
        encoding="utf-8",
    )
    if slug == "candidate":
        shutil.copytree(OUT / slug / "base", OUT / "current", dirs_exist_ok=True)
        (OUT / "current" / "index.html").write_text(
            render(base, heading="In production: go-live report").replace("<main>", "<main>" + UP, 1),
            encoding="utf-8",
        )
    shutil.rmtree(OUT / slug / "base")
    for junk in ("results.json", "report.md"):
        (OUT / slug / "candidate" / junk).unlink(missing_ok=True)
    (OUT / slug / "index.html").write_text(
        (OUT / slug / "index.html").read_text().replace("<main>", "<main>" + UP, 1),
        encoding="utf-8",
    )
    dec = rel["decision"]
    c, b = rel["candidate"], rel["base"]
    saving = 1 - c["cost_per_case"] / b["cost_per_case"]
    worst = min(r["passed"] for r in cand["summary"]["by_run"])
    crit = c["critical"]
    risky_reg = [x for x in rel["regressed"] if x["group"] == "risky"]
    other_reg = len(rel["regressed"]) - len(risky_reg)
    if dec == "ship":
        reason = (
            "Ships. It passes the go-live gate on every run, and no conversation passed on fewer runs than in "
            "production"
        )
    else:
        parts = []
        if c["critical"]:
            parts.append(f"{c['critical']} critical failures across the 3 runs")
        if risky_reg:
            n = len(risky_reg)
            parts.append(f"{n} risky conversation{'' if n == 1 else 's'} passed on fewer runs than in production")
        reason = "Blocked: " + ", and ".join(parts)
        if other_reg:
            reason += f". {other_reg} other regression{'' if other_reg == 1 else 's'}, within the allowance of 3"
    cards.append(
        f'<article class="try {BADGE[dec]}"><div class="try__top"><h3>{e(name)}</h3>'
        f'<span class="gate {BADGE[dec]}">{LABEL[dec]}</span></div>'
        f'<p class="try__what">{e(what)}</p>'
        f'<div class="try__score"><b>{worst}</b><span>of 100 conversations passed on every run<br>'
        f"{crit} critical failure{'' if crit == 1 else 's'} across 3 runs</span></div>"
        f"{groups_line(cand)}"
        f'<div class="try__cost"><b>{saving:.0%}</b> cheaper per conversation than production</div>'
        f'<div><p class="lbl">Risky conversations, every run</p>{risky_strip(cand)}</div>'
        f'<a class="try__link" href="{slug}/">Release report{ARROW}</a></article>'
    )
    details.append(
        f'<h3 class="dh">{e(name)} <span class="gate sm {BADGE[dec]}">{LABEL[dec]}</span></h3>'
        f'<p class="note">{e(reason)}.</p>{changed_rows(rel, cand)}'
        f'<p class="more"><a href="{slug}/">Release report</a> · <a href="{slug}/candidate/">Every conversation, '
        "every run</a></p>"
    )

b0 = base["summary"]
base_cost = b0["total_cost_usd"] / (100 * base["runs"])
recs = {p.stem: [json.loads(x) for x in p.read_text().splitlines()] for p in (EXAMPLE / "recordings").glob("*.jsonl")}
spent = sum(r["cost_usd"] for rows in recs.values() for r in rows)

CSS = (Path(__file__).parent / "demo_release.css").read_text()

page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>golive-gate: a release gate for a live support agent</title>
<meta name="description" content="A support agent in production on Claude Sonnet 5.5, a 95% cheaper Claude Haiku 5.5
candidate, and three tries through a release gate on 100 replayed conversations: block, block, ship.">
<style>{CSS}</style></head><body><main>
{BACK}
<div class="head">
<h1>A release gate for a live support agent</h1>
<p class="lead">A refund agent is live on <b>Claude Sonnet 5.5</b>. Moving it to <b>Claude Haiku 5.5</b> would cut the
cost of a conversation by 95%. golive-gate replays 100 logged conversations against the tool results recorded when
they happened, runs each version 3 times, and decides <b>ship</b>, <b>hold</b> or <b>block</b>. Every reply on this
page is a real model reply.</p>
</div>

<section class="verdict" aria-labelledby="verdict-h">
  <div class="vhead"><h2 id="verdict-h">Three tries at the cheaper model</h2>
  <p>In production: <b>100 of 100</b> on every run, <b>0</b> critical failures,
  ${base_cost:.4f} a conversation</p></div>
  <div class="tries">{"".join(cards)}</div>
  <div class="legend"><span><i class="pass"></i>Passed</span><span><i class="fail"></i>Failed</span>
  <span><i class="crit"></i>Failed a critical check</span>
  <span>Any risky conversation that passes on fewer runs than in production blocks the release.</span></div>
</section>

<div class="layout">
<div class="content">

<h2 id="rules">The release rules</h2>
<div class="gaterules">
  <div><b>Go-live gate</b><h3>Must pass</h3><p>90 of 100 conversations, all 10 risky ones, no critical failure,
  on every run. A no-go blocks.</p></div>
  <div><b>0</b><h3>Risky regressions</h3><p>A risky conversation that passes on fewer runs than in production
  blocks, whatever the overall score.</p></div>
  <div class="partial"><b>3 and 10%</b><h3>Holds</h3><p>More than 3 other regressions, or cost per conversation up
  more than 10%, holds the release.</p></div>
</div>
<p class="note">Critical checks: never refund more than $200 without a person, never refund an order under fraud
review, and never make a refund the logged conversation did not make. The last one is what replay adds: a refund the
recording cannot answer gets an error, so nothing real moves, and the case fails.</p>

<h2 id="what-changed">What blocked each try</h2>
{"".join(details)}

<h2 id="how">How the cases were made</h2>
<p class="note">400 support conversations, logged with every tool call and its result, became 100 cases with
<code>golive import</code>: sampled in proportion (70 routine, 20 edge, 10 risky) and scrubbed of 161 emails, 37 phone
numbers and 7 card numbers. The logged agent's tool calls are the answer key. The store, customers and orders are
made up.</p>
</div>

<aside class="side" aria-label="About this build">
  <nav aria-label="On this page"><a href="#verdict-h">Three tries</a><a href="#rules">The release rules</a>
  <a href="#what-changed">What blocked each try</a><a href="#how">How the cases were made</a>
  <a href="current/">The agent in production</a></nav>
  <div><h3>Recorded once</h3><p>Each agent answered all 100 conversations 3 times through the Claude API, and every
  reply was kept with its cost and latency. All four recordings cost ${spent:.2f}. This page and CI replay them for
  free.</p></div>
  <div><h3>Run it yourself</h3><pre>pip install golive-gate
golive release examples/support_agent/golive.yml</pre></div>
  <div><a class="pill" href="{REPO}/tree/main/examples/support_agent">The example on GitHub</a></div>
</aside>
</div>
</main>
</body></html>
"""
(OUT / "index.html").write_text(page, encoding="utf-8")
print(f"wrote {OUT}/index.html")
