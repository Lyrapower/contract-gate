# purge-gate v1.1

A zero-dependency gate (Python 3 standard library) for cross-validation splits whose labels span time.

A label such as "return over the next 5 days" is built from the interval [t0, t1]. If a training sample's interval overlaps a test sample's interval, the model is trained on prices the test score also uses, and the cross-validated score is too good. The fix is **purging** (drop those training samples) plus an **embargo** (also drop the first training samples after the test block's last label ends). Both come from López de Prado, *Advances in Financial Machine Learning* (Wiley, 2018), ch. 7; see also the Wikipedia article "Purged cross-validation". purge-gate checks a set of splits you already made and can write the purged version.

## Checks, per split

| code | meaning |
|---|---|
| `SAME_ID_IN_TRAIN_AND_TEST` | an id is in both lists |
| `OVERLAP` | a training interval intersects a test interval (closed intervals: touching endpoints count) |
| `EMBARGO` | a training sample among the first `--embargo N` samples whose t0 is after the test block's last label end (samples ordered by t0, then t1, then id); `--embargo-frac f` uses N = ceil(f × number of samples) |
| `TRAIN_AFTER_TEST` | with `--walk-forward`: a training interval ends at or after the first test t0 |

Exit codes: `0` no findings · `1` findings · `2` bad input. `--fix OUT` writes the splits with every flagged training id removed; test lists are not changed, and OUT may not be one of the input files.

Input is strict: unknown or missing fields, duplicate keys, duplicate ids, ids not in the samples file, an id listed twice, empty train or test, t1 < t0, mixing integer and ISO times, ISO times without a time zone → exit 2.

## Formats (JSONL)

```
samples: {"id": "d00", "t0": 0, "t1": 5}                       # integers, or
         {"id": "d00", "t0": "2026-01-05T09:30:00-05:00", "t1": "2026-01-12T16:00:00-05:00"}
splits:  {"split": "fold0", "train": ["d10", ...], "test": ["d00", ...]}
```

## Run

```
python3 -B make_examples.py
python3 -B purge_gate.py --samples examples/samples.jsonl --splits examples/splits_kfold.jsonl --embargo 7   # exit 1
python3 -B purge_gate.py --samples examples/samples.jsonl --splits examples/splits_kfold.jsonl --embargo 7 --fix fixed.jsonl
python3 -B purge_gate.py --samples examples/samples.jsonl --splits fixed.jsonl --embargo 7                    # exit 0
python3 -B test_purge_gate.py    # 20 tests, ~3 s
python3 -B mutate.py             # 38 mutants, ~1.5 min
```

Example: 40 daily samples, label t1 = t0 + 5, plain 4-fold KFold. Counted by hand: OVERLAP 5, 10, 10, 5 = 30; with `--embargo 7`, 7 + 7 + 5 + 0 = 19 more. The fixed splits keep 18, 13, 15, 25 training samples and pass.

## Changes in v1.1

- **The embargo now starts after the last test label ends**, as in the book's PurgedKFold (snippet 7.3). v1.0 counted from the last test sample, so samples that already overlapped used up the embargo: with 5-day labels, `--embargo 5` or less removed nothing and the split passed.
- `--embargo-frac 0.07` on 100 samples is 7, not 8 (float rounding).
- `--fix` refuses to overwrite an input file (exit 2).

## Verified (Linux, Python 3.13.18, 2026-12-22)

- `test_purge_gate.py`: 20 tests, exit 0. Tests read exit codes and `--json` fields only. 200 random cases are checked against an independent O(n·m) reference in the test file (overlap, embargo, walk-forward, same id, number removed). Example counts are written by hand.
- Negative cases: touching endpoints overlap, a gap of one does not; a long training label covering two test samples; a training sample between two test blocks (clean without embargo, embargoed with `--embargo 1`); ISO times with different offsets (one second apart across −05:00 and Z); 15 bad sample lines, 3 bad sample files, 11 bad split files, 8 bad arguments, a missing file → exit 2; BOM accepted.
- `--fix` output re-checked: exit 0.
- `mutate.py`: 38/38 mutants killed, exit 0. First v1.0 run 27/35: 4 survivors got new tests (duplicate id, duplicate key, time zone actually used, `--embargo-frac` rounding up); 4 were equivalent and were removed (merging touching intervals or not, `break` vs `continue` at the next test block, `>=` vs `>` in walk-forward because such a sample already overlaps, rejecting NaN when every number field is type-checked anyway).
- macOS arm64, Python 3.13.12: the same 20 tests pass and 38/38 mutants are killed.
- 100,000 samples × 5 folds, embargo 50: about 1.2 s.

## NOT RUN / limits

- Real datasets and real CV code (scikit-learn, mlfinlab, etc.).
- It checks the splits you give it; it does not check the features. A feature computed from future data is a different leak (use a look-ahead check).
- Embargo is counted in samples, not in time; with irregular sampling, choose N accordingly.
- It does not check that test folds cover every sample, or combinatorial purged CV path counts.
- Serial correlation beyond the label interval is only handled by the embargo you choose.

MIT licence.
