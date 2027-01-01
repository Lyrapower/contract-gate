# Did a retried MCP append write the same note twice?

[Mnemonic #90](https://github.com/ilyachch/mnemonic/issues/90) describes a lost reply to a note edit. You can test one mitigation today. Keep the original note's `content_hash` and supply it as `if_match_hash` on **both** attempts. Refreshing that hash before a blind retry can allow a second append.

## Run against your build

From your Mnemonic checkout, with Go, Git and Python 3.10+ on Linux, run

```sh
trial=$(mktemp -d) &&
go build -o "$trial/mnemonic" ./cmd/mnemonic &&
git clone -q --depth 1 https://github.com/Lyrapower/contract-gate.git "$trial/check" &&
python3 -I -B "$trial/check/examples/mnemonic_retry.py" "$trial/mnemonic"
```

Already have Contract Gate and a trusted Mnemonic executable? From the Contract Gate root use

```sh
python3 -I -B examples/mnemonic_retry.py /absolute/path/to/mnemonic
```

The [probe](mnemonic_retry.py) uses only the Python standard library and this checkout's trace checker. It starts local stdio servers with an empty temporary home and synthetic notes. No accounts, tokens, network calls by the probe or existing notes are needed. Run a binary you trust. Temporary directories do not sandbox executable code.

Expected on [9b89270](https://github.com/ilyachch/mnemonic/blob/9b89270cf358f944ce7ecd4efb1be30cad21a210/internal/store/markdownstore/store.go#L205-L234) and v0.1.0 on Linux

```text
blind       R4, 2 copies after restart and reindex
guarded     R4, 1 copy after restart and reindex, stale hash rejected
concurrent  1 append, 1 stale hash rejected
```

Exit 0 means all selected observations matched, including the deliberate duplicate in the control. For a recurring regression check, pin the reviewed checkout and add `--guarded-only` to skip that control. A nonzero exit requires investigation. A changed control can mean the underlying behavior improved.

## Apply it to your client

Save the note ID, intended edit and original content hash **before** dispatch. On timeout, keep the result unknown. A conditional `edit_note` request uses these arguments, with values from your own pre-edit read.

```json
{
  "identifier": "<note_id>",
  "append": "\nReviewed the deployment.\n",
  "if_match_hash": "<original content_hash>"
}
```

If the server rejects a stale hash, stop retrying and read the note. Another writer could have changed it. Even matching text cannot identify its author. Do not assume success, silently replace the hash or use a different write path.

## What the check observes

The observer sees the first response but withholds it from the retry decision. This models a lost reply without interrupting a live connection. It restarts the server, rebuilds the index and resubmits the original arguments. Two more fresh servers start together for the concurrent case. Contract Gate flags both repeated calls as R4 because the trace carries no shared idempotency key. The probe separately reads the Markdown bytes, checks content hashes and counts markers. The log alone cannot distinguish the two outcomes.

This checks a file precondition. It cannot replay a prior receipt, detect every transient write or guarantee exactly-once execution. Returning the file to its original bytes can make the old hash valid again. Revocation, key scope and durable replay state remain outside this test. No upstream integration is implied.

[Report a result or where you got stuck](https://github.com/Lyrapower/contract-gate/issues/new?template=using-it.yml) if useful. A date, version, command and three output lines are enough. Leave out note contents, private paths and credentials.
