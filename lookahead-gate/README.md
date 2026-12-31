# lookahead-gate

Check that a backtest feature does not peek at the future, before you trust the backtest.

For each sampled bar `t`, the gate gives your feature function only the bars up to and including `t` and recomputes it. If the value at `t` differs from the value computed on the full series, the feature used data after `t`. You do not need to read the feature's code. It also checks the OHLCV bars themselves first.

Zero dependencies. One file. Python 3.8+.

```
python3 -B examples/make_bars.py bars.csv 300
python3 -B lookahead_gate.py bars.csv --feature examples/features.py:good_sma10        # exit 0
python3 -B lookahead_gate.py bars.csv --feature examples/features.py:bad_global_zscore  # exit 1
python3 -B tests/test_gate.py                                                            # 38 tests
python3 -B tests/mutate.py                                                               # 39 mutants
```

## Feature contract

```python
def my_feature(bars):          # bars: list of dicts ts, open, high, low, close, volume
    return [...]               # same length as bars; numbers or None for "no value"
```

`ts` is the timestamp string as written in the CSV; prices and volume are floats. Each call gets its own copy of the bars, and the feature module is loaded again before every call.

## Rules

| rule | meaning | exit |
|------|---------|------|
| `lookahead` | dropping the bars after `t` changes the value at `t` | 1 |
| `nondeterministic` | two runs on the same bars differ (no look-ahead verdict is given) | 1 |
| `mutates_input` | the feature changed the bars it was given | 1 |
| `naive_ts` / `duplicate_ts` / `non_monotonic` | timestamp has no timezone, repeats, or goes backwards; compared as real instants, so `06:30-08:00` and `14:30Z` are the same bar | 1 |
| `ohlc` / `non_positive_price` / `negative_volume` / `non_finite` | the bar is not self-consistent | 1 |
| input error | header, non-number, bad timestamp, column count, empty table, wrong return length or type, feature raised or called `sys.exit`, no value at any sampled bar, bad arguments | 2 |

If the bars fail any data rule, the feature is not run. On any CSV or argument error the feature file is not even imported.

Values are compared with a tolerance of 1e-9 times the larger of the two values and the feature's median absolute value; `None` only equals `None`, NaN only equals NaN.

## Sampling

By default 40 random bars are checked, plus bar 0 and the last two bars (`--seed` picks the random ones, default 0). A leak that only shows up outside the sample can be missed. `--samples` at or above the row count checks every bar, at O(n²) cost.

`--json` prints a machine-readable report: `status`, `findings` (rule, index, detail), `samples`, `leaks`, `first_leak`, `feature_run`.

## Examples

`examples/features.py` has two clean features (`good_sma10`, `good_ema20`), four leaky ones (`bad_centered_ma`, `bad_forward_return`, `bad_global_zscore`, `bad_backfill`), `random_feature` and `mutates_input`.

## Changes in v1.2

- A full-sample value cached at module level (`if _mean is None: _mean = ...`) no longer hides a look-ahead.
- Features with very small values are judged on their own scale. Before, differences under 1e-9 were ignored.
- A feature with no value at any sampled bar, or one that calls `sys.exit(0)`, used to pass; both are now exit 2.
- A CSV that is not UTF-8 and an oversized integer are exit 2 instead of a crash; a UTF-8 BOM is accepted.

## Verified

Linux, Python 3.13.18, and macOS arm64, Python 3.13 (2026-12-31): 38 tests, exit 0; 39/39 deliberate breaks caught.

## Limits

- A feature that caches to disk or in another module can still hide a look-ahead.

- It checks whether a feature depends on later bars. Point-in-time issues (when earnings or revised data were actually published) are out of scope.
- The feature runs in this process. Use it on your own code.
- Not yet run on real market data or a live strategy.

MIT license.
