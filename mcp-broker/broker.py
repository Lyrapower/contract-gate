"""One operator-pinned local handoff per stdio server. Run with python3 -I -B."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import select
import stat
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import evidence_collector as c

g = c.gate
VERSION = "2025-11-25"
TARGET = "result.txt"
LIMIT = 65536
CHILD_SECONDS = 5
SESSION_SECONDS = 45
REFUSE_SECONDS = 5


def need(ok, code):
    g.require(ok, code, "broker precondition")


def contracts_v1():
    contracts = {"tools": {
        "write_artifact": {
            "side_effect": "local_write", "idempotent": False, "mutates_input": False,
            "requires_confirmation": True, "input_path_fields": [], "output_path_field": "path",
            "verify_with": ["verify_file"],
            "input_schema": {"type": "object", "additionalProperties": False, "required": ["path", "text"],
                             "properties": {"path": {"type": "string", "minLength": 1}, "text": {"type": "string"}}},
            "output_schema": {"type": "object", "additionalProperties": False, "required": ["path", "bytes_written"],
                              "properties": {"path": {"type": "string"}, "bytes_written": {"type": "integer", "minimum": 0}}}},
        "verify_file": {
            "side_effect": "none", "idempotent": True, "verify_target_field": "path",
            "input_schema": {"type": "object", "additionalProperties": False, "required": ["path"],
                             "properties": {"path": {"type": "string", "minLength": 1}}},
            "output_schema": {"type": "object", "additionalProperties": False, "required": ["verified"],
                              "properties": {"verified": {"type": "boolean", "enum": [True]}}}}}}
    return contracts


def plan_for(text):
    need(type(text) is str and 0 < len(text.encode()) <= 4096, "TEXT")
    return [{"call_id": "write-1", "tool": "write_artifact",
             "args": {"path": TARGET, "text": text}},
            {"call_id": "verify-1", "tool": "verify_file", "args": {"path": TARGET}}]


def predicate(text):
    data = text.encode()
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def prepare(base, text, *, ephemeral=False):
    """Operator only. The parent directory and installed code must be protected."""
    plan = plan_for(text)
    base.mkdir(mode=0o700)
    root = base / "artifacts"
    trust = base / "trust"
    for d in (root, trust, trust / "replay"):
        d.mkdir(mode=0o700)
    contracts = contracts_v1()
    policy = dict(schema=g.POLICY_VERSION, run_id="mcp-" + secrets.token_hex(16),
                  challenge=secrets.token_hex(32), contracts_sha256=g.digest(contracts),
                  root=g.fs.root_identity(root), claim_scope="declared-artifacts",
                  required_calls=plan, allowed_write_paths=[TARGET],
                  artifacts={TARGET: predicate(text)}, valid_until_ns=time.time_ns() + 900_000_000_000)
    if ephemeral:
        c._private_json(trust / "confined", {"run_id": policy["run_id"]})
    else:
        keys = {role: secrets.token_bytes(32) for role in ("collector", "authority", "verifier")}
        g.validate_policy(contracts, policy, keys, root, time.time_ns())
        c._private_json(trust / "keys.json", {k: v.hex() for k, v in keys.items()})
    for name, value in [("policy", policy), ("contracts", contracts)]:
        c._private_json(trust / (name + ".json"), value)
    return policy["run_id"]


def private_dir(path):
    st = path.lstat()
    need(stat.S_ISDIR(st.st_mode) and st.st_uid == os.geteuid()
         and not st.st_mode & 0o077, "DIRECTORY")


class Session:
    def __init__(self, base, *, channels=None):
        self.root = base / "artifacts"
        self.trust = base / "trust"
        self.state = self.trust / "replay"
        for d in (base, self.root, self.trust, self.state):
            private_dir(d)
        self.paths = {k: self.trust / (k + ".json") for k in ("contracts", "policy", "keys", "bundle")}
        self.policy = p = self.read("policy")
        self.contracts = self.read("contracts")
        need((self.trust / "confined").exists() == (channels is not None), "MODE_MISMATCH")
        self.keys = channels if channels is not None else {
            k: bytes.fromhex(v) for k, v in self.read("keys").items()}
        self.validate()
        self.plan = p["required_calls"]
        text = self.plan[0]["args"]["text"]
        need(self.plan == plan_for(text) and self.contracts == contracts_v1()
             and p["artifacts"] == {TARGET: predicate(text)}, "PROFILE")
        # Atomically burn this session before any execution, even on crash or EOF.
        try:
            c._private_json(self.trust / "started", {"run_id": p["run_id"]})
        except FileExistsError:
            need(False, "SESSION_USED")
        fd = os.open(self.trust, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        need(not any(self.root.iterdir()), "DIRTY_ROOT")
        self.rec = c.Recorder(p, self.keys)
        self.rec.append("start", dict(policy_sha256=g.digest(p), contracts_sha256=g.digest(self.contracts),
                                      root=p["root"], baseline=g.fs.snapshot_tree(self.root),
                                      collection="broker-observed"))
        self.step = 0
        self.audit = {}
        self.deadline = time.monotonic() + SESSION_SECONDS

    def read(self, key):
        return g._read_input(self.paths[key], self.root, private=True)

    def validate(self):
        g.validate_policy(self.contracts, self.policy, self.keys, self.root, time.time_ns())

    def tools(self):
        specs = []
        for call in self.plan + [{"tool": "consume", "args": {}}]:
            props = {k: {"type": "string"} for k in ["run_id", *call["args"]]}
            specs.append(dict(name=call["tool"], inputSchema=dict(type="object", properties=props,
                         required=list(props), additionalProperties=False)))
        return specs

    def child(self, kind, source, payload, *args):
        remaining = self.deadline - time.monotonic()
        need(remaining > 0, "TIMEOUT")
        run = c._child([sys.executable, "-I", "-B", "-c", source, *args],
                       str(self.root), payload=payload, timeout=min(CHILD_SECONDS, remaining))
        self.audit[kind] = {k: run[k] for k in ("returncode", "elapsed_ns")}
        out = c._successful_output(run, kind)
        need(out["isolated"] is True and out["pid"] != os.getpid(), "CHILD")
        self.audit[kind]["pid"] = out["pid"]
        return out

    def write(self, call):
        need(not any(self.root.iterdir()), "DIRTY_ROOT")
        grant = c.pinned_grant(self.policy, call)
        self.rec.append("grant", grant)
        now = time.time_ns()
        need(grant["not_before_ns"] <= now <= grant["expires_ns"], "EXPIRED")
        self.rec.append("dispatch", dict(call=call, grant_id=grant["grant_id"], time_ns=now))
        out = self.child("writer", c.WRITER_SOURCE,
                         dict(root=str(self.root), text=call["args"]["text"]))
        snap = g.fs.snapshot_file(self.root, TARGET)
        expected = self.policy["artifacts"][TARGET]
        need(out["path"] == TARGET and type(out["bytes_written"]) is int
             and out["bytes_written"] == expected["size"]
             and all(snap[k] == v for k, v in expected.items()), "WRITE_MISMATCH")
        self.written = snap
        self.rec.append("result", dict(call_id=call["call_id"], artifacts=[snap],
                        result=dict(status="ok", touched_paths=[TARGET],
                                    output=dict(path=TARGET, bytes_written=snap["size"]))))
        return {"stage": "written", "accepted": False}

    def verify(self, call):
        need(self.written == g.fs.snapshot_file(self.root, TARGET), "IDENTITY_CHANGED")
        self.rec.append("dispatch", dict(call=call, grant_id=None, time_ns=time.time_ns()))
        spec = self.policy["artifacts"][TARGET]
        out = self.child("verifier", c.VERIFIER_SOURCE,
                         dict(root=str(self.root), path=TARGET, expected_sha256=spec["sha256"],
                              expected_size=spec["size"]), str(HERE.parent / "evidence_fs.py"))
        need(out["verified"] is True and out["artifact"] == self.written, "PREDICATE")
        self.rec.append("result", dict(call_id=call["call_id"], artifacts=[],
                        result=dict(status="ok", touched_paths=[], output={"verified": True})))
        ids = [x["call_id"] for x in self.plan]
        self.rec.append("verify", dict(write_call_id=ids[0], verifier_call_id=ids[1],
                        checks=[dict(kind="sha256-equals", artifact=out["artifact"], ok=True)]))
        self.rec.append("claim", dict(completed=True, call_ids=ids, artifact_paths=[TARGET]))
        self.rec.append("end", dict(call_ids=ids, result_ids=ids, final_tree=g.fs.snapshot_tree(self.root),
                                    pending=0, dropped=0))
        self.bundle = self.rec.finish()
        c._private_json(self.paths["bundle"], self.bundle)
        report = self.check_bundle()
        need(report["accepted"] is True and report["bundle_sha256"] == g.digest(self.bundle), "GATE")
        self.audit["gate"]["report"] = report
        return {"stage": "verified", "accepted": False}

    def check_bundle(self):
        run = c.run_gate_cli(dict(paths=self.paths, root=self.root, trust_dir=self.trust))
        self.audit["gate"] = {k: run[k] for k in ("returncode", "elapsed_ns")}
        return c._successful_output(run, "gate")

    def consume(self):
        bundle = self.read("bundle")
        need(g.canonical(bundle) == g.canonical(self.bundle), "BUNDLE_CHANGED")
        result = g.consume_bundle(self.contracts, self.policy, bundle, self.keys, self.root, self.state)
        report = result["report"]
        self.audit["consumption"] = report
        need(report.get("consumed") is True and report["accepted"] is True, "HANDOFF")
        data = result["bytes"][TARGET]
        need(data == self.plan[0]["args"]["text"].encode(), "BYTES")
        return dict(stage="consumed", accepted=True, consumed=True, run_id=self.policy["run_id"],
                    bundle_sha256=report["bundle_sha256"], text=data.decode(),
                    global_execution_complete=False)

    def call(self, params):
        self.validate()
        g.exact(params, {"name", "arguments"}, "params")
        args = params["arguments"]
        need(type(args) is dict and args.get("run_id") == self.policy["run_id"], "WRONG_RUN")
        actual = {k: v for k, v in args.items() if k != "run_id"}
        if self.step < 2:
            plan = self.plan[self.step]
            need(params["name"] == plan["tool"] and g.canonical(actual) == g.canonical(plan["args"]),
                 "OUT_OF_PLAN")
            result = (self.write if self.step == 0 else self.verify)(plan)
        else:
            need(self.step == 2 and params["name"] == "consume" and not actual, "OUT_OF_PLAN")
            result = self.consume()
        self.step += 1
        return {"content": [{"type": "text", "text": json.dumps(result)}], "isError": False}


def frames(deadline):
    buf = bytearray()
    for _ in range(16):
        while b"\n" not in buf:
            need(len(buf) < LIMIT, "FRAME_LIMIT")
            wait = max(0, deadline - time.monotonic())
            need(wait and select.select([0], [], [], wait)[0], "TIMEOUT")
            block = os.read(0, min(4096, LIMIT - len(buf)))
            need(block, "INCOMPLETE")
            buf.extend(block)
        line, _, buf = buf.partition(b"\n")
        yield g.loads(bytes(line).decode("utf-8", "strict"))
    need(False, "MESSAGE_LIMIT")


def send(response, deadline):
    data = memoryview(g.canonical(response) + b"\n")
    while data:
        wait = max(0, deadline - time.monotonic())
        need(wait and select.select([], [1], [], wait)[1], "TIMEOUT")
        try:
            data = data[os.write(1, data):]
        except BlockingIOError:
            continue


def serve(session):
    phase, seen = 0, set()
    rid = None
    os.set_blocking(1, False)
    try:
        for req in frames(session.deadline):
            need(type(req) is dict and req.get("jsonrpc") == "2.0", "RPC")
            method = req.get("method")
            if phase == 1 and method == "notifications/initialized":
                need(set(req) <= {"jsonrpc", "method", "params"} and req.get("params", {}) == {}, "INIT")
                phase = 2
                continue
            if method == "tools/list" and "params" not in req:
                req = dict(req, params={})
            g.exact(req, {"jsonrpc", "id", "method", "params"}, "request")
            key = req["id"]
            need(type(key) in (int, str) and key not in seen, "REQUEST_ID")
            seen.add(key)
            rid = key
            p = req["params"]
            if phase == 0 and method == "initialize":
                g.exact(p, {"clientInfo", "protocolVersion", "capabilities"}, "init")
                need(p["protocolVersion"] == VERSION and type(p["capabilities"]) is dict
                     and type(p["clientInfo"]) is dict and all(type(p["clientInfo"].get(k)) is str
                     for k in ("name", "version")), "INIT")
                result = dict(protocolVersion=VERSION, capabilities={"tools": {}},
                              serverInfo={"name": "contract-gate-local", "version": "0.1.0"})
                phase = 1
            elif phase == 2 and method == "tools/list" and p == {}:
                result = {"tools": session.tools()}
            elif phase == 2 and method == "tools/call":
                result = session.call(p)
            else:
                need(False, "METHOD_OR_ORDER")
            send(dict(jsonrpc="2.0", id=rid, result=result), session.deadline)
            rid = None
            if session.step == 3:
                return 0
    except Exception as exc:
        reason = "CHILD_TIMEOUT" if isinstance(exc, subprocess.TimeoutExpired) else getattr(exc, "code", "BLOCKED")
        session.audit["failure"] = reason
        if rid is not None:
            send(dict(jsonrpc="2.0", id=rid, error={"code": -32000, "message": reason}), session.deadline)
        return 2


def refuse(code):
    """The session never started. Say why to a client that sends initialize; run nothing."""
    deadline = time.monotonic() + REFUSE_SECONDS
    os.set_blocking(1, False)
    try:
        req = next(frames(deadline))
        if type(req) is dict and req.get("method") == "initialize" and type(req.get("id")) in (int, str):
            send(dict(jsonrpc="2.0", id=req["id"], error={"code": -32000, "message": code}), deadline)
    except Exception:
        pass


def main():
    try:
        _, mode, path = sys.argv
        base = Path(path).absolute()
        if mode == "prepare":
            data = sys.stdin.buffer.read(4097)
            print(prepare(base, data.decode("utf-8")))
            return 0
        need(mode == "serve", "USAGE")
        try:
            s = Session(base)
        except Exception as exc:
            refuse(getattr(exc, "code", type(exc).__name__))
            raise
        try:
            return serve(s)
        finally:
            s.audit.update(pid=os.getpid(), completed_steps=s.step)
            c._private_json(s.trust / "runtime.json", s.audit)
    except Exception as exc:
        print("NOT YET ACCEPTED", getattr(exc, "code", type(exc).__name__), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
