> Historical publication record for December 20. See [current scope](../RELEASE.md) for later changes.

# Publication record

This branch publishes the reviewed trusted-evidence extension after explicit
user authorization. The original package was first delivered without a remote
write; statements about no push in its archived report describe that earlier
handoff, not the current publication.

- Baseline: `169980fe9b39798ed17345657a5943676fb15bd5`.
- Original delivered ZIP SHA-256:
  `cc5a15ce0622f1afe774d3843de5c7572605def38e2ed8fad827e4062f6cd499`.
- All 76 upstream files remain byte-identical.
- Runtime implementation and tests remain byte-identical to the 10-stage
  reproduced evidence in `evidence/release/`.
- Publication-only changes: clarify this README's publication status, add this
  record, retain the original delivery manifest, and refresh the current manifest.
- Local check status: `LOCAL_CHECKS_VERIFIED`.
- Full deployment status: **NOT YET ACCEPTED**.

The explicit limitations for live Claude Code/MCP deployment, hostile same-UID
isolation, directory-only effects, unobserved ambient execution and remote effects
remain in force. Publishing source is not deployment acceptance.

The original review package's additive patch and historical runtime reports are
retained as evidence. The current root `RELEASE_MANIFEST.json` describes the
published files; `provenance/original-delivery-manifest.json` preserves the
original package's file manifest.
