# Standalone fill-gate repair

The cumulative branch adds [fill-gate/](fill-gate/) to the previously published
trusted-evidence implementation. All 322 files inherited from commit
`2c19e92cd34e02bd1146503d7860e97503c2b6fe` remain byte-identical. The original
`RELEASE_MANIFEST.json` describes the earlier trusted-evidence release;
`FILL_GATE_RELEASE_MANIFEST.json` describes this cumulative delivery.

The new, zero-dependency `fill-gate-standalone-1` protocol checks supplied fill
prices against a declared no-price-improvement model. It uses exact decimal
arithmetic, explicit float-tail classification, leading-BOM-aware CSV, and
JSONL that rejects duplicate decoded fields at every object depth.

Read [fill-gate/README.md](fill-gate/README.md) for CLI/API, numeric policy,
input format, trust boundary and reproducible tests. The original fill-gate
candidate source was unavailable; compatibility with that candidate is
**NOT YET ACCEPTED**. Neither this module nor its synthetic test records prove
real fills, market-data authenticity, complete logs or broker execution.

```bash
cd fill-gate
python3 -I -B fill_gate.py examples/quotes_bom.csv examples/fills_float_tail_buy.jsonl --numeric-policy float64 --json
python3 -I -B reproduce.py --output ../../fill-gate-recheck
```

Runtime outputs and per-mutant assertion evidence are under
`fill-gate/evidence/release/`. Original trusted-evidence evidence is preserved
under `trusted-evidence/evidence/`. Source hashes identify the tested bytes;
they are not independent signatures of real-world execution.
