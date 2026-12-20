#!/usr/bin/env python3
"""pin-gate v1.1: pin MCP tool definitions at approval time, then check that
what a server serves now is exactly what was approved.

  python3 -B pin_gate.py pin   CURRENT.json  -o LOCK.json
  python3 -B pin_gate.py check LOCK.json CURRENT.json [--json]

CURRENT.json: {"servers": {"<server>": {"tools": [<MCP tool>, ...]}}}
  (each value is an MCP tools/list result)
Exit: 0 pass, 1 findings, 2 bad input (nothing is checked).
Zero dependencies, standard library only.
"""
import hashlib, json, re, sys, unicodedata

VERSION = "1.1"
READS = ("1.0", "1.1")  # 1.0 locks have no approved shadowing
HEX64 = re.compile(r"^[0-9a-f]{64}$")
FIELDS = ("description", "inputSchema", "outputSchema", "annotations", "title")
# annotation hints whose change in this direction widens what a tool may do
ESCALATE = {"readOnlyHint": (True, False), "destructiveHint": (False, True),
            "openWorldHint": (False, True), "idempotentHint": (True, False)}
# MCP spec defaults when a hint is absent
HINT_DEFAULT = {"readOnlyHint": False, "destructiveHint": True,
                "openWorldHint": True, "idempotentHint": False}


class BadInput(Exception):
    pass


def canon(obj):
    # no Unicode normalisation on purpose: a look-alike character is a change
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def sha(obj):
    return hashlib.sha256(canon(obj).encode("utf-8")).hexdigest()


def load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f, parse_constant=_reject_const)
    except OSError as e:
        raise BadInput(f"{path}: cannot read ({e.strerror})")
    except (ValueError, UnicodeDecodeError) as e:
        raise BadInput(f"{path}: not valid JSON ({e})")


def _reject_const(c):
    raise ValueError(f"non-standard constant {c}")


def validate_current(doc, path):
    if not isinstance(doc, dict) or not isinstance(doc.get("servers"), dict):
        raise BadInput(f"{path}: top level must be an object with 'servers' object")
    if not doc["servers"]:
        raise BadInput(f"{path}: 'servers' is empty")
    out = {}
    for srv, res in doc["servers"].items():
        if not srv:
            raise BadInput(f"{path}: empty server name")
        if not isinstance(res, dict) or not isinstance(res.get("tools"), list):
            raise BadInput(f"{path}: server {srv!r} must be an object with 'tools' list")
        tools = {}
        for i, t in enumerate(res["tools"]):
            where = f"{path}: server {srv!r} tool #{i}"
            if not isinstance(t, dict):
                raise BadInput(f"{where} is not an object")
            name = t.get("name")
            if not isinstance(name, str) or not name:
                raise BadInput(f"{where} has no string 'name'")
            if name in tools:
                raise BadInput(f"{where}: duplicate tool name {name!r}")
            if "inputSchema" not in t or not isinstance(t["inputSchema"], dict):
                raise BadInput(f"{where} ({name}): 'inputSchema' must be an object")
            for k in ("description", "title"):
                if k in t and not isinstance(t[k], str):
                    raise BadInput(f"{where} ({name}): '{k}' must be a string")
            for k in ("outputSchema", "annotations"):
                if k in t and not isinstance(t[k], dict):
                    raise BadInput(f"{where} ({name}): '{k}' must be an object")
            for h, v in (t.get("annotations") or {}).items():
                if h in HINT_DEFAULT and not isinstance(v, bool):
                    raise BadInput(f"{where} ({name}): annotation {h} must be true/false")
            try:
                canon(t)
            except ValueError as e:
                raise BadInput(f"{where} ({name}): {e}")
            tools[name] = t
        out[srv] = tools
    return out


def entry(tool):
    e = {"sha256": sha(tool), "fields": {}}
    for f in FIELDS:
        if f in tool:
            e["fields"][f] = sha(tool[f])
    e["hints"] = {h: tool.get("annotations", {}).get(h, HINT_DEFAULT[h])
                  for h in HINT_DEFAULT}
    return e


def owners_of(servers):
    own = {}
    for s, ts in servers.items():
        for n in ts:
            own.setdefault(n, []).append(s)
    return {n: sorted(ss) for n, ss in own.items() if len(ss) > 1}


def make_lock(servers):
    # same-name tools present at approval are approved as they are
    return {"pin_gate": VERSION, "shadowed": dict(sorted(owners_of(servers).items())),
            "servers": {s: {n: entry(t) for n, t in sorted(ts.items())}
                        for s, ts in sorted(servers.items())}}


def validate_lock(doc, path):
    if not isinstance(doc, dict) or doc.get("pin_gate") not in READS:
        raise BadInput(f"{path}: not a pin-gate lock file (versions {', '.join(READS)})")
    if not isinstance(doc.get("servers"), dict) or not doc["servers"]:
        raise BadInput(f"{path}: 'servers' must be a non-empty object")
    for s, ts in doc["servers"].items():
        if not isinstance(ts, dict):
            raise BadInput(f"{path}: server {s!r} must be an object")
        for n, e in ts.items():
            w = f"{path}: {s}/{n}"
            if not isinstance(e, dict) or not isinstance(e.get("sha256"), str) \
                    or not HEX64.match(e["sha256"]):
                raise BadInput(f"{w}: 'sha256' must be 64 lowercase hex")
            fl = e.get("fields")
            if not isinstance(fl, dict) or set(fl) - set(FIELDS) or \
                    not all(isinstance(v, str) and HEX64.match(v) for v in fl.values()):
                raise BadInput(f"{w}: bad 'fields'")
            hi = e.get("hints")
            if not isinstance(hi, dict) or set(hi) != set(HINT_DEFAULT) or \
                    not all(isinstance(v, bool) for v in hi.values()):
                raise BadInput(f"{w}: bad 'hints'")
    if doc["pin_gate"] == "1.0":
        if "shadowed" in doc:
            raise BadInput(f"{path}: 1.0 lock must not have 'shadowed'")
        return doc["servers"], {}
    sh = doc.get("shadowed")  # missing or wrong type fails the equality below
    # must equal what the pinned servers imply: name -> sorted list of 2+ servers
    if sh != owners_of(doc["servers"]):
        raise BadInput(f"{path}: 'shadowed' does not match the pinned servers")
    return doc["servers"], sh


