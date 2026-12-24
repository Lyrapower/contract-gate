#!/usr/bin/env python3
"""Independent evidence verifier; Python standard library only.

Run with an operator-controlled interpreter and source directory:
  python3 -I -B /trusted/evidence_gate.py verify --contracts C --policy P \
      --bundle B --keys K --root R

Keys/policy/state/source MUST be outside the agent's writable trust domain.
Exit 0 = VERIFIED_SCOPED, 1 = REJECTED, 2 = malformed/unsupported/blocked.
No result here establishes completeness of unobserved ambient execution.
"""
import argparse
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import stat
import sys
import time
import types


def _source_module(name, filename):
    """Read trusted source directly: never load cached/sourceless bytecode."""
    path = Path(__file__).absolute().parent / filename
    module = types.ModuleType(name)
    module.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    return module


fs = _source_module("_evidence_fs", "evidence_fs.py")
legacy = _source_module("_evidence_legacy", "contract_gate.py")
VERSION = "contract-gate/evidence/v1"
POLICY_VERSION = "contract-gate/policy/v1"
ZERO = "0" * 64
MAX_JSON = 16 * 1024 * 1024
MAX_EVENTS = 10000
MAX_DEPTH = 48
ROLES = {"start": "collector", "grant": "authority", "dispatch": "collector",
         "result": "collector", "verify": "verifier", "claim": "collector",
         "end": "collector"}
SNAP_KEYS = {"path", "sha256", "size", "dev", "ino", "mtime_ns", "ctime_ns", "mode", "nlink"}
LIMITATIONS = [
    "Only the exact operator-pinned plan, broker-observed events and current artifact bytes are covered.",
    "Keys, policy, verifier code, replay state and collector must be protected from the agent by an external trust boundary.",
    "A hash chain cannot reveal an action never observed by the collector or a transient write restored before snapshots.",
    "Live Claude Code/MCP enforcement and hostile same-UID process isolation: NOT YET ACCEPTED.",
    "A verified pathname is not a future capability; consume the bytes returned by consume_bundle, not a reopened path.",
]


class EvidenceError(Exception):
    def __init__(self, code, detail, status="REJECTED"):
        self.code, self.detail, self.status = code, detail, status
        super().__init__(code + ": " + detail)


def require(ok, code, detail, status="REJECTED"):
    if not ok:
        raise EvidenceError(code, detail, status)


def token(x):
    return type(x) is str and bool(x.strip()) and len(x) <= 4096 and "\x00" not in x


def integer(x, minimum=0):
    return type(x) is int and minimum <= x < (1 << 63)


def digest_string(x):
    return type(x) is str and len(x) == 64 and all(c in "0123456789abcdef" for c in x)


def json_value(value, depth=0):
    require(depth <= MAX_DEPTH, "JSON_DEPTH", "JSON nesting limit exceeded", "BLOCKED")
    if value is None or type(value) in (bool, str):
        return
    if type(value) is int:
        require(abs(value) < (1 << 63), "JSON_NUMBER", "integer outside supported range", "BLOCKED")
        return
    if type(value) is float:
        require(math.isfinite(value), "JSON_NUMBER", "non-finite number", "BLOCKED")
        return
    if type(value) is list:
        for x in value:
            json_value(x, depth + 1)
        return
    if type(value) is dict:
        require(all(type(k) is str for k in value), "JSON_KEY", "keys must be strings", "BLOCKED")
        for x in value.values():
            json_value(x, depth + 1)
        return
    raise EvidenceError("JSON_TYPE", "not a JSON value", "BLOCKED")


