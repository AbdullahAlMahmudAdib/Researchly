# Live Run Evaluation

Generated: 2026-12-20T11:07:00+00:00

- Runs scored: 2
- Mean keyword recall: 1.0
- Mean citation precision: 1.0
- Mean support rate: 0.8125
- Mean coverage rate: 0.5
- Total tokens used (estimated by engine): 33488
- Total traced latency: 210.527 s

| Run ID | Golden | Status | Sources | Claims | Keyword recall | Citation precision | Support rate | Coverage | Contradiction detected | Tokens | Latency (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 20261220T105419Z-e61cfc5b | Q01 | completed | 2 | 8 | 1.0 | 1.0 | 0.75 | 0.6 | False | 19134 | 107.526 |
| 20261220T105740Z-56ca3909 | Q13 | completed | 2 | 8 | 1.0 | 1.0 | 0.875 | 0.4 | False | 14354 | 103.001 |

## Notes

- Metrics are computed only from actual saved runs in the bridge RunStore.
- Keyword recall checks whether golden keywords occur in the report text (lexical check, not semantic grading).
- Citation precision checks that factual verdicts carry an exact supporting quote present in extracted pages and a validated source reference.
- Support rate here is the share of claims accepted as Verified/Partially Verified; unsafe acceptance must be checked with citation precision and validation issues.

## Reproduction

```bash
python3 benchmarks/run_evaluation.py --mode live-runs
```
