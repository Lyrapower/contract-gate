"""Check a retried MCP append in a disposable Mnemonic project (Python 3.10+, POSIX)."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from contract_gate import check_trace

MARK = "retry-probe-47"
CONTRACT = {"tools": {"edit_note": {"side_effect": "local_write", "idempotent": False,
                                   "input_schema": {"type": "object"}}}}


def require(ok, message):
    if not ok:
        raise ValueError(message)


async def call(binary, home, tool, args, barrier=None):
    """Start a new stdio server for every call, including the retry."""
    proc = await asyncio.create_subprocess_exec(
        binary, "stdio", "--project", "probe", cwd=home, env={"HOME": str(home)},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    async def request(method, params, seq):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if seq is not None:
            message["id"] = seq
        proc.stdin.write(json.dumps(message).encode() + b"\n")
        await proc.stdin.drain()
        if seq is None:
            return
        while True:
            line = await proc.stdout.readline()
            require(line, "server stopped before reply")
            reply = json.loads(line)
            if "id" not in reply and "method" in reply:
                continue
            require(reply.get("jsonrpc") == "2.0" and type(reply.get("id")) is int
                    and reply["id"] == seq
                    and "error" not in reply and isinstance(reply.get("result"), dict),
                    f"invalid or failed {method} reply")
            return reply["result"]

    try:
        init = await request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                             "clientInfo": {"name": "retry-probe", "version": "1"}}, 1)
        require(init.get("serverInfo", {}).get("name") == "mnemonic", "unexpected server")
        await request("notifications/initialized", {}, None)
        if barrier:
            ready, go = barrier
            ready.set()
            await go.wait()
        result = await request("tools/call", {"name": tool, "arguments": args}, 2)
        # Go SDK v1.4 debounces list_changed for 10 ms. Closing stdin during
        # that notification can turn a successful call into a server EOF error.
        await asyncio.sleep(0.05)
        await request("ping", {}, 3)
        proc.stdin.close()
        require(await proc.wait() == 0, "server exited unsuccessfully")
        return result
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


def success(result):
    require(result.get("isError", False) is False and
            isinstance(result.get("structuredContent"), dict), "tool did not succeed")
    return result["structuredContent"]


def check_file(project, note, copies):
    require(project.is_dir() and not project.is_symlink()
            and not project.parent.is_symlink(), "invalid project root")
    paths = list(project.rglob("*.md"))
    require(len(paths) == 1 and paths[0] == note and note.is_file() and not note.is_symlink(),
            "unexpected note inventory")
    data = note.read_bytes()
    body = data.split(b"\n---\n", 1)
    require(len(body) == 2 and data.count(MARK.encode()) == copies and
            body[1].split() == [b"before-probe"] + [MARK.encode()] * copies,
            f"expected {copies} copies with original body intact")
    return "sha256:" + hashlib.sha256(data).hexdigest()


def conflict(result):
    return result.get("isError") is True and any(
        "content hash mismatch" in part.get("text", "") for part in result.get("content", []))


async def scenario(binary, home, mode):
    (home / ".mnemonic").mkdir()
    project = home / ".mnemonic" / "probe"
    subprocess.run([binary, "project", "init", "probe", "--json"], cwd=home,
                   env={"HOME": str(home)}, capture_output=True, check=True, timeout=15)
    created = success(await call(binary, home, "create_note",
                                 {"title": "Probe", "body": "before-probe", "tags": []}))
    note = project / "probe.md"
    original = check_file(project, note, 0)
    require(created["content_hash"] == original, "initial digest mismatch")
    args = {"identifier": created["note_id"], "append": "\n" + MARK + "\n"}
    if mode != "blind":
        args["if_match_hash"] = original

    if mode == "concurrent":
        ready = [asyncio.Event(), asyncio.Event()]
        go = asyncio.Event()
        tasks = [asyncio.create_task(call(binary, home, "edit_note", args, (r, go)))
                 for r in ready]
        try:
            await asyncio.gather(*(r.wait() for r in ready))
            go.set()
            replies = await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        require(sum(map(conflict, replies)) == 1, "expected one concurrent conflict")
        winner = success(next(r for r in replies if not conflict(r)))
        require(winner["content_hash"] == check_file(project, note, 1), "winner mismatch")
        print("concurrent  1 append, 1 stale hash rejected")
        return

    first = success(await call(binary, home, "edit_note", args))
    # Only the observer sees the first reply. The retry uses the original args verbatim.
    after = check_file(project, note, 1)
    require(first["content_hash"] == after, "first edit mismatch")
    rebuilt = success(await call(binary, home, "rebuild_index", {}))
    require(rebuilt["notes_indexed"] == 1 and check_file(project, note, 1) == after,
            "index rebuild changed the fixture")
    second = await call(binary, home, "edit_note", args)
    calls = [{"call_id": str(i), "tool": "edit_note", "args": args,
              "result": {"status": status}} for i, status in enumerate(
                  ("unknown", "error" if second.get("isError") else "ok"), 1)]
    require([rule for rule, *_ in check_trace(CONTRACT, calls)] == ["R4"],
            "missing repeated-write warning")
    if mode == "blind":
        require(success(second)["content_hash"] == check_file(project, note, 2),
                "blind retry behavior changed")
        print("blind       R4, 2 copies after restart and reindex")
    else:
        require(conflict(second) and check_file(project, note, 1) == after,
                "stale retry was not rejected with unchanged bytes")
        print("guarded     R4, 1 copy after restart and reindex, stale hash rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, help="path to a trusted mnemonic executable")
    parser.add_argument("--guarded-only", action="store_true",
                        help="skip the deliberately unsafe control in downstream CI")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    modes = ["guarded", "concurrent"]
    if not args.guarded_only:
        modes.insert(0, "blind")
    for mode in modes:
        with tempfile.TemporaryDirectory() as folder:
            asyncio.run(asyncio.wait_for(scenario(binary, Path(folder), mode), timeout=45))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, asyncio.TimeoutError,
            subprocess.SubprocessError) as exc:
        sys.exit(f"INCONCLUSIVE or changed behavior: {type(exc).__name__}: {exc}")