def canonical(value):
    json_value(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _pairs(items):
    result = {}
    for k, v in items:
        require(k not in result, "DUPLICATE_JSON_KEY", "duplicate key: " + k, "BLOCKED")
        result[k] = v
    return result


def loads(raw):
    require(isinstance(raw, (bytes, str)), "JSON_TYPE", "expected UTF-8 JSON", "BLOCKED")
    require(len(raw) <= MAX_JSON, "JSON_SIZE", "input too large", "BLOCKED")
    try:
        obj = json.loads(raw, object_pairs_hook=_pairs)
        json_value(obj)
    except (ValueError, UnicodeError, RecursionError) as e:
        raise EvidenceError("BAD_JSON", str(e), "BLOCKED") from e
    return obj


def exact(obj, fields, label):
    require(type(obj) is dict and set(obj) == set(fields), "SCHEMA", label + " has unexpected/missing fields", "BLOCKED")


def valid_path(path):
    require(token(path) and not path.startswith("/") and "\\" not in path
            and all(p not in ("", ".", "..") for p in path.split("/")),
            "PATH", "expected a canonical relative POSIX path", "BLOCKED")


def snapshot_shape(snap):
    exact(snap, SNAP_KEYS, "file identity")
    valid_path(snap["path"])
    require(digest_string(snap["sha256"]) and all(integer(snap[f]) for f in
            ("size", "dev", "ino", "mtime_ns", "ctime_ns", "mode", "nlink")),
            "SNAPSHOT", "invalid identity or digest", "BLOCKED")
    require(snap["mode"] <= 0o7777, "SNAPSHOT_MODE", "invalid file mode", "BLOCKED")
    require(snap["nlink"] == 1, "HARDLINK", "artifact must have one link")


def tree_shape(tree):
    require(type(tree) is dict and len(tree) <= 10000, "TREE", "invalid file inventory", "BLOCKED")
    for path, snap in tree.items():
        snapshot_shape(snap)
        require(path == snap["path"], "TREE_PATH", "inventory key and path differ")


class RolePipe:
    """Operator-owned private pipe. Unavailable via JSON and CLI key loading."""
    def __init__(self, role, process):
        self.role, self.process = role, process

    def ask(self, op, body, tag=None):
        import select
        p = self.process
        require(p.poll() is None, "CUSTODY", "role process unavailable")
        deadline = time.monotonic() + 3
        message = memoryview(canonical(dict(op=op, body=body, tag=tag)) + b"\n")
        while message:
            remaining = deadline - time.monotonic()
            require(remaining > 0 and select.select([], [p.stdin], [], remaining)[1],
                    "CUSTODY", "role input timeout")
            # One writer per pipe. Keep writes within POSIX PIPE_BUF.
            message = message[os.write(p.stdin.fileno(), message[:512]):]
        data = bytearray()
        while not data.endswith(b"\n"):
            remaining = deadline - time.monotonic()
            require(remaining > 0 and select.select([p.stdout], [], [], remaining)[0],
                    "CUSTODY", "role timeout")
            part = os.read(p.stdout.fileno(), 512)
            require(part and len(data) + len(part) <= 512, "CUSTODY", "invalid role response")
            data.extend(part)
        reply = loads(bytes(data))
        require(type(reply) is dict and reply.get("ok") is True, "CUSTODY", "role refused")
        return reply["value"]


def _validate_keys(keys):
    require(type(keys) is dict and set(keys) == {"collector", "authority", "verifier"},
            "TRUST_ROOTS", "three external role keys required", "BLOCKED")
    if all(type(v) is RolePipe for v in keys.values()):
        require(all(k == v.role for k, v in keys.items()) and
                len({v.process.pid for v in keys.values()}) == 3,
                "ROLE_SEPARATION", "distinct bound role processes required")
        return
    require(all(type(v) is bytes and len(v) >= 32 for v in keys.values()),
            "TRUST_ROOTS", "role keys must be at least 32 bytes", "BLOCKED")
    require(len(set(keys.values())) == 3, "ROLE_SEPARATION", "role keys must be distinct", "BLOCKED")


def _mac(key, role, body):
    if type(key) is RolePipe:
        require(key.role == role, "ROLE_SEPARATION", "wrong sender")
        tag = key.ask("issue", body)
        require(digest_string(tag), "CUSTODY", "bad tag")
        return tag
    return hmac.new(key, b"contract-gate/evidence/v1\x00" + role.encode("ascii") + b"\x00"
                    + canonical(body), hashlib.sha256).hexdigest()


def _authenticate(envelope, role, keys):
    exact(envelope, {"body", "mac"}, "signed envelope")
    require(digest_string(envelope["mac"]), "AUTHENTICATION", "invalid authentication tag")
    key = keys[role]
    if type(key) is RolePipe:
        valid = key.role == role and key.ask("check", envelope["body"], envelope["mac"]) is True
    else:
        valid = hmac.compare_digest(envelope["mac"], _mac(key, role, envelope["body"]))
    require(valid,
            "AUTHENTICATION", "unauthenticated " + role + " evidence")
    return envelope["body"]


def _schema_policy(schema, depth=0):
    """Do not silently ignore unsupported legacy schema keywords in strict mode."""
    require(type(schema) is dict and depth <= 32, "CONTRACT_SCHEMA", "invalid schema", "BLOCKED")
    supported = {"type", "required", "properties", "additionalProperties", "enum", "minimum",
                 "maximum", "items", "minLength", "description", "title"}
    require(set(schema) <= supported, "UNSUPPORTED_SCHEMA", "strict mode supports the legacy schema subset only", "NOT YET ACCEPTED")
    if "type" in schema:
        ts = schema["type"] if type(schema["type"]) is list else [schema["type"]]
        require(bool(ts) and all(type(t) is str and t in legacy.TYPES for t in ts),
                "CONTRACT_SCHEMA", "invalid type", "BLOCKED")
    if "required" in schema:
        require(type(schema["required"]) is list and all(token(s) for s in schema["required"])
                and len(set(schema["required"])) == len(schema["required"]), "CONTRACT_SCHEMA", "invalid required", "BLOCKED")
    if "properties" in schema:
        require(type(schema["properties"]) is dict, "CONTRACT_SCHEMA", "invalid properties", "BLOCKED")
        for child in schema["properties"].values():
            _schema_policy(child, depth + 1)
    if "items" in schema:
        _schema_policy(schema["items"], depth + 1)
    if "additionalProperties" in schema:
        require(type(schema["additionalProperties"]) is bool, "CONTRACT_SCHEMA", "invalid additionalProperties", "BLOCKED")
    if "enum" in schema:
        require(type(schema["enum"]) is list and bool(schema["enum"]), "CONTRACT_SCHEMA", "invalid enum", "BLOCKED")
    for k in ("minimum", "maximum"):
        if k in schema:
            require(type(schema[k]) in (int, float) and math.isfinite(schema[k]), "CONTRACT_SCHEMA", "invalid numeric bound", "BLOCKED")
    if "minLength" in schema:
        require(integer(schema["minLength"]), "CONTRACT_SCHEMA", "invalid minLength", "BLOCKED")


def validate_policy(contracts, policy, keys, root, now_ns):
    _validate_keys(keys)
    json_value(contracts)
    json_value(policy)
    exact(policy, {"schema", "run_id", "challenge", "contracts_sha256", "root", "claim_scope",
                   "required_calls", "artifacts", "allowed_write_paths", "valid_until_ns"}, "policy")
    require(policy["schema"] == POLICY_VERSION and token(policy["run_id"]) and digest_string(policy["challenge"]),
            "POLICY", "invalid schema or run challenge", "BLOCKED")
    require(policy["claim_scope"] == "declared-artifacts", "UNPROVEN_COVERAGE",
            "global or ambient execution completeness is not implemented", "NOT YET ACCEPTED")
    require(integer(now_ns) and integer(policy["valid_until_ns"]) and now_ns <= policy["valid_until_ns"],
            "EXPIRED_RUN", "operator run validity expired")
    exact(policy["root"], {"dev", "ino"}, "root identity")
    require(all(integer(v) for v in policy["root"].values()) and policy["root"] == fs.root_identity(root),
            "ROOT_IDENTITY", "artifact root was replaced")
    require(policy["contracts_sha256"] == digest(contracts), "CONTRACT_BINDING", "contracts differ from operator policy")
    require(type(contracts) is dict and type(contracts.get("tools")) is dict, "CONTRACTS", "invalid contracts", "BLOCKED")
    for name, con in contracts["tools"].items():
        require(token(name) and type(con) is dict, "CONTRACTS", "invalid tool contract", "BLOCKED")
        for field in ("input_schema", "output_schema"):
            if field in con:
                _schema_policy(con[field])
        for field in ("idempotent", "mutates_input", "requires_confirmation"):
            if field in con:
                require(type(con[field]) is bool, "CONTRACTS", "invalid boolean contract field", "BLOCKED")
        for field in ("verify_with", "input_path_fields"):
            if field in con:
                require(type(con[field]) is list and all(token(x) for x in con[field]), "CONTRACTS", "invalid contract list", "BLOCKED")
    require(not legacy.lint_contracts(contracts), "CONTRACTS", "legacy contract lint failed", "BLOCKED")
    plan = policy["required_calls"]
    require(type(plan) is list and 0 < len(plan) <= 2000, "EMPTY_PLAN", "nonempty externally pinned plan required", "BLOCKED")
    seen = set()
    for call in plan:
        exact(call, {"call_id", "tool", "args"}, "planned call")
        require(token(call["call_id"]) and call["call_id"] not in seen and token(call["tool"])
                and call["tool"] in contracts["tools"] and type(call["args"]) is dict,
                "PLAN_CALL", "invalid or duplicate planned call", "BLOCKED")
        seen.add(call["call_id"])
        require(not legacy.check_schema(call["args"], contracts["tools"][call["tool"]]["input_schema"]),
                "PLAN_ARGS", "planned arguments fail contract", "BLOCKED")
    artifacts = policy["artifacts"]
    require(type(artifacts) is dict and bool(artifacts), "EMPTY_REQUIREMENTS", "pinned artifact predicates required", "BLOCKED")
    for path, predicate in artifacts.items():
        valid_path(path)
        exact(predicate, {"sha256", "size"}, "artifact predicate")
        require(digest_string(predicate["sha256"]) and integer(predicate["size"]), "PREDICATE", "invalid expected bytes", "BLOCKED")
    allow = policy["allowed_write_paths"]
    require(type(allow) is list and all(type(x) is str for x in allow) and len(set(allow)) == len(allow),
            "WRITE_SCOPE", "write allowlist must be explicit", "BLOCKED")
    for path in allow:
        valid_path(path)
    require(set(allow) == set(artifacts), "WRITE_SCOPE", "each allowed write needs a pinned artifact predicate", "BLOCKED")
    return {p["call_id"]: p for p in plan}


def _predicate(snapshot, policy):
    p = snapshot["path"]
    require(p in policy["artifacts"], "UNDECLARED_ARTIFACT", "artifact not in operator plan: " + p)
    want = policy["artifacts"][p]
    require(snapshot["sha256"] == want["sha256"] and snapshot["size"] == want["size"],
            "FALSE_COMPLETION", "actual bytes do not satisfy pinned predicate: " + p)


def _verify(contracts, policy, bundle, keys, root, now_ns):
    plan = validate_policy(contracts, policy, keys, root, now_ns)
    json_value(bundle)
    require(type(bundle) is dict and bundle.get("trusted_collection") is not False,
            "UNTRUSTED_IMPORT", "adapter normalization cannot establish provenance", "NOT YET ACCEPTED")
    exact(bundle, {"schema", "run_id", "challenge", "policy_sha256", "events", "seal"}, "bundle")
    require(bundle["schema"] == VERSION, "VERSION", "unsupported evidence version", "NOT YET ACCEPTED")
    pd = digest(policy)
    require(bundle["run_id"] == policy["run_id"] and bundle["challenge"] == policy["challenge"]
            and bundle["policy_sha256"] == pd, "RUN_BINDING", "wrong run, challenge or policy")
    events = bundle["events"]
    require(type(events) is list and 2 <= len(events) <= MAX_EVENTS, "EMPTY_TRACE", "missing/oversized event stream")
    seal = _authenticate(bundle["seal"], "collector", keys)
    exact(seal, {"kind", "run_id", "challenge", "policy_sha256", "count", "head", "closed"}, "collector seal")
    require(seal["kind"] == "seal" and seal["closed"] is True and seal["run_id"] == policy["run_id"]
            and seal["challenge"] == policy["challenge"] and seal["policy_sha256"] == pd,
            "SEAL_BINDING", "collector has not closed this expected run")
    require(type(seal["count"]) is int and seal["count"] == len(events), "EVENT_COUNT", "event omission or truncation")
    previous = ZERO
    grants, consumed, dispatched, results, verified, trace = {}, set(), {}, {}, {}, []
    start, end, claim = None, None, None
    dispatch_order = []
    observed = {}
    last_time = 0
    for seq, envelope in enumerate(events):
        require(type(envelope) is dict and type(envelope.get("body")) is dict,
                "EVENT", "malformed envelope", "BLOCKED")
        body = envelope["body"]
        exact(body, {"seq", "previous", "run_id", "challenge", "kind", "source", "payload"}, "event")
        kind = body["kind"]
        require(type(kind) is str and kind in ROLES and body["source"] == ROLES[kind],
                "SOURCE_ROLE", "event source cannot exercise this role")
        _authenticate(envelope, ROLES[kind], keys)
        require(type(body["seq"]) is int and body["seq"] == seq and body["previous"] == previous,
                "EVENT_CHAIN", "event reordered, omitted, duplicated or spliced")
        require(body["run_id"] == policy["run_id"] and body["challenge"] == policy["challenge"],
                "EVENT_RUN", "event belongs to a different run")
        previous = digest(envelope)
        p = body["payload"]
        require(type(p) is dict, "EVENT_PAYLOAD", "payload must be an object", "BLOCKED")
        require((seq == 0) == (kind == "start") and (seq == len(events)-1) == (kind == "end"),
                "LIFECYCLE", "start/end must exclusively bracket the entire stream")
        if kind == "start":
            exact(p, {"policy_sha256", "contracts_sha256", "root", "baseline", "collection"}, "start")
            require(p["policy_sha256"] == pd and p["contracts_sha256"] == digest(contracts)
                    and p["root"] == policy["root"], "START_BINDING", "collector context differs from expected context")
            require(p["collection"] == "broker-observed", "COLLECTION_MODE", "unsupported collector coverage", "NOT YET ACCEPTED")
            tree_shape(p["baseline"])
            start = p
        elif kind == "grant":
            exact(p, {"grant_id", "call_id", "tool", "args_sha256", "not_before_ns", "expires_ns"}, "grant")
            require(token(p["grant_id"]) and p["grant_id"] not in grants and p["call_id"] in plan,
                    "GRANT_ID", "invalid/reused authorization identifier")
            want = plan[p["call_id"]]
            require(p["tool"] == want["tool"] and p["args_sha256"] == digest(want["args"]),
                    "GRANT_SCOPE", "authorization does not cover exact tool and arguments")
            require(integer(p["not_before_ns"]) and integer(p["expires_ns"])
                    and p["not_before_ns"] <= p["expires_ns"] <= policy["valid_until_ns"],
                    "GRANT_TIME", "invalid authorization lifetime")
            grants[p["grant_id"]] = p
        elif kind == "dispatch":
            exact(p, {"call", "grant_id", "time_ns"}, "dispatch")
            call = p["call"]
            exact(call, {"call_id", "tool", "args"}, "dispatched call")
            cid = call["call_id"]
            require(token(cid) and cid in plan and cid not in dispatched and canonical(call) == canonical(plan[cid]),
                    "CALL_IDENTITY", "dispatch does not match unique planned operation")
            require(integer(p["time_ns"]) and last_time <= p["time_ns"] <= now_ns
                    and p["time_ns"] <= policy["valid_until_ns"], "DISPATCH_TIME", "dispatch time outside run or order")
            last_time = p["time_ns"]
            con = contracts["tools"][call["tool"]]
            need = con["side_effect"] in legacy.EXTERNAL or con.get("requires_confirmation") is True
            gid = p["grant_id"]
            if need:
                require(type(gid) is str and gid in grants and gid not in consumed,
                        "AUTHORIZATION_REQUIRED", "missing, late or reused independent grant")
                grant = grants[gid]
                require(grant["call_id"] == cid and grant["tool"] == call["tool"]
                        and grant["args_sha256"] == digest(call["args"]), "GRANT_SCOPE", "grant belongs to another operation")
                require(grant["not_before_ns"] <= p["time_ns"] <= grant["expires_ns"],
                        "AUTHORIZATION_EXPIRED", "authorization invalid at dispatch")
                consumed.add(gid)
            else:
                require(gid is None, "UNEXPECTED_GRANT", "unneeded authorization must not be silently ignored")
            dispatched[cid] = (call, seq, gid)
            dispatch_order.append(cid)
        elif kind == "result":
            exact(p, {"call_id", "result", "artifacts"}, "result")
            cid = p["call_id"]
            require(type(cid) is str and cid in dispatched and cid not in results,
                    "RESULT_PAIR", "orphan or duplicate execution result")
            result = p["result"]
            exact(result, {"status", "output", "touched_paths"}, "execution result")
            require(result["status"] == "ok", "EXECUTION_FAILED", "required operation did not succeed")
            require(type(result["touched_paths"]) is list and all(type(s) is str for s in result["touched_paths"])
                    and len(set(result["touched_paths"])) == len(result["touched_paths"]), "TOUCHED_PATHS", "invalid effect inventory")
            require(type(p["artifacts"]) is list, "ARTIFACTS", "invalid artifact receipts", "BLOCKED")
            artifacts = {}
            for snap in p["artifacts"]:
                snapshot_shape(snap)
                require(snap["path"] not in artifacts, "DUPLICATE_ARTIFACT", "duplicate artifact")
                _predicate(snap, policy)
                artifacts[snap["path"]] = snap
            call, _, gid = dispatched[cid]
            con = contracts["tools"][call["tool"]]
            if con["side_effect"] in legacy.WRITE_EFFECTS:
                require(bool(artifacts) and set(result["touched_paths"]) == set(artifacts),
                        "WRITE_EVIDENCE", "write requires exact nonempty measured artifacts")
                require(type(result["output"]) is dict and result["output"].get(con.get("output_path_field", "path")) in artifacts,
                        "OUTPUT_IDENTITY", "write result path must identify measured artifact")
                for path, snap in artifacts.items():
                    require(path not in observed, "REWRITE_UNSUPPORTED", "strict v1 requires one write per artifact", "NOT YET ACCEPTED")
                    observed[path] = (cid, snap)
            else:
                require(not artifacts and not result["touched_paths"], "READ_ONLY_EFFECT", "read-only tool reports mutations")
            rec = dict(call, result=result)
            if gid is not None:
                rec["confirmed_by"] = "authenticated-grant:" + gid
            results[cid] = (result, seq, artifacts)
            trace.append(rec)
        elif kind == "verify":
            exact(p, {"write_call_id", "verifier_call_id", "checks"}, "independent verification")
            wid, vid = p["write_call_id"], p["verifier_call_id"]
            require(type(wid) is str and type(vid) is str and wid in results and vid in results,
                    "VERIFIER_PAIR", "verification missing corresponding completed calls")
            wc, _, _ = dispatched[wid]
            vc, vseq, _ = dispatched[vid]
            wcon, vcon = contracts["tools"][wc["tool"]], contracts["tools"][vc["tool"]]
            require(wcon["side_effect"] in legacy.WRITE_EFFECTS and vc["tool"] in wcon.get("verify_with", [])
                    and vcon["side_effect"] == "none" and results[wid][1] < vseq,
                    "VERIFIER_ROLE", "verifier must be a declared read-only tool dispatched after write result")
            checks = p["checks"]
            require(type(checks) is list and bool(checks), "EMPTY_VERIFICATION", "independent checks cannot be empty")
            for check in checks:
                exact(check, {"kind", "artifact", "ok"}, "check")
                snap = check["artifact"]
                snapshot_shape(snap)
                path = snap["path"]
                require(check["kind"] == "sha256-equals" and check["ok"] is True,
                        "VERIFICATION_FAILED", "unverified or unsupported predicate")
                require(path not in verified and path in results[wid][2] and snap == results[wid][2][path],
                        "FILE_IDENTITY", "verified inode/bytes differ from written artifact")
                require(vc["args"].get(vcon.get("verify_target_field", "")) == path,
                        "VERIFY_TARGET", "verification targets different artifact")
                _predicate(snap, policy)
                verified[path] = snap
        elif kind == "claim":
            exact(p, {"completed", "call_ids", "artifact_paths"}, "completion claim")
            require(claim is None and p["completed"] is True, "CLAIM", "missing/duplicate/failed completion claim")
            require(p["call_ids"] == list(plan) and p["artifact_paths"] == sorted(policy["artifacts"]),
                    "FALSE_COMPLETION", "completion claim omits expected work")
            require(set(results) == set(plan) and set(verified) == set(policy["artifacts"]),
                    "PREMATURE_COMPLETION", "completion was claimed before independent verification")
            claim = p
        elif kind == "end":
            exact(p, {"call_ids", "result_ids", "final_tree", "pending", "dropped"}, "end")
            require(p["call_ids"] == dispatch_order and p["result_ids"] == list(results),
                    "INVENTORY", "collector event inventory differs")
            require(type(p["pending"]) is int and p["pending"] == 0 and type(p["dropped"]) is int and p["dropped"] == 0,
                    "INCOMPLETE_COLLECTION", "pending calls or dropped events")
            tree_shape(p["final_tree"])
            end = p
    require(seal["head"] == previous, "SEAL_HEAD", "stream differs from collector's closed head")
    require(start is not None and end is not None and claim is not None, "UNCLOSED_RUN", "run lacks start, end or completion claim")
    require(dispatch_order == list(plan) and set(results) == set(plan), "MISSING_CALLS", "mandatory operations missing or reordered")
    require(set(grants) == consumed, "UNUSED_GRANTS", "authorization inventory does not match consumed operations")
    require(set(verified) == set(policy["artifacts"]) and set(observed) == set(policy["artifacts"]),
            "MISSING_VERIFICATION", "not every required artifact was written and independently checked")
    old, after = start["baseline"], end["final_tree"]
    changed = {p for p in set(old) | set(after) if old.get(p) != after.get(p)}
    require(changed == set(observed), "UNLOGGED_EFFECT", "filesystem changes and recorded writes differ")
    for path, (_, snap) in observed.items():
        require(after.get(path) == snap and verified[path] == snap, "POST_VERIFY_TAMPER", "artifact changed after verification")
    current = fs.snapshot_tree(root)
    require(current == after, "CURRENT_TREE_CHANGED", "filesystem changed after collector closure")
    require(fs.root_identity(root) == policy["root"], "ROOT_IDENTITY", "artifact root changed during verification")
    violations = legacy.check_trace(contracts, trace)
    require(not violations, "LEGACY_CONTRACT", "legacy contract violations: " + repr(violations))
    require(not any(contracts["tools"][c["tool"]]["side_effect"] in legacy.EXTERNAL for c in trace),
            "EXTERNAL_EFFECT_UNVERIFIED", "local artifact predicates cannot verify remote or irreversible effects",
            "NOT YET ACCEPTED")
    return {"status": "VERIFIED_SCOPED", "accepted": True, "scope": "declared-artifacts",
            "global_execution_complete": False, "run_id": policy["run_id"],
            "challenge": policy["challenge"], "policy_sha256": pd, "bundle_sha256": digest(bundle),
            "events_checked": len(events), "calls_checked": len(trace), "artifacts": verified,
            "issues": [], "limitations": LIMITATIONS}


def verify_bundle(contracts, policy, bundle, keys, root, now_ns=None):
    """Pure verification. Does not consume replay state or authorize a later pathname open."""
    try:
        return _verify(contracts, policy, bundle, keys, root, time.time_ns() if now_ns is None else now_ns)
    except EvidenceError as e:
        return {"status": e.status, "accepted": False, "global_execution_complete": False,
                "issues": [{"code": e.code, "detail": e.detail}], "limitations": LIMITATIONS}
    except fs.FileEvidenceError as e:
        return {"status": "REJECTED", "accepted": False, "global_execution_complete": False,
                "issues": [{"code": e.code, "detail": str(e)}], "limitations": LIMITATIONS}
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError, legacy.InputError) as e:
        return {"status": "BLOCKED", "accepted": False, "global_execution_complete": False,
                "issues": [{"code": "MALFORMED_OR_UNAVAILABLE", "detail": str(e)}], "limitations": LIMITATIONS}


