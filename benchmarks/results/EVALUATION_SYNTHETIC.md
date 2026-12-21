# Synthetic 18-Question Golden Evaluation

Generated: 2026-12-20T11:07:00+00:00

- Type: synthetic (scripted adversarial model output; offline)
- Golden questions: 18 × 5 claims = 90 claims

| Metric | Baseline (legacy verifier) | Upgraded (claim verifier + local validation) |
|---|---|---|
| Exact status accuracy | 36/90 (40.0%) | 90/90 (100.0%) |
| Support rate on gold-factual claims | 36/36 (100.0%) | 36/36 (100.0%) |
| Unsafe acceptance of non-factual claims | 36/54 (66.7%) | 0/54 (0.0%) |
| Contradiction detection | 0/18 (0.0%) | 18/18 (100.0%) |
| Contradiction false positives | 0 | 0 |
| Citation precision (local quote/source validation) | not measured (legacy does not validate quotes locally) | 100.0% |
| Sub-question coverage | not measured | 94.5% |
| Mean verification latency (offline scripted) | — | 0.496 ms |

## Caveat

Scripted model output isolates verifier rules and local citation validation. It does not measure live web-search quality, real model accuracy, or real token cost. The upgraded citation_precision is the mean per-question local quote/source validation rate; legacy baseline citation precision is not measurable because it does not validate quotes locally.

## Reproduction

```bash
python3 benchmarks/run_evaluation.py --mode synthetic
```
