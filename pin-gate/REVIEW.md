# Compare registry exports or select model-visible tools

Run from this directory with Python 3.10+ and SQLite. Use a private working directory and protect the files as trusted local policy. The examples use synthetic inputs. Do not publish real catalog contents.

## Registry snapshots

Save the complete JSON arrays from the same catalog, organization and permission scope, before and after sync. A designated reviewer should inspect the first export before creating the baseline. Keep the baseline outside any agent-writable workspace. Supply a stable, non-secret identity from trusted configuration.

```sh
python3 -I review.py registry-demo
python3 -I review.py snapshot full.json reviewed.json --identity org-a/catalog-1
python3 -I review.py diff reviewed.json current.json --identity org-a/catalog-1
python3 -I review.py diff reviewed.json current.json --identity org-a/catalog-1 --html > changes.html
```

The snapshot refuses to overwrite. The diff returns JSON by default. Exit 0 means unchanged in the compared fields with annotations available, 1 means added/removed/changed, 2 means invalid or unavailable input, and 3 means no visible differences but incomplete annotation coverage. Check missingAnnotations even on exit 1. Open the static HTML locally. The comparison includes name, description, parameters (inputSchema) and annotations when returned. A picker row without parameters is invalid. The route's full view can still omit annotations. Empty or filtered exports require manual scope checks. There is no built-in access to an administrator API or an earlier server state.

## Before constructing model tools

Save a complete merged MCP tools/list result as list.json, with a tools array. Reject fetch errors before running the selector. The identity must distinguish the configured endpoint or executable, arguments, tenant and principal without including credentials. The script does not derive or authenticate it.

```sh
python3 -I review.py review-demo
python3 -I review.py inspect list.json --identity demo/stdio-1
python3 -I review.py changes old.json list.json --identity demo/stdio-1
python3 -I review.py project list.json --identity demo/stdio-1 --database local.db
# After inspecting exact definitions, replace HASH with a digest from inspect.
python3 -I review.py project list.json --identity demo/stdio-1 --database local.db --select HASH
```

Run inspect and changes for a human only. Only project stdout on exit 0 is suitable as an input to a host's tool selection. Clear cached tools on failure. Never give raw diffs, error text or withheld definitions to the model. A successful empty selection is valid. Keep existing allow/deny checks and call-time permission checks. Repeat --select for the complete set to approve. Use --deny NAME to exclude a tool for this projection. With --always, the approval is for this run only. Review mode has no automatic first approval. Pin mode (--mode pin) accepts the first observation for a new identity. Re-review explicitly in review mode after drift. Trust mode (--mode trust) is an explicit bypass. Do not let a server or workspace choose the mode, identity, approvals or database.

Hashes cover the identity and complete decoded JSON definition (sorted keys, compact Python JSON, ASCII escapes, SHA-256). This is a local format, not RFC 8785. Serialize refreshes in the host, replace prior model-facing lists, and invalidate stale selections on reconnect. This offline example does not implement a client UI, transport, overrides, live dispatch enforcement, tamper-resistant storage or retroactive removal from a conversation. A trusted local operator and complete snapshots are assumed.