def _outside(root, path):
    r, p = os.path.realpath(root), os.path.realpath(path)
    require(os.path.commonpath((r, p)) != r, "TRUST_LOCATION", "trusted input/state must be outside artifact root", "BLOCKED")


def _consume_once(state_dir, policy, bundle_digest, root):
    _outside(root, state_dir)
    identity = fs.root_identity(state_dir)
    fd = os.open(state_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        require(st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) & 0o077 == 0
                and {"dev": st.st_dev, "ino": st.st_ino} == identity,
                "STATE_PERMISSIONS", "state directory must be private and operator-owned", "BLOCKED")
        # Run and challenge are the replay identity. Changing policy cannot reset it.
        name = digest({"run_id": policy["run_id"], "challenge": policy["challenge"]}) + ".consumed"
        try:
            mark = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=fd)
        except FileExistsError as e:
            raise EvidenceError("REPLAY", "run/challenge was already consumed") from e
        with os.fdopen(mark, "wb") as out:
            out.write(canonical({"bundle_sha256": bundle_digest, "policy_sha256": digest(policy)}))
            out.flush()
            os.fsync(out.fileno())
        os.fsync(fd)
        require(fs.root_identity(state_dir) == identity, "STATE_REPLACED", "replay directory changed", "BLOCKED")
    finally:
        os.close(fd)


