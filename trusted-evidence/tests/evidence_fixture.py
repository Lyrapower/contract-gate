"""Independent, ephemeral producer fixtures for defensive verifier tests.

Only disposable local files are written. Keys are public test constants and have
no production authority. No external tools or real authorization services run.
"""
import copy
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
import time
import types

REPO = Path(__file__).resolve().parents[2]
SOURCE = Path(os.environ.get("CG_EVIDENCE_SOURCE", str(REPO / "evidence_gate.py")))
gate = types.ModuleType("evidence_gate_under_test")
gate.__file__ = str(SOURCE)
exec(compile(SOURCE.read_bytes(), str(SOURCE), "exec"), gate.__dict__)

ROLES = {"start": "collector", "grant": "authority", "dispatch": "collector",
         "result": "collector", "verify": "verifier", "claim": "collector", "end": "collector"}
KEYS = {"collector": b"C" * 32, "authority": b"A" * 32, "verifier": b"V" * 32}
CONTENT = b"Verified local artifact.\n"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def tag(key, role, body):
    return hmac.new(key, b"contract-gate/evidence/v1\x00" + role.encode("ascii") + b"\x00"
                    + canonical(body), hashlib.sha256).hexdigest()


def rechain(bundle, keys=KEYS):
    """Represent a trusted producer authoring malformed semantics, not tag forgery."""
    previous = "0" * 64
    for seq, envelope in enumerate(bundle["events"]):
        body = envelope["body"]
        body["seq"], body["previous"] = seq, previous
        role = ROLES.get(body["kind"], "collector")
        envelope["mac"] = tag(keys[role], role, body)
        previous = digest(envelope)
    seal = bundle["seal"]["body"]
    seal["count"], seal["head"] = len(bundle["events"]), previous
    bundle["seal"]["mac"] = tag(keys["collector"], "collector", seal)


