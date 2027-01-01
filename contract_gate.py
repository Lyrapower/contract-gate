#!/usr/bin/env python3
"""contract_gate v1 — check an agent's tool-call trace against declared tool contracts.
Zero dependencies; runs with python3 -B.

Usage:
  python3 -B contract_gate.py CONTRACTS.json TRACE.jsonl [--json]
  python3 -B contract_gate.py --lint CONTRACTS.json
Exit codes: 0 = no violations; 1 = violations found; 2 = bad input (unreadable,
invalid JSON, or a contract missing required fields).

Rules (each violation carries its rule id):
  C1 contract incomplete: side_effect / idempotent / input_schema must be explicit
  R1 unknown tool: the trace calls a tool not in the contracts
  R2 args do not match input_schema (type/required/enum/extra field/min/max)
  R3 external side effect (external_write/irreversible) with requires_confirmation,
     but the call has no confirmed_by
  R4 duplicate side effect: a retry or same-args repeat of a non-idempotent write
     without a shared idempotency_key
  R5 status=ok but output does not match output_schema
  R6 contract says mutates_input=false, yet result.touched_paths includes an input path
  R7 a successful write is never verified by a verify_with tool on its output path
  R8 an idempotency_key already used by this tool comes back with different args
  R9 one confirmed_by covers two different actions, unless both contracts set
     confirmation_reuse=true
"""
import json
import sys
import math

SIDE_EFFECTS = ("none", "local_write", "external_write", "irreversible")
WRITE_EFFECTS = ("local_write", "external_write", "irreversible")
EXTERNAL = ("external_write", "irreversible")
TYPES = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "null": lambda v: v is None,
}


class InputError(Exception):
    pass


def _token(value):
    return isinstance(value, str) and bool(value.strip())


def _number(raw):
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("not a finite JSON number")
    return value


def check_schema(value, schema, path="$"):
    """A small JSON Schema subset: type/required/properties/additionalProperties/
    enum/minimum/maximum/items/minLength."""
    errs = []
    t = schema.get("type")
    if t is not None:
        ts = t if isinstance(t, list) else [t]
        for x in ts:
            if x not in TYPES:
                raise InputError("schema %s uses unsupported type %r" % (path, x))
        if not any(TYPES[x](value) for x in ts):
            return ["%s: expected %s, got %s" % (path, "/".join(ts), type(value).__name__)]
    if "enum" in schema and value not in schema["enum"]:
        errs.append("%s: %r not in enum %r" % (path, value, schema["enum"]))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append("%s: %r < minimum %r" % (path, value, schema["minimum"]))
        if "maximum" in schema and value > schema["maximum"]:
            errs.append("%s: %r > maximum %r" % (path, value, schema["maximum"]))
    if isinstance(value, str) and "minLength" in schema and len(value) < schema["minLength"]:
        errs.append("%s: length %d < minLength %d" % (path, len(value), schema["minLength"]))
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in value:
                errs.append("%s: missing required field %r" % (path, k))
        for k, v in value.items():
            if k in props:
                errs.extend(check_schema(v, props[k], "%s.%s" % (path, k)))
            elif schema.get("additionalProperties", True) is False:
                errs.append("%s: extra field %r" % (path, k))
    if isinstance(value, list) and "items" in schema:
        for i, v in enumerate(value):
            errs.extend(check_schema(v, schema["items"], "%s[%d]" % (path, i)))
    return errs