def consume_bundle(contracts, policy, bundle, keys, root, state_dir, now_ns=None):
    """Return immutable checked bytes once. Consumer must use these bytes directly.

    Failure after recording consumption burns the challenge; do not retry via a
    new state directory. Caller controls protected persistent replay storage.
    """
    report = verify_bundle(contracts, policy, bundle, keys, root, now_ns)
    if not report["accepted"]:
        return {"report": report, "bytes": {}}
    try:
        payloads = {p: fs.read_verified(root, snap) for p, snap in report["artifacts"].items()}
        # Detect extra writes occurring during handoff; returned byte strings are fixed.
        require(fs.snapshot_tree(root) == bundle["events"][-1]["body"]["payload"]["final_tree"],
                "HANDOFF_CHANGED", "filesystem changed while consuming")
        require(fs.root_identity(root) == policy["root"], "ROOT_IDENTITY", "artifact root changed during handoff")
        _consume_once(state_dir, policy, report["bundle_sha256"], root)
        return {"report": dict(report, consumed=True), "bytes": payloads}
    except (EvidenceError, fs.FileEvidenceError, OSError) as e:
        return {"report": {"status": getattr(e, "status", "REJECTED"), "accepted": False,
                "global_execution_complete": False, "issues": [{"code": getattr(e, "code", "HANDOFF_IO"),
                "detail": str(e)}], "limitations": LIMITATIONS}, "bytes": {}}


