# Runtime evidence index

The authoritative integrated run is `release/summary.json`: 10/10 stages
validated on the final source/test inventory. It reports LOCAL_CHECKS_VERIFIED
and explicitly keeps deployment_status NOT YET ACCEPTED.

- `release/source_inventory.json`: exact tested source and test hashes.
- `release/upstream_integrity.json`: 76 inherited upstream files, all identical.
- `release/*.runtime.json` and stdout/stderr files: actual commands and results.
- `release/core_mutations.json` + `release/core_mutations.logs/`: 38 executable
  core mutants, all killed through runtime assertions; zero invalid/error kills.
- `release/fs_mutations.json`: 16 executable filesystem mutants with the same
  assertion-only acceptance requirement.
- `release/smoke.json`: actual separate writer and verifier processes, CLI
  verification, one-time consumption, replay and post-verification tamper checks.
- `release/baseline_gaps.json`: six legacy scope gaps plus one positive control.
- `directory_scope_limit.json`: actual observed NON-detection of directory-only
  changes. Coverage is NOT YET ACCEPTED; this is not labelled a rejected attack.
- `package_check.json`: additive patch and first archive round-trip runtime.

Earlier files outside release/ preserve development and independent review runs.
In particular fs_mutations_initial.json is an initial harness run, not the final
acceptance result. It is retained to distinguish invalid/error outcomes from
subsequent assertion-based kills. The final source is identified by release/.

Ephemeral HMAC keys are excluded. Reproduction regenerates keys and a fresh run;
these archived reports are local runtime evidence, not public-key attestation.
Original mutation runners keep their upstream exit-code-based counting; the
new core/filesystem runners apply the stronger assertion-only rule.