class Fixture:
    def __init__(self, side_effect="local_write", requires_confirmation=True):
        self.temp = tempfile.TemporaryDirectory(prefix="evidence-security-")
        self.base = Path(self.temp.name)
        self.root = self.base / "artifacts"
        self.state = self.base / "state"
        self.trust = self.base / "trust"
        for p in (self.root, self.state, self.trust):
            p.mkdir(mode=0o700)
        (self.root / "input.txt").write_bytes(b"unchanged input\n")
        self.now = time.time_ns()
        self.keys = dict(KEYS)
        self.contracts = {"tools": {
            "write": {"side_effect": side_effect, "idempotent": True,
                "requires_confirmation": requires_confirmation,
                "input_schema": {"type": "object", "required": ["path"],
                                 "properties": {"path": {"type": "string"}}, "additionalProperties": False},
                "output_schema": {"type": "object", "required": ["path"],
                                  "properties": {"path": {"type": "string"}}, "additionalProperties": False},
                "verify_with": ["inspect"]},
            "inspect": {"side_effect": "none", "idempotent": True,
                "input_schema": {"type": "object", "required": ["path"],
                                 "properties": {"path": {"type": "string"}}, "additionalProperties": False},
                "output_schema": {"type": "object", "required": ["valid"],
                                  "properties": {"valid": {"type": "boolean", "enum": [True]}},
                                  "additionalProperties": False},
                "verify_target_field": "path"}}}
        plan = [{"call_id": "write-1", "tool": "write", "args": {"path": "output.txt"}},
                {"call_id": "inspect-1", "tool": "inspect", "args": {"path": "output.txt"}}]
        self.policy = {"schema": "contract-gate/policy/v1", "run_id": "test-run",
            "challenge": "a" * 64, "contracts_sha256": digest(self.contracts),
            "root": gate.fs.root_identity(self.root), "claim_scope": "declared-artifacts",
            "required_calls": plan,
            "artifacts": {"output.txt": {"sha256": hashlib.sha256(CONTENT).hexdigest(), "size": len(CONTENT)}},
            "allowed_write_paths": ["output.txt"], "valid_until_ns": self.now + 600_000_000_000}
        baseline = gate.fs.snapshot_tree(self.root)
        (self.root / "output.txt").write_bytes(CONTENT)
        measured = gate.fs.snapshot_file(self.root, "output.txt")
        # Actual independent filesystem read, rather than a claimed success field.
        if gate.fs.read_verified(self.root, measured) != CONTENT:
            raise RuntimeError("independent fixture read did not match expected bytes")
        final = gate.fs.snapshot_tree(self.root)
        pd = digest(self.policy)
        payloads = [
            ("start", {"policy_sha256": pd, "contracts_sha256": digest(self.contracts),
                       "root": self.policy["root"], "baseline": baseline, "collection": "broker-observed"}),
            ("grant", {"grant_id": "grant-1", "call_id": "write-1", "tool": "write",
                       "args_sha256": digest(plan[0]["args"]), "not_before_ns": self.now - 1000,
                       "expires_ns": self.now + 1_000_000_000}),
            ("dispatch", {"call": plan[0], "grant_id": "grant-1", "time_ns": self.now - 100}),
            ("result", {"call_id": "write-1", "result": {"status": "ok", "output": {"path": "output.txt"},
                        "touched_paths": ["output.txt"]}, "artifacts": [measured]}),
            ("dispatch", {"call": plan[1], "grant_id": None, "time_ns": self.now - 50}),
            ("result", {"call_id": "inspect-1", "result": {"status": "ok", "output": {"valid": True},
                        "touched_paths": []}, "artifacts": []}),
            ("verify", {"write_call_id": "write-1", "verifier_call_id": "inspect-1",
                        "checks": [{"kind": "sha256-equals", "artifact": measured, "ok": True}]}),
            ("claim", {"completed": True, "call_ids": [p["call_id"] for p in plan], "artifact_paths": ["output.txt"]}),
            ("end", {"call_ids": [p["call_id"] for p in plan], "result_ids": [p["call_id"] for p in plan],
                     "final_tree": final, "pending": 0, "dropped": 0}),
        ]
        if not requires_confirmation and side_effect not in ("external_write", "irreversible"):
            payloads.pop(1)
            payloads[1][1]["grant_id"] = None
        self.bundle = {"schema": "contract-gate/evidence/v1", "run_id": self.policy["run_id"],
                       "challenge": self.policy["challenge"], "policy_sha256": pd, "events": [],
                       "seal": {"body": {"kind": "seal", "run_id": self.policy["run_id"],
                                 "challenge": self.policy["challenge"], "policy_sha256": pd,
                                 "count": 0, "head": "0" * 64, "closed": True}, "mac": ""}}
        for kind, payload in payloads:
            self.bundle["events"].append({"body": {"seq": 0, "previous": "", "run_id": self.policy["run_id"],
                "challenge": self.policy["challenge"], "kind": kind, "source": ROLES[kind],
                "payload": copy.deepcopy(payload)}, "mac": ""})
        rechain(self.bundle, self.keys)

    def close(self):
        self.temp.cleanup()

    def payload(self, kind, occurrence=0):
        return [e["body"]["payload"] for e in self.bundle["events"] if e["body"]["kind"] == kind][occurrence]

    def envelope(self, kind, occurrence=0):
        return [e for e in self.bundle["events"] if e["body"]["kind"] == kind][occurrence]

    def resign(self):
        rechain(self.bundle, self.keys)

    def rebind_policy(self):
        self.policy["contracts_sha256"] = digest(self.contracts)
        pd = digest(self.policy)
        self.bundle["policy_sha256"] = pd
        self.payload("start")["policy_sha256"] = pd
        self.payload("start")["contracts_sha256"] = digest(self.contracts)
        self.bundle["seal"]["body"]["policy_sha256"] = pd
        self.resign()

    def verify(self, **kwargs):
        return gate.verify_bundle(self.contracts, self.policy, self.bundle, self.keys, self.root,
                                  now_ns=kwargs.pop("now_ns", self.now), **kwargs)

    def consume(self, **kwargs):
        return gate.consume_bundle(self.contracts, self.policy, self.bundle, self.keys, self.root,
                                   self.state, now_ns=kwargs.pop("now_ns", self.now), **kwargs)
