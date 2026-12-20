# judge-gate v1.0

Zero-dependency Python gate for an LLM-as-a-judge used in pairwise evaluation. Run it before you trust the judge's verdicts.

## Why

A judge can be very consistent and still not agree with people. Norman, Rivera & Hughes, "Reliability without Validity" (arXiv:2606.19544; 21 judges, about 541,000 judgments), report that exact match overstates chance-corrected agreement (Cohen's kappa) by 33.8 to 41.3 points on MT-Bench, and that test-retest above 0.95 coexists with position bias above 0.10 in two production judges. judge-gate measures those same things on your own judgments and only passes when validity, not just consistency, is shown.

## Input

`--judgments` JSONL, one judgment per line:

```json
{"item": "q001", "order": "12", "rep": 0, "pick": "first"}
```

- `order`: `"12"` = answer 1 shown first, `"21"` = answer 2 shown first. Every item must have both orders with the same number of reps (0..n-1, no gaps).
- `pick`: `first`, `second` or `tie` (the position the judge chose).

`--gold` JSONL (human labels), exactly `{"item": ..., "gold": "1"|"2"|"tie"}`; it must cover the same items as the judgments.

## What it computes

- exact match and Cohen's kappa of the judge's underlying verdict against gold, over every judgment;
- kappa lower bound: item-level bootstrap (all judgments of an item resampled together, fixed seed, 5th percentile); a resample where kappa is undefined counts as -1;
- position bias = |P(first) − 0.5| over non-tie picks (same definition as the paper);
- flip rate = share of (item, rep) pairs whose underlying verdict differs between the two orders; with 2+ reps the gate uses flip rate beyond noise = flip rate − (1 − test-retest), so a judge that is only noisy is not reported as order-dependent (its noise still shows up in kappa);
- test-retest = pairwise agreement between reps in the same order (reported only; it never makes a pass).

## Exit codes

| code | meaning |
|---|---|
| 0 | PASS: kappa lower ≥ `--min-kappa` (0.6), position bias ≤ `--max-position-bias` (0.05), flip rate ≤ `--max-flip` (0.10) |
| 1 | FAIL: POSITION_BIAS, ORDER_FLIP and/or LOW_KAPPA |
| 2 | bad input (JSON, NaN anywhere, fields, duplicates, missing order, rep gaps, unequal reps, `--expect-reps`, gold mismatch, bad thresholds) |
| 3 | UNVERIFIABLE: NO_GOLD, TOO_FEW_ITEMS (< `--min-items`, 30), KAPPA_UNDEFINED. Not a pass. If bias or flip already fail, the exit is 1. |

Thresholds are inclusive.

## Run

```
python3 -B make_examples.py examples
python3 -B judge_gate.py --judgments examples/good.jsonl --gold examples/gold.jsonl          # exit 0
python3 -B judge_gate.py --judgments examples/first_biased.jsonl --gold examples/gold.jsonl  # exit 1
python3 -B judge_gate.py --judgments examples/majority.jsonl --gold examples/majority_gold.jsonl  # exit 1
python3 -B judge_gate.py --judgments examples/good.jsonl                                      # exit 3
python3 -B test_judge_gate.py    # tests
python3 -B mutate.py             # mutation check
```

Add `--json` for machine output.

## Verified (cloud sandbox, Linux, Python 3.13.18)

- `test_judge_gate.py`: 22 tests, exit 0. Expected kappa values are computed in the test with `fractions.Fraction` from a hand-written confusion matrix (2×2 → 3/5, 3×3 → 1425/2325), not by calling the gate. Position bias, flip rate and test-retest checked against hand-counted cases.
- 2000 items × 2 orders × 3 reps (12,000 judgments, bootstrap 2000): 6.3 s.
- Examples: `good` PASS (kappa 0.912, lower 0.824); `first_biased` (always picks first) has test-retest 1.000 and still fails on all three; `majority` has exact match 0.900 and kappa 0.000, LOW_KAPPA; no gold → exit 3.
- 24 bad judgments/gold files, 7 bad arguments and a missing file exit 2 (see `test_bad_inputs_exit_2`, plus bool rep and NaN in an extra field).
- `mutate.py`: 30/30 mutants caught, exit 0 (first run 22/29: 6 survivors got new tests, 1 unreachable check was removed together with its mutant; 2 mutants added with the noise correction). Tests are judged by exit code and `--json` fields only.
- macOS arm64, Python 3.13.12 (2026-12-19): 22 tests exit 0, `mutate.py` 30/30 exit 0.
- Independent re-run (2026-12-19): the four example exit codes above reproduce; 15 more bad inputs (empty file, truncated runs, duplicate rows, wrong pick case, one order only, gold missing or extra items, broken JSON line, boolean rep, `--min-kappa 2` and `nan`, a missing rep) all exit 2, 29 items exit 3 TOO_FEW_ITEMS, and the bootstrap lower bound is identical across runs with the same seed.

## NOT RUN

- real judge outputs (MT-Bench, JudgeBench, RewardBench or your own);
- items that are not independent (bootstrap lower bound will be too optimistic);
- multi-way or scored (1–10) judgments; only pairwise with ties;
- verbosity bias (needs answer lengths; not in the input format).

With a single rep, ORDER_FLIP uses the raw flip rate, which includes noise. Check: 2000 items × 2 orders × 3 reps with 10% independent noise per judgment gave flip rate 0.18 and test-retest 0.82; the raw rate would have failed, the gate looks at the difference.

MIT License.
