"""Loaded after confinement. The first private line is bootstrap data, then MCP."""
import sys
import json

job = json.loads(sys.stdin.readline())


def ask(i, method, params):
    req = dict(jsonrpc="2.0", method=method, params=params)
    if i is not None:
        req["id"] = i
    print(json.dumps(req), flush=True)
    if i is not None:
        return json.loads(sys.stdin.readline())["result"]


ask(1, "initialize", dict(clientInfo=dict(name="confined", version="1"),
                          protocolVersion="2025-11-25", capabilities={}))
ask(None, "notifications/initialized", {})
for i, (name, args) in enumerate([("write_artifact", dict(path="result.txt", text=job["text"])),
                                  ("verify_file", dict(path="result.txt")), ("consume", {})], 2):
    reply = ask(i, "tools/call", dict(name=name, arguments=dict(run_id=job["run_id"], **args)))
    result = json.loads(reply["content"][0]["text"])
    if result["accepted"] != (i == 4):
        raise RuntimeError()
if result["text"] != job["text"] or result["consumed"] is not True:
    raise RuntimeError()