def strings(obj, path=""):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from strings(k, f"{path}/<key>")
            yield from strings(v, f"{path}/{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from strings(v, f"{path}/{i}")


def hidden_chars(s):
    bad = []
    for i, ch in enumerate(s):
        cat = unicodedata.category(ch)
        # Cf covers zero-width, bidi controls and the U+E0000 tag block
        if cat == "Cf" or (cat == "Cc" and ch not in "\n\t\r"):
            bad.append((i, f"U+{ord(ch):04X}"))
    return bad


def check(lock, cur, approved=None):
    approved = approved or {}
    findings = []

    def add(kind, server, tool, detail):
        findings.append({"kind": kind, "server": server, "tool": tool, "detail": detail})

    for s in sorted(set(lock) | set(cur)):
        if s not in cur:
            add("REMOVED_SERVER", s, None, "pinned server not served now")
            continue
        if s not in lock:
            add("UNPINNED_SERVER", s, None, f"{len(cur[s])} tool(s), never approved")
        lt, ct = lock.get(s, {}), cur[s]
        for n in sorted(set(lt) | set(ct)):
            if n not in ct:
                add("REMOVED_TOOL", s, n, "pinned tool not served now")
                continue
            t = ct[n]
            for p, txt in strings(t):
                hc = hidden_chars(txt)
                if hc:
                    add("HIDDEN_CHARS", s, n, f"{p or '/'}: " +
                        ", ".join(f"{c}@{i}" for i, c in hc[:5]) +
                        (f" (+{len(hc)-5})" if len(hc) > 5 else ""))
            if s in lock and n not in lt:
                add("NEW_TOOL", s, n, "not in lock")
                continue
            if n not in lt:
                continue
            e, now = lt[n], entry(t)
            if now["sha256"] == e["sha256"]:
                continue
            changed = sorted(f for f in set(e["fields"]) | set(now["fields"])
                             if e["fields"].get(f) != now["fields"].get(f))
            if not changed:
                changed = ["<other>"]
            add("CHANGED", s, n, "fields: " + ", ".join(changed))
            for h, (old_v, new_v) in ESCALATE.items():
                if e["hints"][h] == old_v and now["hints"][h] == new_v:
                    add("HINT_ESCALATION", s, n, f"{h}: {old_v} -> {new_v}")
    # same tool name served by more than one server: the model may pick the wrong one
    # unless exactly this set of servers was approved at pin time
    for n, ss in sorted(owners_of(cur).items()):
        if not set(ss) <= set(approved.get(n, [])):
            add("SHADOWED_NAME", ",".join(ss), n, "same tool name on several servers")
    return findings


def main(argv):
    as_json = "--json" in argv
    args = [a for a in argv if a != "--json"]
    try:
        if len(args) == 4 and args[0] == "pin" and args[2] == "-o":
            servers = validate_current(load(args[1]), args[1])
            for s, ts in servers.items():
                for n, t in ts.items():
                    for p, txt in strings(t):
                        if hidden_chars(txt):
                            raise BadInput(f"{s}/{n}{p}: hidden characters; refuse to pin")
            lock = make_lock(servers)
            with open(args[3], "w", encoding="utf-8") as f:
                json.dump(lock, f, indent=1, sort_keys=True, ensure_ascii=False)
                f.write("\n")
            n = sum(len(v) for v in servers.values())
            print(f"pinned {n} tool(s) on {len(servers)} server(s) -> {args[3]}")
            sh = list(lock["shadowed"].items())
            for name, ss in sh[:10]:
                print(f"approved same name {name} on {','.join(ss)}")
            if len(sh) > 10:
                print(f"... and {len(sh) - 10} more same-name tool(s), see 'shadowed' in the lock")
            return 0
        if len(args) == 3 and args[0] == "check":
            lock, approved = validate_lock(load(args[1]), args[1])
            cur = validate_current(load(args[2]), args[2])
            f = check(lock, cur, approved)
            res = {"pin_gate": VERSION, "verdict": "FAIL" if f else "PASS",
                   "tools_checked": sum(len(v) for v in cur.values()),
                   "findings": f}
            if as_json:
                print(json.dumps(res, ensure_ascii=True, indent=1))
            else:
                for x in f:
                    print(f"{x['kind']:16} {x['server']}/{x['tool'] or '*'}: {x['detail']}")
                print(f"{res['verdict']}: {len(f)} finding(s), {res['tools_checked']} tool(s) served")
            return 1 if f else 0
        raise BadInput("usage: pin CURRENT.json -o LOCK.json | check LOCK.json CURRENT.json [--json]")
    except BadInput as e:
        if as_json:
            print(json.dumps({"pin_gate": VERSION, "verdict": "BAD_INPUT", "error": str(e)}))
        else:
            print(f"BAD INPUT: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
