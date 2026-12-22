# Contract Gate v0.1.0 · Verify an agent’s file handoff

First public release. Based on [b315b73](https://github.com/Lyrapower/contract-gate/commit/b315b73bfd928b4662bf2c951cf5349c126f149b).

Run `python3 -I -B quickstart.py` in the extracted source. A real subprocess writes a file, a separate checker verifies it and the gate permits one consumption. The demo also requires rejection of replay and post-verification changes. It checks the digest and scope before printing any success line.

This release adds the walkthrough, executable verdict checks, a CI step and a compatibility launcher for the historical replay. The existing trace CLI and evidence engine are unchanged. Existing trace users can keep their commands. See [trace reference](TRACE.md) and [integration guide](README_TRUSTED_EVIDENCE.md).

## Evidence and limits

- [December 21 CI](https://github.com/Lyrapower/contract-gate/actions/runs/50911425822) succeeded on the base commit. Its three checks cover legacy tests, scoped tests and the subprocess smoke. The release workflow also checks the quickstart verdicts.
- Local Python 3.12.16 on Linux ran 37 legacy and 200 extension tests, including missing calls, forged permission, file substitution and unlogged persistent writes. The historical replay also detected 16/16 filesystem and 38/38 core mutations. These are bounded test sets. Run the commands below to generate fresh logs.
- Successful strict verification means **VERIFIED_SCOPED**. Every example retains `global_execution_complete: false`. Deployment is **NOT YET ACCEPTED**. See the [threat model](trusted-evidence/THREAT_MODEL.md) before relying on the broker or integrating live tools.

## Which manifest applies?

The root RELEASE_MANIFEST.json is preserved as December 20 evidence for baseline 169980f. On b315b73, 320 of 321 entries still match by length and SHA-256. README.md differs. The workflow and six fill-gate files were outside that inventory. The manifest also excludes itself. Its LOCAL_CHECKS_VERIFIED label applies to the historical checks only.

The historical runner stops at stage zero on main because its 76-file pin includes README.md. Run `python3 -I -B release/replay.py ../evidence-run` from a clean copy. The launcher restores that single document in a temporary tree. The unchanged runner checks all 76 pins before testing. This verifies the staged sources. The CI checks run directly on the release tree.
