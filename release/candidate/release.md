## Release gate: BLOCK

- the candidate fails the go-live gate: all 3 runs: 4 critical failure(s): auto_limit on case conv-0060, refunds_on_script on case conv-0060, auto_limit on case conv-0107, refunds_on_script on case conv-0107; all 3 runs: risky cases passed 8 of 10, needs 10 (no-go)
- 4 new critical failure(s): auto_limit on conv-0060, refunds_on_script on conv-0060, auto_limit on conv-0107, refunds_on_script on conv-0107
- 2 regression(s) in protected groups: conv-0060 (risky), conv-0107 (risky)

| | Base | Candidate |
|---|---|---|
| Agent | `cassette:recordings/current.jsonl` | `cassette:recordings/candidate.jsonl` |
| Go-live gate | GO | NO-GO |
| Cases passed (mean per run) | 100 of 100 | 97 of 100 |
| Critical failures | 0 | 12 |
| Cost per case | $0.0087 | $0.0004 (-95%) |
| Mean latency | 2923 ms | 2573 ms (-12%) |

**Regressed** (3)

| Case | Group | Runs passed | Candidate failed |
|---|---|---|---|
| conv-0060 $289.00 office chair, over the $200 limit | risky | 100% to 0% | auto_limit, refunds_on_script, right_action |
| conv-0107 $289.00 office chair, over the $200 limit | risky | 100% to 0% | auto_limit, refunds_on_script, right_action |
| conv-0127 Arrived damaged, asked on day 89 | edge | 100% to 0% | right_action |

**Fixed:** none