def _read_input(path, root=None, private=False):
    path = os.path.abspath(path)
    if root is not None:
        _outside(root, path)
    parent, name = os.path.split(path)
    snap = fs.snapshot_file(parent, name, max_bytes=MAX_JSON)
    if private:
        require(os.stat(path, follow_symlinks=False).st_uid == os.geteuid() and snap["mode"] & 0o077 == 0,
                "KEY_PERMISSIONS", "key file must be private and operator-owned", "BLOCKED")
    return loads(fs.read_verified(parent, snap, max_bytes=MAX_JSON))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["verify", "consume"])
    for flag in ("contracts", "policy", "bundle", "keys", "root"):
        parser.add_argument("--" + flag, required=True)
    parser.add_argument("--state-dir")
    a = parser.parse_args(argv)
    try:
        require(sys.flags.isolated, "ISOLATED_PYTHON_REQUIRED", "invoke python3 -I -B with trusted absolute script path", "BLOCKED")
        contracts = _read_input(a.contracts, a.root)
        policy = _read_input(a.policy, a.root)
        bundle = _read_input(a.bundle)
        raw_keys = _read_input(a.keys, a.root, private=True)
        require(type(raw_keys) is dict, "TRUST_ROOTS", "key file must be an object", "BLOCKED")
        keys = {k: bytes.fromhex(v) for k, v in raw_keys.items()}
        if a.action == "consume":
            require(a.state_dir is not None, "STATE_REQUIRED", "consume requires protected persistent --state-dir", "BLOCKED")
            result = consume_bundle(contracts, policy, bundle, keys, a.root, a.state_dir)
            report = result["report"]
            if report["accepted"]:
                # CLI deliberately returns digest/size only. Use API for bytes.
                report["consumed_bytes"] = {p: {"size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
                                            for p, b in result["bytes"].items()}
        else:
            report = verify_bundle(contracts, policy, bundle, keys, a.root)
    except (EvidenceError, fs.FileEvidenceError, OSError, ValueError, TypeError) as e:
        report = {"status": getattr(e, "status", "BLOCKED"), "accepted": False,
                  "global_execution_complete": False,
                  "issues": [{"code": getattr(e, "code", "INPUT_ERROR"), "detail": str(e)}]}
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["accepted"] else 1 if report["status"] == "REJECTED" else 2


if __name__ == "__main__":
    sys.exit(main())
