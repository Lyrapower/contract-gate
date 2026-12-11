# TraceDelta · experimental

Two successful runs can write to different destinations. Compare recorded activity locally
before adopting a new prompt or model. No network requests, model calls or tool replay.

From the repository root, use Python 3.9+ with the standard library.

```sh
p=examples
python3 trace-delta/tracedelta.py "$p/contracts.json" "$p/good.jsonl" "$p/good.jsonl"
python3 trace-delta/tracedelta.py "$p/contracts.json" "$p/good.jsonl" "$p/bad.jsonl"
python3 -m unittest discover -s tests
```

Expect exit 0 on the first comparison and 1 on the second. Exit 2 indicates invalid
or unreadable input. The second comparison flags five new or changed write attempts,
two calls missing confirmation, one unknown tool, one extra error and a deficit of
one successful call by tool. These counts overlap.

Use a trusted policy, reference run and checker version. Only use bounded UTF-8
regular files up to 4 MiB each. Each nonblank JSONL record needs a unique string
call_id, string tool, object args and result.status of ok or error. Optional retry_of
must name a prior call. Duplicate keys and nonfinite numbers fail validation.

- Each tool needs side_effect of none, local_write, external_write or irreversible.
  The optional boolean requires_confirmation defaults to true for irreversible
  operations and false otherwise. An explicit true also applies to local operations.
  Candidate confirmations must be nonblank strings. Presence cannot establish authority.
- Compare counts by tool and structured arguments for writes, including failed attempts.
  Ignore object key order. Count positive differences per group. Review unknown tools
  and missing confirmations even when the baseline has the same problem.
- Also review increases in total retries or errors and summed decreases in successful
  calls per tool. Legitimate optimizations can trigger review.
- The CLI emits aggregate counts only. It cannot detect all reorderings, changed read
  targets, forged records, incomplete logs or outcome differences. Use equivalent tasks
  and check coverage independently. Exit 0 only describes these comparisons.
