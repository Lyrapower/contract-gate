# Reading this release's evidence

Use `evidence/release/summary.json` as the current release campaign entry point.
It identifies the exact Python/runtime, five validated stages, source and
fixture hashes before/after, and individual reports. The final mutation report
is `evidence/release/mutations.json`; its per-mutant complete test reports and
raw output are in `evidence/release/mutations.logs/`.

The scope is local validation of this new standalone protocol and its test
machinery. `LOCAL_CHECKS_VERIFIED` does not establish live fills, quote
authenticity, complete logs or a protected production deployment.

## Deliberately retained development observations

`evidence/development/` is a history of findings resolved before this release.
It is not the current acceptance report.

- `first_campaign/` preserves the complete first campaign: 142 tests and 48 of
  49 targeted mutations killed. N17 survived because removing the rejection of
  direct Python `float` inputs lacked an explicit test. Five API tests with
  decimal/integer/string positive controls were added; the implementation's
  original numeric type guard did not need to change.
- `runner_audit/` records an actual shadow-module failure before the runner
  stopped inserting source directories into `sys.path`, followed by its local
  post-change observations.
- `independent_audit/fill-gate-runner-independent-audit.json` contains separate
  shadow/bytecode and mutation-accounting controls. The intentionally invalid
  source/import/SystemExit/runtime/missing-test/changed-test cases and timeout
  are expected rejections. They are not successful mutation kills.
- `independent_audit/fill-gate-runner-capability-absence-audit.json` records a
  subsequently discovered empty-registry fallback. The absence of
  `sys.stdlib_module_names` was simulated on the recorded Python interpreter;
  it was not a separate Python 3.9 execution.
- `independent_audit/fill-gate-runner-capability-fix-recheck.json` records the
  focused recheck of that fix. The final release's runner probes also require
  `CAPABILITY_BLOCKED`, exit 2, zero compiled candidate sources and zero tests
  when the registry is absent. Zero tests in this deliberately blocked case
  never produce a successful test-baseline or mutation verdict.

Earlier runner hashes in development reports intentionally differ from the
final runner hash. The core price checker remained unchanged while test and
harness findings were resolved. The current source/fixture inventory is pinned
inside the release campaign, and all packaged bytes have a separate release
manifest.

## Reproduction

From this directory, use a new output directory outside the source directory:

```bash
python3 -I -B reproduce.py --output /tmp/fill-gate-recheck
```

Runtime timestamps and temporary paths naturally change. Test identities,
checked source hashes, explicit outcomes and mutation attribution are the
comparison targets; byte-identical timestamped reports are not required.

The original screenshot's 28-test/39-mutant claim is not reused as evidence.
Compatibility with its unavailable source remains **NOT YET ACCEPTED**.