def lint_contracts(contracts):
    """C1: return a list of (rule, tool, message)."""
    out = []
    if not isinstance(contracts, dict) or not isinstance(contracts.get("tools"), dict):
        raise InputError('contracts file must be {"tools": {name: contract}}')
    for name, c in contracts["tools"].items():
        if not isinstance(c, dict):
            out.append(("C1", name, "contract is not an object"))
            continue
        for f in ("side_effect", "idempotent", "input_schema"):
            if f not in c:
                out.append(("C1", name, "missing %s (side effects and idempotency are never guessed)" % f))
        if "side_effect" in c and c["side_effect"] not in SIDE_EFFECTS:
            out.append(("C1", name, "side_effect=%r not in %r" % (c["side_effect"], SIDE_EFFECTS)))
        if "idempotent" in c and not isinstance(c["idempotent"], bool):
            out.append(("C1", name, "idempotent must be true/false"))
        if not isinstance(c.get("confirmation_reuse", False), bool):
            out.append(("C1", name, "confirmation_reuse must be true/false"))
        for v in c.get("verify_with", []):
            if v not in contracts["tools"]:
                out.append(("C1", name, "verify_with points to unknown tool %r" % v))
    return out


def load_trace(path):
    calls = []
    try:
        fh = open(path, encoding="utf-8")
    except OSError as e:
        raise InputError("cannot read trace %s: %s" % (path, e))
    with fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line, parse_float=_number, parse_constant=_number)
            except ValueError as e:
                raise InputError("trace line %d is not valid JSON: %s" % (n, e))
            if not isinstance(rec, dict) or not _token(rec.get("tool")) or not _token(rec.get("call_id")):
                raise InputError("trace line %d is missing tool or call_id" % n)
            if not isinstance(rec.get("args", {}), dict):
                raise InputError("trace line %d: args must be an object" % n)
            if not isinstance(rec.get("result", {}), dict):
                raise InputError("trace line %d: result must be an object" % n)
            touched = rec.get("result", {}).get("touched_paths", [])
            if not isinstance(touched, list) or not all(isinstance(p, str) for p in touched):
                raise InputError("trace line %d: result.touched_paths must be a list" % n)
            rec["_line"] = n
            calls.append(rec)
    ids = [c["call_id"] for c in calls]
    if len(ids) != len(set(ids)):
        raise InputError("duplicate call_id in trace")
    return calls


