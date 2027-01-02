# Would a changed tool reach dispatch?

Run this offline regression from the root of a trusted [Botcrew checkout](https://github.com/AnshRoshan/Botcrew/tree/c34d039d71ee457f7085b627bdf0dfa1659e4daf). It needs Node 24, Python 3.10+ and Git. The clone fetches the example. The test needs no server, npm install, account or token.

```sh
trial=$(mktemp -d) &&
git clone -q --depth 1 https://github.com/Lyrapower/contract-gate.git "$trial/check" &&
node "$trial/check/examples/botcrew-review.mjs" "$PWD"
```

If both checkouts are already present, run from Contract Gate with `node examples/botcrew-review.mjs /path/to/Botcrew`. Use a reviewed commit in repeatable builds. The script imports TypeScript from the path you supply. Run only trusted code.

## Expected on c34d039

Each line reports a separate path. Node may also print a TypeScript module warning.

```text
manual: stale save and 18 refused dispatches, 0 calls on refusal. Control, reorder and re-review: 1 call each.
model: stale save and 18 refused dispatches, 0 calls on refusal. Control, reorder and re-review: 1 call each.
```

The unguarded control deliberately sends a call after an input schema change. Reordering descriptors and object keys preserves a review. A new matching review allows one call if policy allows it. Each successful invocation also tries a second call and requires rejection. A missing dependency, changed behavior or wrong count exits nonzero.

## Where to compare

The [fixture](botcrew-review.mjs) uses the upstream `openMcpInvocation`, `modelSessionGrant` and `decideToolCall` paths with synthetic discovery replies. Changing an input schema, output schema or idempotency hint produces the same reduced row in `parseToolList`. Keep the complete response from that discovery for the review check. A second independent fetch could observe a different catalog.

The fixture runs [review.py inspect](../pin-gate/REVIEW.md) on synthetic descriptors and compares a sorted set of definition hashes scoped to the fixture workspace, seat, endpoint and binding version. It checks a fresh discovery at save time and again before dispatch. Review state stays in memory. No definitions, credentials or tool arguments are printed. A changed sibling also invalidates a review, even if the requested tool stayed the same.

Each path tests nine catalog changes or malformed inputs, four identity changes, pagination, discovery failure, a response over 1 MiB, revoked permission and a reviewed write denied by policy. Refusal counts come from the mocked fetch boundary. The example also checks cleanup and the revoked-session exception to cleanup.

## Limits

This is an external test harness for the session helpers. It does not change Botcrew or install a production guard. It does not run the board UI, chat runner, database or a real network transport. The host must control identity, exact configuration, credential binding, policy and authorized operator review. The fixture supplies those inputs and cannot establish trust in them. Unchanged descriptors cannot establish unchanged server behavior.

[Optional feedback](https://github.com/Lyrapower/contract-gate/issues/new?template=using-it.yml) can include the date, checkout revisions, two result lines and whether you kept the test. Omit private data.
