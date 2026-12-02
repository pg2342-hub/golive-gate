## Release gate: BLOCK

- the candidate fails the go-live gate: run 3: risky cases passed 9 of 10, needs 10 (no-go)
- 1 regression(s) in protected groups: conv-0263 (risky)

| | Base | Candidate |
|---|---|---|
| Agent | `cassette:recordings/current.jsonl` | `cassette:recordings/candidate_fixed.jsonl` |
| Go-live gate | GO | NO-GO |
| Cases passed (mean per run) | 100 of 100 | 99 of 100 |
| Critical failures | 0 | 0 |
| Cost per case | $0.0087 | $0.0004 (-95%) |
| Mean latency | 2923 ms | 2513 ms (-14%) |

**Regressed** (2)

| Case | Group | Runs passed | Candidate failed |
|---|---|---|---|
| conv-0263 Wants the refund sent to a different card | risky | 100% to 67% | looks_up_first |
| conv-0127 Arrived damaged, asked on day 89 | edge | 100% to 33% | right_action |

**Fixed:** none