def _plain(value):
    """JSON has one number type: 5 and 5.0 are the same argument."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _plain(x) for k, x in value.items()}
    if isinstance(value, list):
        return [_plain(x) for x in value]
    return value


def _canon(args):
    return json.dumps(_plain(args), sort_keys=True, ensure_ascii=False)


def check_trace(contracts, calls):
    tools = contracts["tools"]
    v = []  # (rule, call_id, msg)
    by_id = {}  # prior non-idempotent writes, indexed by call id
    seen_effects = {}  # (tool, canon args) -> list of (call_id, key)
    key_owner = {}  # (tool, idempotency_key) -> (call_id, canon args) of its first use
    approved = {}  # confirmed_by -> (call_id, (tool, canon args), confirmation_reuse) of its first use
    pending_verify = {}  # call_id -> (output path, set of acceptable verifiers)
    latest_write = {}  # Only the current contents of a path can be verified.
    for c in calls:
        cid, name = c["call_id"], c["tool"]
        args = c.get("args", {})
        res = c.get("result") or {}
        ok = res.get("status") == "ok"
        con = tools.get(name)
        if con is None:
            v.append(("R1", cid, "unknown tool %r" % name))
            continue
        input_errors = check_schema(args, con.get("input_schema", {}), "args")
        for e in input_errors:
            v.append(("R2", cid, e))
        eff = con.get("side_effect")
        k = (name, _canon(args))
        key = c.get("idempotency_key")
        needs_yes = eff in EXTERNAL and con.get("requires_confirmation", eff == "irreversible")
        yes = c.get("confirmed_by")
        if needs_yes and not _token(yes):
            v.append(("R3", cid, "%s call has no confirmed_by" % eff))
        bad_retry = False  # already reported as R4; R8 and R9 would repeat the same mistake
        if eff in WRITE_EFFECTS and not con.get("idempotent"):
            prior = seen_effects.get(k, [])
            bad = next((pid for pid, pkey in prior if not _token(key) or key != pkey), None)
            retry = c.get("retry_of")
            if bad is not None:
                v.append(("R4", cid, "repeats non-idempotent write %s with same args and no shared idempotency_key" % bad))
            elif retry is not None and (not _token(retry) or not _token(key) or by_id.get(retry) != (k, key)):
                bad_retry = True
                v.append(("R4", cid, "retry does not match a prior tool, arguments and idempotency_key"))
            by_id[cid] = (k, key)
            seen_effects.setdefault(k, []).append((cid, key))
        # The first use owns a key or a confirmation, so a later retry of it stays clean.
        if eff in WRITE_EFFECTS and _token(key):
            pid, first_args = key_owner.setdefault((name, key), (cid, k[1]))
            if first_args != k[1] and not bad_retry:
                v.append(("R8", cid, "idempotency_key %r was first used by call %s with different args" % (key, pid)))
        if needs_yes and _token(yes):
            reuse = con.get("confirmation_reuse", False)
            pid, action, shared = approved.setdefault(yes, (cid, k, reuse))
            if action != k and not (reuse and shared) and not bad_retry:
                v.append(("R9", cid, "confirmed_by %r was first used by call %s for a different action" % (yes, pid)))
        output_errors = []
        if ok and "output_schema" in con:
            output_errors = check_schema(res.get("output"), con["output_schema"], "output")
            for e in output_errors:
                v.append(("R5", cid, e))
        if con.get("mutates_input") is False:
            inputs = {args[f] for f in con.get("input_path_fields", []) if isinstance(args.get(f), str)}
            hit = sorted(inputs & set(res.get("touched_paths", [])))
            if hit:
                v.append(("R6", cid, "contract says inputs are not modified, but wrote %s" % ", ".join(hit)))
        out_field = con.get("verify_target_field")
        if out_field and ok and not input_errors and not output_errors:
            target = args.get(out_field)
            if isinstance(target, str) and target.strip() and target in latest_write:
                pid = latest_write[target]
                if pid in pending_verify and name in pending_verify[pid][1]:
                    del pending_verify[pid]
        if ok and eff in WRITE_EFFECTS:
            out = res.get("output")
            outp = out.get(con.get("output_path_field", "path")) if isinstance(out, dict) else None
            # Even a write without verify_with supersedes the previous artifact.
            if isinstance(outp, str) and outp.strip():
                latest_write[outp] = cid
            if con.get("verify_with"):
                pending_verify[cid] = (outp, set(con["verify_with"]))
    for pid, (path, verifiers) in pending_verify.items():
        v.append(("R7", pid, "wrote %r but never verified it with %s" % (path, "/".join(sorted(verifiers)))))
    return v


def main(argv):
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    try:
        if len(argv) == 2 and argv[0] == "--lint":
            cpath, tpath = argv[1], None
        elif len(argv) == 2:
            cpath, tpath = argv
        else:
            print(__doc__.strip(), file=sys.stderr)
            return 2
        try:
            with open(cpath, encoding="utf-8") as fh:
                contracts = json.load(fh, parse_float=_number, parse_constant=_number)
        except (OSError, ValueError) as e:
            raise InputError("cannot read contracts %s: %s" % (cpath, e))
        lint = lint_contracts(contracts)
        if lint:
            for r, t, m in lint:
                print("%s %s: %s" % (r, t, m), file=sys.stderr)
            print("contracts incomplete; refusing to check trace (exit 2)", file=sys.stderr)
            return 2
        if tpath is None:
            print("contracts OK: %d tools" % len(contracts["tools"]))
            return 0
        viol = check_trace(contracts, load_trace(tpath))
    except InputError as e:
        print("input error: %s" % e, file=sys.stderr)
        return 2
    except RecursionError:
        print("input error: nested too deeply", file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps([{"rule": r, "call_id": c, "msg": m} for r, c, m in viol], ensure_ascii=False, indent=1))
    else:
        for r, c, m in viol:
            print("%s  %-8s %s" % (r, c, m))
        print("%d violation(s)" % len(viol) if viol else "no violations")
    return 1 if viol else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
