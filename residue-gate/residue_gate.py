#!/usr/bin/env python3
"""residue-gate: what did an agent's workflows leave behind in outside systems?

Reads one log of workflows whose tool calls have outside effects (a payment, a
booking, a mail) and checks the end state: effects left by aborted workflows,
undo calls made blind, commits with a step missing or unknown, and committed
work that rests on something undone. Standard library only.

Exit codes: 0 every workflow finished and nothing was left wrong
            1 findings
            2 bad input
            3 no finding, but some workflow never finished (not a pass)
"""
import argparse
import json
import sys

VERSION = "1.1"
OUTCOMES = {"ok": "applied", "failed": "absent", "unknown": "unknown"}


class BadInput(Exception):
    pass


# ---------- reading ----------

def _pairs(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise BadInput(f"duplicate JSON key {ascii(k)}")
        d[k] = v
    return d


def _str(v, where):
    if not isinstance(v, str) or not v.strip():
        raise BadInput(f"{where} must be a non-empty string")
    return v


def _strs(v, where):
    if not isinstance(v, list):
        raise BadInput(f"{where} must be a list")
    out = [_str(s, f"{where}[{i}]") for i, s in enumerate(v)]
    if len(set(out)) != len(out):
        raise BadInput(f"{where} has a repeated entry")
    return out


FIELDS = {  # type: (required, optional)
    "begin": ({"wf", "needs"}, set()),
    "call": ({"wf", "id", "op"}, {"key", "uses", "undoes", "final", "safe_if_absent"}),
    "result": ({"id", "outcome"}, set()),
    "lookup": ({"id", "found"}, set()),
    "commit": ({"wf"}, set()),
    "abort": ({"wf"}, set()),
    "end": (set(), set()),
}


def load(path):
    try:
        with open(path, "rb") as fh:
            text = fh.read().decode("utf-8-sig")
    except OSError as e:
        raise BadInput(f"cannot read {path}: {e.strerror}")
    except UnicodeDecodeError:
        raise BadInput(f"{path}: not UTF-8")
    events = []
    for n, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        where = f"line {n}"
        try:
            o = json.loads(line, object_pairs_hook=_pairs)
        except BadInput as e:
            raise BadInput(f"{where}: {e}")
        except (ValueError, RecursionError) as e:
            raise BadInput(f"{where}: not valid JSON ({type(e).__name__})")
        kind = o.get("type") if isinstance(o, dict) else None
        if not isinstance(kind, str) or kind not in FIELDS:
            raise BadInput(f"{where}: type must be one of {sorted(FIELDS)}")
        need, may = FIELDS[kind]
        have = set(o) - {"type"}
        if need - have or have - need - may:
            raise BadInput(f"{where}: {kind} is missing {sorted(need - have)}, "
                           f"has unknown {ascii(sorted(have - need - may))}")
        for k in ("wf", "id", "op", "key", "undoes"):
            if k in o:
                _str(o[k], f"{where}: {k}")
        for k in ("needs", "uses"):
            if k in o:
                _strs(o[k], f"{where}: {k}")
        for k in ("final", "safe_if_absent"):
            if k in o and not isinstance(o[k], bool):
                raise BadInput(f"{where}: {k} must be true or false")
        if events and events[-1][1]["type"] == "end":
            raise BadInput(f"{where}: event after end")
        events.append((n, o))
    if not events or events[-1][1]["type"] != "end":
        raise BadInput("no end event, the log may be cut off")
    return events


# ---------- state ----------

class Effect:
    """One change in an outside system. Calls that share a key are attempts at the same effect."""

    def __init__(self, call, line, wf, target, open_ops):
        self.id, self.op, self.line, self.wf = call["id"], call["op"], line, wf
        self.target = target            # the effect this one undoes
        self.uses = []
        self.final = False
        self.open_ops = open_ops        # needed steps not in place when this was sent
        self.status = {}                # attempt id -> (applied | absent | unknown, line)
        self.look = None                # (line, found) of the last lookup
        self.stood = 0                  # line of the last lookup that found it
        self.undos = []
        self.blind = None               # (line, state of the target) when an undo was sent on a guess

    def facts(self):
        """What is known, as (state, line). A lookup settles everything before it, nothing after it."""
        if not self.look:
            return list(self.status.values())
        at, found = self.look
        return [("applied" if found else "absent", at)] + [f for f in self.status.values() if f[1] > at]

    def state(self):
        """applied | absent | unknown, ignoring undo calls."""
        got = {s for s, _ in self.facts()}
        return next(s for s in ("applied", "unknown", "absent") if s in got)

    def undone_by(self):
        """Undo calls that went through and were not refuted by a later lookup that still found the effect."""
        return [u for u in self.undos if any(s == "applied" and n > self.stood for s, n in u.facts())]

    def now(self):
        """live | undone | absent | unknown."""
        own, done = self.state(), self.undone_by()
        if own != "applied":
            return "undone" if own == "absent" and done else own
        undo = [f for u in self.undos for f in u.facts() if f[1] > self.stood]
        if not done:
            return "unknown" if any(s == "unknown" for s, _ in undo) else "live"
        # A resend, or an ok that arrives, after the undo went through: slow answer or slow effect, nobody knows.
        sent = max(n for s, n in self.facts() if s != "absent")
        return "unknown" if sent > max(n for s, n in undo if s == "applied") else "undone"


class Workflow:
    def __init__(self, name, needs):
        self.name, self.needs = name, needs
        self.done = None                # commit | abort
        self.effects = []               # undo calls are not in here
        self.held = []                  # effects in place at the commit

    def missing(self):
        have = {e.op for e in self.effects if e.now() == "live"}
        return [op for op in self.needs if op not in have]


# ---------- checking ----------

def check(events):
    wfs, calls, keyed, effects, findings = {}, {}, {}, [], []
    answered = set()

    def add(code, line, wf, **more):
        findings.append({"code": code, "line": line, "wf": wf.name, **more})

    def known(table, name, what, line):
        if name not in table:
            raise BadInput(f"line {line}: unknown {what} {ascii(name)}")
        return table[name]

    for line, o in events:
        kind = o["type"]
        if kind == "begin":
            if o["wf"] in wfs:
                raise BadInput(f"line {line}: workflow {ascii(o['wf'])} began twice")
            if not o["needs"]:
                raise BadInput(f"line {line}: needs must name at least one step")
            wfs[o["wf"]] = Workflow(o["wf"], o["needs"])
        elif kind == "call":
            wf = known(wfs, o["wf"], "workflow", line)
            if o["id"] in calls:
                raise BadInput(f"line {line}: call id {ascii(o['id'])} used twice")
            uses = [known(calls, u, "call", line) for u in o.get("uses", [])]
            target = known(calls, o["undoes"], "call", line) if "undoes" in o else None
            if any(e.target for e in uses + [target] if e):
                raise BadInput(f"line {line}: an undo call cannot be used or undone")
            if target and (uses or o.get("final")):
                raise BadInput(f"line {line}: an undo call takes no uses or final")
            if not target and "safe_if_absent" in o:
                raise BadInput(f"line {line}: safe_if_absent is for undo calls")
            slot = (wf.name, o["op"], o["key"]) if "key" in o else None
            e = keyed.get(slot)
            if e is None:
                e = Effect(o, line, wf, target, wf.missing())
                effects.append(e)
                (target.undos if target else wf.effects).append(e)
                if slot:
                    keyed[slot] = e
            elif e.target is not target:
                raise BadInput(f"line {line}: key {ascii(o['key'])} was used for something else")
            if target and target.state() != "applied" and not o.get("safe_if_absent"):
                e.blind = e.blind or (line, target.state())
            if not target and wf.done == "commit":
                add("AFTER_COMMIT", line, wf, id=o["id"], op=e.op)
            e.uses += [u for u in uses if u not in e.uses]
            e.final = e.final or o.get("final", False)
            e.status[o["id"]] = ("unknown", line)
            calls[o["id"]] = e
        elif kind == "result":
            e = known(calls, o["id"], "call", line)
            if o["id"] in answered:
                raise BadInput(f"line {line}: second result for {ascii(o['id'])}")
            if not isinstance(o["outcome"], str) or o["outcome"] not in OUTCOMES:
                raise BadInput(f"line {line}: outcome must be one of {sorted(OUTCOMES)}")
            if o["outcome"] != "unknown":       # the real answer may still come after a timeout
                answered.add(o["id"])
            e.status[o["id"]] = (OUTCOMES[o["outcome"]], line)
        elif kind == "lookup":
            e = known(calls, o["id"], "call", line)
            if not isinstance(o["found"], bool):
                raise BadInput(f"line {line}: found must be true or false")
            # Found means: in place now. The answer covers every attempt and every undo so far.
            e.look = (line, o["found"])
            if o["found"]:
                e.stood = line
        elif kind in ("commit", "abort"):
            wf = known(wfs, o["wf"], "workflow", line)
            if wf.done:
                raise BadInput(f"line {line}: workflow {ascii(wf.name)} already finished")
            wf.done = kind
            if kind == "commit":
                wf.held = [e for e in wf.effects if e.now() == "live"]
                unsure = [e for e in wf.effects if e.now() == "unknown"]
                for e in unsure:
                    add("UNKNOWN_OUTCOME", line, wf, id=e.id, op=e.op, at="commit")
                for op in wf.missing():
                    if op not in {e.op for e in unsure}:
                        add("MISSING", line, wf, op=op)

    for wf in wfs.values():
        for op in dict.fromkeys(e.op for e in wf.effects):
            live = [e.id for e in wf.effects if e.op == op and e.now() == "live"]
            if len(live) > 1 and wf.done == "commit":
                add("DUPLICATE", wf_line(wf, live[1]), wf, op=op, ids=live)
        for e in wf.effects:
            now = e.now()
            if wf.done == "abort" and now == "live":
                add("RESIDUE", e.line, wf, id=e.id, op=e.op, final=e.final, open_ops=e.open_ops)
            if wf.done == "abort" and now == "unknown":
                add("UNKNOWN_OUTCOME", e.line, wf, id=e.id, op=e.op, at="abort")
            if wf.done == "commit" and now == "live":
                for u in e.uses:
                    if u.now() != "live":
                        add("RESTS_ON_UNDONE", e.line, wf, id=e.id, op=e.op, uses=u.id, state=u.now())
            if e in wf.held and now == "unknown":
                add("UNKNOWN_OUTCOME", e.line, wf, id=e.id, op=e.op, at="end")
            done = e.undone_by()
            if len(done) > 1:
                add("DOUBLE_UNDO", done[1].line, done[1].wf, id=e.id, ids=[u.id for u in done])
            for u in e.undos:
                if u.blind and u.state() != "absent":
                    add("BLIND_UNDO", u.blind[0], u.wf, id=u.id, undoes=e.id, state=u.blind[1])

    for wf in wfs.values():
        # Another workflow that undoes a step does so on purpose. Anything else is a loss.
        for e in wf.held:
            if (e.op in wf.needs
                    and not any(u.wf is not wf for u in e.undone_by())
                    and not any(x.op == e.op and x.now() in ("live", "unknown") for x in wf.effects)):
                add("LOST_AFTER_COMMIT", e.line, wf, id=e.id, op=e.op, state=e.now())

    findings.sort(key=lambda f: f["line"])
    open_wfs = [w.name for w in wfs.values() if not w.done]
    left = [e for e in effects if not e.target and e.wf.done == "abort"]
    code = 1 if findings else 3 if open_wfs or not wfs else 0
    return {"tool": "residue-gate", "version": VERSION, "exit": code,
            "result": {0: "PASS", 1: "FAIL", 3: "INCOMPLETE"}[code],
            "workflows": len(wfs), "effects": sum(not e.target for e in effects),
            "findings": findings, "unfinished": open_wfs,
            # newest first: later effects may rest on earlier ones
            "to_undo": [e.id for e in reversed(left) if e.now() == "live" and not e.final],
            "to_look_up": [i for e in effects if not e.target for i in to_ask(e)]}


def to_ask(e):
    ids = [e.id] if e.now() == "unknown" else []
    # An undo sent on a guess may have moved money even where the effect itself is settled.
    return ids + [u.id for u in e.undos if u.blind and u.state() == "unknown"]


def wf_line(wf, eid):
    return next(e.line for e in wf.effects if e.id == eid)


def show(rep):
    for f in rep["findings"]:
        more = " ".join(f"{k}={f[k]}" for k in f if k not in ("code", "line", "wf"))
        print(f"{f['code']} {f['wf']} line {f['line']}: {more}")
    for w in rep["unfinished"]:
        print(f"UNFINISHED {w}")
    for k in ("to_undo", "to_look_up"):
        if rep[k]:
            print(f"{k}: {', '.join(rep[k])}")
    print(rep["result"])


def main(argv=None):
    ap = argparse.ArgumentParser(prog="residue_gate.py", description=__doc__.split("\n")[0])
    ap.add_argument("log", help="JSONL log")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    args = ap.parse_args(argv)
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(errors="backslashreplace")
    try:
        rep = check(load(args.log))
    except BadInput as e:
        print(f"bad input: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rep, indent=1))
    else:
        show(rep)
    return rep["exit"]


if __name__ == "__main__":
    sys.exit(main())
