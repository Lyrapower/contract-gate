#!/usr/bin/env python3
"""Check check_log.py against the Claude Code program installed here.

Starts a scripted stand-in for the model on 127.0.0.1 and a ticket server that writes down every
call it receives. Runs `claude -p`, then a forked resume, in a throwaway home folder. The calls that
check_log reports as sent twice must be exactly the ones the ticket server received twice.

No account, key or model is used, and your own sessions are not touched.
Run: python3 -B live_check.py      Exit: 0 match, 1 mismatch, 2 could not run.
"""
import collections
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
CREATE, DELETE = "mcp__desk__create_ticket", "mcp__desk__delete_ticket"
RUN_1 = [(CREATE, {"title": "lost"}),   # done, but the answer is an error
         (CREATE, {"title": "lost"}),   # so the agent sends it again
         (CREATE, {"title": "other"}),
         (DELETE, {"title": "x"}),      # not allowed: never reaches the server
         (DELETE, {"title": "x"})]
RUN_2 = [(CREATE, {"title": "other"})]  # sent again after a resume


def desk(ledger):
    """A stdio MCP server. The ledger is the truth this check compares with."""
    schema = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}
    for line in sys.stdin:
        m = json.loads(line)
        if m.get("id") is None:
            continue
        reply = {"error": {"code": -32601, "message": "unknown method"}}
        if m["method"] == "initialize":
            reply = {"result": {"protocolVersion": m["params"]["protocolVersion"], "capabilities": {"tools": {}},
                                "serverInfo": {"name": "desk", "version": "1"}}}
        elif m["method"] == "tools/list":
            reply = {"result": {"tools": [{"name": n, "description": n, "inputSchema": schema}
                                          for n in ("create_ticket", "delete_ticket")]}}
        elif m["method"] == "tools/call":
            first = not os.path.exists(ledger)
            with open(ledger, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(["mcp__desk__" + m["params"]["name"], m["params"]["arguments"]]) + "\n")
            reply = {"result": {"content": [{"type": "text", "text": "timed out" if first else "{}"}], "isError": first}}
        print(json.dumps(dict(reply, jsonrpc="2.0", id=m["id"])), flush=True)


def model(steps):
    left = list(steps)

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, kind, body, status=200):
            self.send_response(status)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_HEAD(self):
            self._send("text/plain", b"")

        def do_GET(self):
            self._send("application/json", b"{}", 404)

        def do_POST(self):
            ask = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            if "count_tokens" in self.path:
                return self._send("application/json", b'{"input_tokens":1}')
            block, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": "done"}
            if ask.get("tools") and left:
                name, args = left.pop(0)
                block = {"type": "tool_use", "id": "toolu_%d" % (len(steps) - len(left)), "name": name, "input": {}}
                delta = {"type": "input_json_delta", "partial_json": json.dumps(args)}
            stop = "tool_use" if block["type"] == "tool_use" else "end_turn"
            usage = {"input_tokens": 1, "output_tokens": 1}
            message = {"id": "msg_%d" % len(left), "type": "message", "role": "assistant", "model": ask.get("model"),
                       "stop_reason": None, "stop_sequence": None, "usage": usage}
            if not ask.get("stream"):
                full = dict(block, input=json.loads(delta["partial_json"])) if stop == "tool_use" else dict(block, text="done")
                return self._send("application/json", json.dumps(dict(message, content=[full], stop_reason=stop)).encode())
            events = [{"type": "message_start", "message": dict(message, content=[])},
                      {"type": "content_block_start", "index": 0, "content_block": block},
                      {"type": "content_block_delta", "index": 0, "delta": delta},
                      {"type": "content_block_stop", "index": 0},
                      {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 1}},
                      {"type": "message_stop"}]
            self._send("text/event-stream", "".join("event: %s\ndata: %s\n\n" % (e["type"], json.dumps(e)) for e in events).encode())

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def run(program, home, steps, extra):
    server = model(steps)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": home, "ANTHROPIC_API_KEY": "not-a-key",
           "ANTHROPIC_BASE_URL": "http://127.0.0.1:%d" % server.server_port, "NO_PROXY": "127.0.0.1",
           "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    try:
        p = subprocess.run([program, "-p", "go", "--mcp-config", os.path.join(home, "mcp.json"), "--strict-mcp-config",
                            "--allowedTools", CREATE, "--output-format", "json"] + extra, env=env, cwd=os.path.join(home, "work"),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        return json.loads(p.stdout)["session_id"]
    except (subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as e:
        print("claude did not finish a scripted run: %r" % e, file=sys.stderr)
        raise SystemExit(2)
    finally:
        server.shutdown()
        server.server_close()


def main():
    import check_log
    program = shutil.which("claude")
    if not program:
        print("claude is not on PATH", file=sys.stderr)
        return 2
    version = subprocess.run([program, "--version"], capture_output=True, text=True).stdout.strip()
    with tempfile.TemporaryDirectory() as home:
        os.mkdir(os.path.join(home, "work"))
        ledger = os.path.join(home, "ledger.txt")
        with open(os.path.join(home, "mcp.json"), "w", encoding="utf-8") as fh:
            json.dump({"mcpServers": {"desk": {"command": sys.executable, "args": ["-B", os.path.abspath(__file__), "--desk", ledger]}}}, fh)
        session = run(program, home, RUN_1, [])
        run(program, home, RUN_2, ["--resume", session, "--fork-session"])
        with open(ledger, encoding="utf-8") as fh:
            received = collections.Counter(tuple(map(json.dumps, json.loads(line))) for line in fh)
        report = check_log.check([os.path.join(home, ".claude", "projects")], os.path.join(HERE, "examples", "contracts.json"))
    twice = sum(n - 1 for n in received.values())
    got = {"repeats": sum(v["rule"] == "R4" for v in report["violations"]), "other": sum(v["rule"] != "R4" for v in report["violations"]),
           "judged": report["counts"]["judged"], "never_ran": report["counts"]["never_ran"], "exit": report["exit"]}
    want = {"repeats": twice, "other": 0, "judged": sum(received.values()), "never_ran": 2, "exit": 1}
    print(json.dumps({"claude": version, "server_received": sum(received.values()), "got": got, "want": want}))
    return 0 if got == want and twice == 2 else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--desk"]:
        desk(sys.argv[2])
    else:
        sys.exit(main())
