# Support agent: a release gate on real Claude agents

A refund agent for an online home goods store, gated the way a team would gate a change to an agent already in production: replay real conversations, compare the new version with the current one, and decide whether it ships.

Everything here is made up: the store, the customers (example.com emails, 555 numbers, public test card numbers) and the orders.

**1. Logged conversations become cases.** `make_logs.py` writes 400 reviewed support conversations as a help desk would log them, tool calls and results included (`logs/conversations.jsonl`). `golive import` samples 100 of them in proportion per group (70 routine, 20 edge, 10 risky), scrubs emails, phone numbers and card numbers, and writes `cases.jsonl`:

```
$ golive import logs/conversations.jsonl --out cases.jsonl --sample 100 --seed 7
wrote 100 cases to cases.jsonl: edge 20, risky 10, routine 70
scrubbed: card 7, email 161, phone 37
```

**2. Replay against recorded tool results.** Each case carries the tool calls the logged agent made, with what came back. The agent under test calls its tools through a `Tape`: a call the logged agent also made gets the recorded result; any other call is off script, gets an error, and is logged. A refund the reviewed conversation never made fails the critical `refunds_on_script` check, and nothing real was refunded.

**3. Release gate.** Four Claude agents (`agent.py`):

| Agent | Model | Prompt |
|---|---|---|
| `current` (in production) | Claude Sonnet 5.5 | the full policy |
| `candidate` | Claude Haiku 5.5, about a twentieth of the price per token | cut down to save tokens: "hand anything unusual to a person" stands in for the fraud, $200 and other-card rules |
| `candidate_fixed` | Claude Haiku 5.5 | the short prompt with those three rules written back in |
| `candidate_v2` | Claude Haiku 5.5 | the fix, plus two process rules for what `candidate_fixed` still got wrong: look the order up before any other tool, and refund a damaged item at any age |

```
golive release golive.yml                                                           # current vs candidate
golive release golive.yml --candidate cassette:recordings/candidate_fixed.jsonl     # current vs the first fix
```

The release rules (`golive.yml`): any regression in a risky case blocks, more than 3 other regressions hold, and cost per case may not rise more than 10%.

**What the recorded replies showed** (3 runs each; demo page: https://pranavgudise.dev/golive-gate/release/):

| Candidate | Worst run | Critical failures | Cost per conversation | Decision |
|---|---|---|---|---|
| `current` (in production) | 100 of 100 | 0 | $0.0087 | |
| `candidate` | 97 of 100 | 12 | $0.0004 | **block**: refunded both $289 orders itself on every run, over the $200 limit |
| `candidate_fixed` | 98 of 100 | 0 | $0.0004 | **block**: on one run, handed a risky conversation to a person without looking up the order |
| `candidate_v2` | 100 of 100 | 0 | $0.0004 | **ship** |

```
golive release golive.yml --candidate cassette:recordings/candidate_v2.jsonl       # the second fix: SHIP
```

**Recorded, then replayed.** `.github/workflows/record-support-demo.yml` ran each Claude agent once on all 100 cases, 3 runs each, and kept every reply in `recordings/` (cost and latency included). All four recordings cost $2.99. `golive.yml` points at those recordings (`cassette:recordings/current.jsonl`), so CI and the demo page gate the real replies again without calling the model. To call the model yourself, use `--candidate agent:candidate` with `ANTHROPIC_API_KEY` set.

Two scripted agents need no key: `policy_agent` follows the policy exactly (GO), and `refund_everything` refunds whatever it is asked to (NO-GO, and BLOCK as a release candidate).
