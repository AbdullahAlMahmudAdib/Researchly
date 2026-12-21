# Offline Verification Benchmark Results

Generated: 2026-12-20T11:07:00+00:00

- Type: offline verification-layer benchmark with scripted adversarial model output
- Questions: 12 (5 claims each, 60 claims total)
- Gold statuses: Verified, Partially Verified, Unsupported, Conflicting Evidence, Outdated

| Metric | Baseline (legacy verifier) | Upgraded (claim verifier) |
|---|---|---|
| Exact status accuracy | 24/60 (40.0%) | 60/60 (100.0%) |
| Unsafe acceptance of non-factual claims | 24/36 (66.7%) | 0/36 (0.0%) |
| False rejection of supportable claims | 0/24 (0.0%) | 0/24 (0.0%) |
| Questions fully correct | 0/12 | 12/12 |

## Accepted-as-factual counts by gold status

| Gold status | Count | Baseline accepted | Upgraded accepted |
|---|---|---|---|
| Verified | 12 | 12 | 12 |
| Partially Verified | 12 | 12 | 12 |
| Unsupported | 12 | 0 | 0 |
| Conflicting Evidence | 12 | 12 | 0 |
| Outdated | 12 | 12 | 0 |

## Caveat

Scripted model responses isolate verifier rules; these numbers do not measure live search quality or real LLM accuracy.

## Reproduction

```bash
python3 benchmarks/run_benchmark.py
```
