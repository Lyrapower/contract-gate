"""Operator-driven example and black-box stdio client. No Python package install."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PY = [sys.executable, "-I", "-B"]
SERVER = PY + [str(HERE / "broker.py")]
TEXT = "Contract Gate · verified handoff\n"
VERSION = "2025-11-25"


def check(value, message):
    if not value:
        raise RuntimeError(message)


def load(path):
    return json.loads(path.read_text())


def setup(base, text=TEXT):
    r = subprocess.run(SERVER + ["prepare", str(base)], input=text.encode(), capture_output=True, timeout=8)
    check(r.returncode == 0, r.stderr)
    return r.stdout.decode().strip()


def rpc(i, method, params):
    return dict(jsonrpc="2.0", id=i, method=method, params=params)


def requests(run, text=TEXT):
    return [rpc(i, "tools/call", dict(name=k, arguments=dict(run_id=run, **args)))
            for i, (k, args) in enumerate([("write_artifact", dict(path="result.txt", text=text)),
                                           ("verify_file", dict(path="result.txt")), ("consume", {})], 2)]


class Client:
    def __init__(self, base, command=SERVER):
        self.log = []
        self.p = subprocess.Popen(command + ["serve", str(base)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait(timeout=4)
        for stream in (self.p.stdin, self.p.stdout, self.p.stderr):
            stream.close()

    def finish(self):
        self.p.stdin.close()
        code = self.p.wait(timeout=8)
        check(not self.p.stdout.read(), "unexpected additional stdout")
        return code

    def send(self, req, notify=False):
        self.p.stdin.write(json.dumps(req).encode() + b"\n")
        if notify:
            return
        check(select.select([self.p.stdout], [], [], 10)[0], "stdio response timeout")
        line = self.p.stdout.readline(65537)
        check(line and line.endswith(b"\n"), "missing response")
        reply = json.loads(line)
        check(reply.get("jsonrpc") == "2.0" and reply["id"] == req["id"]
              and type(reply["id"]) is type(req["id"]), "bad correlation")
        if req["method"] == "tools/call":
            for d, m in [("client_to_server", req), ("server_to_client", reply)]:
                self.log.append(dict(connection_id="local", direction=d, message=m))
        return reply

    def init(self):
        r = self.send(rpc(0, "initialize", dict(protocolVersion=VERSION, capabilities={},
                                               clientInfo=dict(name="local-test", version="1"))))
        check(r["result"]["protocolVersion"] == VERSION, "wrong version")
        self.send(dict(jsonrpc="2.0", method="notifications/initialized"), True)
        tools = self.send(rpc(1, "tools/list", {}))["result"]["tools"]
        check([t["name"] for t in tools] == ["write_artifact", "verify_file", "consume"], "tools")

    def call(self, req):
        reply = self.send(req)
        check("result" in reply and reply["result"]["isError"] is False, repr(reply))
        return json.loads(reply["result"]["content"][0]["text"])


def independent(base, action):
    trust = base / "trust"
    args = PY + [str(ROOT / "evidence_gate.py"), action, "--root", str(base / "artifacts")]
    for k in ("keys", "contracts", "policy", "bundle"):
        args += ["--" + k, str(trust / (k + ".json"))]
    if action == "consume":
        args += ["--state-dir", str(trust / "replay")]
    r = subprocess.run(args, capture_output=True, timeout=8)
    return r.returncode, json.loads(r.stdout)


def demo(base):
    run = setup(base)
    with Client(base) as client:
        client.init()
        results = [client.call(req) for req in requests(run)]
        check(client.finish() == 0, "server exit")
    check([r["accepted"] for r in results] == [False, False, True], "premature completion")
    check(results[-1]["text"] == TEXT and results[-1]["consumed"] is True, "wrong bytes")
    trust = base / "trust"
    rc, verification = independent(base, "verify")
    check(rc == 0 and verification["bundle_sha256"] == results[-1]["bundle_sha256"], "independent verification")
    rc, replay = independent(base, "consume")
    check(rc == 1 and any(i["code"] == "REPLAY" for i in replay["issues"]), "replay accepted")
    runtime = load(trust / "runtime.json")
    check(len({runtime[k]["pid"] for k in ("writer", "verifier")} | {runtime["pid"]}) == 3, "process split")
    output = dict(status="VERIFIED_SCOPED", global_execution_complete=False, wire=client.log,
                  runtime=runtime, reverified=verification, replay=replay,
                  **{k: load(trust / (k + ".json")) for k in ("contracts", "policy", "bundle")})
    check(all(secret not in json.dumps(output) for secret in load(trust / "keys.json").values()), "key leak")
    return output


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(demo(Path(tmp) / "run"), indent=2, ensure_ascii=False))
