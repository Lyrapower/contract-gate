#!/usr/bin/env python3
"""Trusted-process integration reference and an actual local subprocess demo.

Recorder is a low-level API for an OPERATOR-TRUSTED broker, never an agent-facing
signing service. All role keys live in this reference harness. Separate signing
services, hostile same-UID isolation, and live Claude/MCP enforcement are NOT YET
ACCEPTED. There is deliberately no CLI that signs imported logs.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import types


def _trusted_source(name, filename):
    path = Path(__file__).absolute().parent / filename
    module = types.ModuleType(name)
    module.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    return module


gate = _trusted_source("_collector_gate", "evidence_gate.py")
SAMPLE_CONTENT = "contract-gate trusted execution evidence\nindependent byte predicate verified\n"
SAMPLE_PATH = "result.txt"


def _copy(value):
    return gate.loads(gate.canonical(value))


class Recorder:
    """Role-bound event construction for a trusted broker.

    append() observes no filesystem or process itself. The caller must obtain
    every payload through trusted execution/measurement; signing self-reported
    or imported agent logs does not make them trustworthy. The verifier still
    validates every payload, policy predicate, and actual artifact identity.
    """
    def __init__(self, policy, keys):
        gate._validate_keys(keys)
        gate.require(type(policy) is dict and policy.get("schema") == gate.POLICY_VERSION
                     and gate.token(policy.get("run_id")) and gate.digest_string(policy.get("challenge")),
                     "COLLECTOR_POLICY", "valid operator-pinned policy context required", "BLOCKED")
        self._policy = _copy(policy)
        self._keys = dict(keys)
        self._events = []
        self._head = gate.ZERO
        self._ended = False
        self._finished = False
        self._bytes = 0

    @property
    def events(self):
        """Detached observations; callers cannot mutate an already recorded event."""
        return _copy(self._events)

    def append(self, kind, payload):
        gate.require(not self._finished and not self._ended, "RECORDER_CLOSED", "no events after end/finish", "BLOCKED")
        gate.require(type(kind) is str and kind in gate.ROLES, "RECORDER_KIND", "unknown event kind", "BLOCKED")
        gate.require(bool(self._events) == (kind != "start"), "RECORDER_LIFECYCLE", "exactly one initial start required", "BLOCKED")
        gate.require(type(payload) is dict, "RECORDER_PAYLOAD", "payload must be a JSON object", "BLOCKED")
        gate.require(len(self._events) < gate.MAX_EVENTS, "RECORDER_LIMIT", "too many events", "BLOCKED")
        role = gate.ROLES[kind]
        body = {"seq": len(self._events), "previous": self._head,
                "run_id": self._policy["run_id"], "challenge": self._policy["challenge"],
                "kind": kind, "source": role, "payload": _copy(payload)}
        envelope = {"body": body, "mac": gate._mac(self._keys[role], role, body)}
        count = len(gate.canonical(envelope))
        gate.require(self._bytes + count < gate.MAX_JSON - 4096, "RECORDER_LIMIT", "event bundle exceeds JSON budget", "BLOCKED")
        self._bytes += count
        self._events.append(envelope)
        self._head = gate.digest(envelope)
        self._ended = kind == "end"
        return _copy(envelope)

    def finish(self):
        gate.require(not self._finished, "RECORDER_CLOSED", "bundle has already been finished", "BLOCKED")
        gate.require(len(self._events) >= 2 and self._ended, "RECORDER_UNCLOSED", "start and end are required before sealing", "BLOCKED")
        seal_body = {"kind": "seal", "run_id": self._policy["run_id"],
                     "challenge": self._policy["challenge"], "policy_sha256": gate.digest(self._policy),
                     "count": len(self._events), "head": self._head, "closed": True}
        bundle = {"schema": gate.VERSION, "run_id": self._policy["run_id"],
                  "challenge": self._policy["challenge"], "policy_sha256": gate.digest(self._policy),
                  "events": self.events,
                  "seal": {"body": seal_body, "mac": gate._mac(self._keys["collector"], "collector", seal_body)}}
        gate.require(len(gate.canonical(bundle)) <= gate.MAX_JSON, "RECORDER_LIMIT", "sealed bundle too large", "BLOCKED")
        self._finished = True
        return bundle


def pinned_grant(policy, call, *, now_ns=None):
    """Reference operator authority for an exact, preselected demonstration call.

    This checks a local operator-pinned plan. It is not an interactive user
    confirmation flow and does not accept an agent assertion of permission.
    """
    now = time.time_ns() if now_ns is None else now_ns
    gate.require(type(call) is dict and type(policy.get("required_calls")) is list,
                 "AUTHORITY_SCOPE", "expected pinned call", "BLOCKED")
    matches = [candidate for candidate in policy["required_calls"]
               if gate.canonical(candidate) == gate.canonical(call)]
    gate.require(len(matches) == 1, "AUTHORITY_SCOPE", "authority refuses an operation outside its exact pinned plan")
    gate.require(gate.integer(now) and now <= policy["valid_until_ns"], "AUTHORITY_EXPIRED", "authority plan expired")
    return {"grant_id": "grant-" + secrets.token_hex(16), "call_id": call["call_id"],
            "tool": call["tool"], "args_sha256": gate.digest(call["args"]),
            "not_before_ns": now, "expires_ns": policy["valid_until_ns"]}


# Fixed audited executors. Neither source nor command line is taken from an
# imported trace. The writer receives no keys, policy signing API, or replay state.
WRITER_SOURCE = r'''
import json, os, sys
p = json.loads(sys.stdin.read())
root = os.open(p["root"], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
try:
    fd = os.open("result.txt", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=root)
    with os.fdopen(fd, "wb") as out:
        data = p["text"].encode("utf-8")
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    os.fsync(root)
finally:
    os.close(root)
print(json.dumps({"path": "result.txt", "bytes_written": len(data), "pid": os.getpid(), "isolated": bool(sys.flags.isolated)}))
'''

VERIFIER_SOURCE = r'''
import hashlib, json, os, pathlib, sys, types
source = pathlib.Path(sys.argv[1])
module = types.ModuleType("_demo_independent_fs")
module.__file__ = str(source)
exec(compile(source.read_bytes(), str(source), "exec"), module.__dict__)
p = json.loads(sys.stdin.read())
observed = module.snapshot_file(p["root"], p["path"])
data = module.read_verified(p["root"], observed)
ok = hashlib.sha256(data).hexdigest() == p["expected_sha256"] and len(data) == p["expected_size"]
print(json.dumps({"verified": ok, "artifact": observed, "pid": os.getpid(), "isolated": bool(sys.flags.isolated), "checked_size": len(data)}))
raise SystemExit(0 if ok else 1)
'''


def _private_json(path, value):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(gate.canonical(value) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def _child(command, cwd, *, payload=None, timeout=15):
    """Run a fixed trusted executable with no inherited secret environment/fds."""
    start = time.monotonic_ns()
    completed = subprocess.run(command, input=None if payload is None else gate.canonical(payload),
                               stdin=subprocess.DEVNULL if payload is None else None,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd,
                               env={"PATH": os.defpath, "LANG": "C", "LC_ALL": "C"},
                               close_fds=True, timeout=timeout, check=False)
    record = {"argv": [str(x) for x in command], "returncode": completed.returncode,
              "stdout": completed.stdout.decode("utf-8", "replace"),
              "stderr": completed.stderr.decode("utf-8", "replace"),
              "elapsed_ns": time.monotonic_ns() - start, "timeout_seconds": timeout}
    return record


def _successful_output(run, label):
    gate.require(run["returncode"] == 0, "DEMO_PROCESS_FAILED", label + " exited unsuccessfully", "BLOCKED")
    try:
        output = gate.loads(run["stdout"])
    except gate.EvidenceError as exc:
        raise gate.EvidenceError("DEMO_PROCESS_OUTPUT", label + " returned invalid JSON", "BLOCKED") from exc
    gate.require(type(output) is dict, "DEMO_PROCESS_OUTPUT", label + " output must be an object", "BLOCKED")
    return output


def run_gate_cli(demo, action="verify"):
    command = [sys.executable, "-I", "-B", str(Path(__file__).absolute().parent / "evidence_gate.py"), action,
               "--contracts", str(demo["paths"]["contracts"]), "--policy", str(demo["paths"]["policy"]),
               "--bundle", str(demo["paths"]["bundle"]), "--keys", str(demo["paths"]["keys"]),
               "--root", str(demo["root"])]
    if action == "consume":
        command += ["--state-dir", str(demo["state_dir"])]
    return _child(command, str(demo["trust_dir"]))


def run_demo(workdir):
    """Execute a fresh real local run, returning a valid unconsumed test fixture.

    workdir must be absent or empty. Keys are freshly random, kept only in this
    caller-controlled directory and return value. Never package its trust/keys.json
    file as evidence. Use public_evidence() for a key-free export.
    """
    base = Path(workdir).absolute()
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    gate.require(not any(base.iterdir()), "DEMO_DIRECTORY_NOT_EMPTY", "use an empty dedicated work directory", "BLOCKED")
    root, trust = base / "artifacts", base / "trust"
    root.mkdir(mode=0o700)
    trust.mkdir(mode=0o700)
    state = trust / "replay"
    state.mkdir(mode=0o700)
    keys = {role: secrets.token_bytes(32) for role in ("collector", "authority", "verifier")}
    expected = SAMPLE_CONTENT.encode("utf-8")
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
    plan = [{"call_id": "write-1", "tool": "write_artifact", "args": {"path": SAMPLE_PATH, "text": SAMPLE_CONTENT}},
            {"call_id": "verify-1", "tool": "verify_file", "args": {"path": SAMPLE_PATH}}]
    policy = {"schema": gate.POLICY_VERSION, "run_id": "demo-" + secrets.token_hex(16),
              "challenge": secrets.token_hex(32), "contracts_sha256": gate.digest(contracts),
              "root": gate.fs.root_identity(root), "claim_scope": "declared-artifacts",
              "required_calls": plan, "allowed_write_paths": [SAMPLE_PATH],
              "artifacts": {SAMPLE_PATH: {"sha256": hashlib.sha256(expected).hexdigest(), "size": len(expected)}},
              "valid_until_ns": time.time_ns() + 60 * 60 * 1_000_000_000}
    gate.validate_policy(contracts, policy, keys, root, time.time_ns())
    paths = {"contracts": trust / "contracts.json", "policy": trust / "policy.json",
             "keys": trust / "keys.json", "bundle": base / "evidence.bundle.json"}
    _private_json(paths["contracts"], contracts)
    _private_json(paths["policy"], policy)
    _private_json(paths["keys"], {role: key.hex() for role, key in keys.items()})
    recorder = Recorder(policy, keys)
    recorder.append("start", {"policy_sha256": gate.digest(policy), "contracts_sha256": gate.digest(contracts),
                              "root": policy["root"], "baseline": gate.fs.snapshot_tree(root), "collection": "broker-observed"})
    grant = pinned_grant(policy, plan[0])
    recorder.append("grant", grant)
    recorder.append("dispatch", {"call": plan[0], "grant_id": grant["grant_id"], "time_ns": time.time_ns()})
    writer = _child([sys.executable, "-I", "-B", "-c", WRITER_SOURCE], str(trust),
                    payload={"root": str(root), "text": plan[0]["args"]["text"]})
    writer_output = _successful_output(writer, "writer")
    written = gate.fs.snapshot_file(root, SAMPLE_PATH)
    gate.require(writer_output.get("path") == SAMPLE_PATH and writer_output.get("bytes_written") == len(expected),
                 "DEMO_WRITER_OUTPUT", "writer output does not match pinned call", "BLOCKED")
    recorder.append("result", {"call_id": plan[0]["call_id"],
                               "result": {"status": "ok", "output": {"path": SAMPLE_PATH, "bytes_written": writer_output["bytes_written"]},
                                          "touched_paths": [SAMPLE_PATH]}, "artifacts": [written]})
    recorder.append("dispatch", {"call": plan[1], "grant_id": None, "time_ns": time.time_ns()})
    predicate = policy["artifacts"][SAMPLE_PATH]
    verifier = _child([sys.executable, "-I", "-B", "-c", VERIFIER_SOURCE,
                       str(Path(__file__).absolute().parent / "evidence_fs.py")], str(trust),
                      payload={"root": str(root), "path": SAMPLE_PATH,
                               "expected_sha256": predicate["sha256"], "expected_size": predicate["size"]})
    verifier_output = _successful_output(verifier, "independent verifier")
    gate.require(verifier_output.get("verified") is True, "DEMO_PREDICATE_FAILED", "independent measured predicate failed")
    recorder.append("result", {"call_id": plan[1]["call_id"],
                               "result": {"status": "ok", "output": {"verified": True}, "touched_paths": []}, "artifacts": []})
    recorder.append("verify", {"write_call_id": plan[0]["call_id"], "verifier_call_id": plan[1]["call_id"],
                               "checks": [{"kind": "sha256-equals", "artifact": verifier_output["artifact"], "ok": True}]})
    recorder.append("claim", {"completed": True, "call_ids": [p["call_id"] for p in plan], "artifact_paths": [SAMPLE_PATH]})
    recorder.append("end", {"call_ids": [p["call_id"] for p in plan], "result_ids": [p["call_id"] for p in plan],
                            "final_tree": gate.fs.snapshot_tree(root), "pending": 0, "dropped": 0})
    bundle = recorder.finish()
    _private_json(paths["bundle"], bundle)
    report = gate.verify_bundle(contracts, policy, bundle, keys, root)
    gate.require(report["accepted"], "DEMO_VERIFICATION_FAILED", json.dumps(report), "BLOCKED")
    demo = {"workdir": base, "root": root, "trust_dir": trust, "state_dir": state,
            "keys": keys, "contracts": contracts, "policy": policy, "bundle": bundle, "report": report,
            "paths": paths, "runtime": {"writer": writer, "independent_verifier": verifier},
            "authorization_mode": "operator-pinned demonstration policy; no interactive human approval asserted"}
    demo["runtime"]["gate_cli_verify"] = run_gate_cli(demo)
    cli_report = _successful_output(demo["runtime"]["gate_cli_verify"], "gate CLI")
    gate.require(cli_report.get("accepted") is True, "DEMO_CLI_REJECTED", "CLI did not verify actual evidence", "BLOCKED")
    return demo


def public_evidence(demo):
    """Key-free export; protected live replay state and secret keys are omitted."""
    return {"schema": "contract-gate/demo-evidence/v1", "contracts": _copy(demo["contracts"]),
            "policy": _copy(demo["policy"]), "bundle": _copy(demo["bundle"]),
            "report": _copy(demo["report"]), "runtime": _copy(demo["runtime"]),
            "authorization_mode": demo["authorization_mode"],
            "key_material_included": False,
            "reproduction": "Rerun trusted-evidence/demo.py to generate fresh private keys, root identities, and evidence.",
            "limitations": list(gate.LIMITATIONS) + [
                "Reference harness holds all distinct role keys; separate signing services are NOT YET ACCEPTED.",
                "Child processes have isolated Python startup and a minimal environment, not hostile same-UID isolation."]}
