#!/usr/bin/env python3
"""Break the gate one place at a time; the tests must fail for every break.
Exit 0 all caught, 1 some survived, 2 the unbroken gate fails or a target moved."""
import concurrent.futures as cf
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "residue_gate.py"), encoding="utf-8").read()

M = [  # (text that occurs exactly once, replacement)
    ('"unknown": "unknown"}', '"unknown": "applied"}'),
    ('"failed": "absent"', '"failed": "unknown"'),
    ('        if k in d:\n', '        if False:\n'),
    ('or not v.strip()', ''),
    ('if not isinstance(v, list):', 'if False:'),
    ('if len(set(out)) != len(out):', 'if False:'),
    ('"utf-8-sig"', '"utf-8"'),
    ('decode("utf-8-sig")', 'decode("latin-1").removeprefix("\\xef\\xbb\\xbf")'),
    ('except OSError as e', 'except FileNotFoundError as e'),
    ('(ValueError, RecursionError)', 'ValueError'),
    ('not isinstance(kind, str) or', ''),
    ('if need - have or have - need - may:', 'if have - need - may:'),
    ('if need - have or have - need - may:', 'if need - have:'),
    ('("wf", "id", "op", "key", "undoes")', '("wf", "id", "op", "key")'),
    ('("wf", "id", "op", "key", "undoes")', '("id", "op", "key", "undoes")'),
    ('("wf", "id", "op", "key", "undoes")', '("wf", "id", "op", "undoes")'),
    ('for k in ("needs", "uses"):', 'for k in ("needs",):'),
    ('for k in ("final", "safe_if_absent"):', 'for k in ("final",):'),
    ('for k in ("final", "safe_if_absent"):', 'for k in ("safe_if_absent",):'),
    ('if events and events[-1][1]["type"] == "end":', 'if False:'),
    ('if not events or events[-1][1]["type"] != "end":', 'if not events:'),
    ('("applied", "unknown", "absent") if', '("unknown", "applied", "absent") if'),
    ('("applied", "unknown", "absent") if', '("applied", "absent", "unknown") if'),
    ('if own != "applied":', 'if own == "absent":'),
    ('if not self.look:\n', 'if True:\n'),
    ('"applied" if found else "absent", at)', '"applied" if found else "unknown", at)'),
    ('for f in self.status.values() if f[1] > at]', 'for f in self.status.values()]'),
    ('+ [f for f in self.status.values() if f[1] > at]', ''),
    ('s == "applied" and n > self.stood for s, n in u.facts()', 's == "applied" for s, n in u.facts()'),
    ('s == "applied" and n > self.stood for s, n in u.facts()', 'n > self.stood for s, n in u.facts()'),
    ('if o["outcome"] != "unknown":', 'if True:'),
    ('return "undone" if own == "absent" and done else own', 'return "undone" if done else own'),
    ('return "undone" if own == "absent" and done else own', 'return "undone" if own == "absent" else own'),
    ('return "undone" if own == "absent" and done else own', 'return own'),
    ('for f in u.facts() if f[1] > self.stood]', 'for f in u.facts()]'),
    ('return "unknown" if any(s == "unknown" for s, _ in undo) else "live"', 'return "live"'),
    ('return "unknown" if any(s == "unknown" for s, _ in undo) else "live"', 'return "unknown" if undo else "live"'),
    ('        if not done:\n', '        if not undo:\n'),
    ('sent = max(', 'sent = min('),
    ('self.facts() if s != "absent")', 'self.facts() if s == "applied")'),
    ('self.facts() if s != "absent")', 'self.facts())'),
    ('return "unknown" if sent > max(', 'return "undone" if sent > max('),
    ('return "unknown" if sent > max(', 'return "unknown" if sent < max('),
    ('max(n for s, n in undo if s == "applied")', 'max(n for s, n in undo)'),
    ('max(n for s, n in undo if s == "applied")', 'min(n for s, n in undo if s == "applied")'),
    ('if (e.op in wf.needs\n', 'if (True\n'),
    ('if o["outcome"] != "unknown":', 'if o["outcome"] == "ok":'),
    ('                e.stood = line\n', '                pass\n'),
    ('            if o["found"]:\n', '            if True:\n'),
    ('wf.held = [e for e in wf.effects if e.now() == "live"]', 'wf.held = list(wf.effects)'),
    ('wf.held = [e for e in wf.effects if e.now() == "live"]', 'pass'),
    ('if e in wf.held and now == "unknown":', 'if wf.done == "commit" and now == "unknown":'),
    ('if e in wf.held and now == "unknown":', 'if False:'),
    ('done = e.undone_by()\n', 'done = [u for u in e.undos if u.state() == "applied"]\n'),
    ('and not any(u.wf is not wf for u in e.undone_by())', ''),
    ('and not any(u.wf is not wf for u in e.undone_by())', 'and not e.undone_by()'),
    ('and not any(x.op == e.op and x.now() in ("live", "unknown") for x in wf.effects)', ''),
    ('x.now() in ("live", "unknown") for', 'x.now() == "live" for'),
    ('x.op == e.op and x.now()', 'x.now()'),
    ('ids = [e.id] if e.now() == "unknown" else []', 'ids = [e.id] if e.state() == "unknown" else []'),
    ('ids = [e.id] if e.now() == "unknown" else []', 'ids = []'),
    ('if u.blind and u.state() == "unknown"]', 'if u.state() == "unknown"]'),
    ('return ids + [u.id for u in e.undos if u.blind and u.state() == "unknown"]', 'return ids'),
    ('if e.now() == "live"}', 'if e.state() == "applied"}'),
    ("            if o[\"wf\"] in wfs:\n", "            if False:\n"),
    ('if not o["needs"]:', 'if False:'),
    ('if o["id"] in calls:', 'if False:'),
    ('if any(e.target for e in uses + [target] if e):', 'if any(e.target for e in uses):'),
    ('if any(e.target for e in uses + [target] if e):', 'if target and target.target:'),
    ('if target and (uses or o.get("final")):', 'if target and uses:'),
    ('if target and (uses or o.get("final")):', 'if target and o.get("final"):'),
    ('if not target and "safe_if_absent" in o:', 'if False:'),
    ('(wf.name, o["op"], o["key"])', '(o["op"], o["key"])'),
    ('(wf.name, o["op"], o["key"])', '(wf.name, o["key"])'),
    ('(wf.name, o["op"], o["key"])', '(wf.name, o["op"])'),
    ('                    keyed[slot] = e\n', '                    pass\n'),
    ('elif e.target is not target:', 'elif False:'),
    ('target.state() != "applied" and', 'target.state() == "unknown" and'),
    ('target.state() != "applied" and', 'target.state() == "absent" and'),
    ('and not o.get("safe_if_absent")', 'and "safe_if_absent" not in o'),
    ('and not o.get("safe_if_absent")', ''),
    ('e.blind = e.blind or (line', 'e.blind = (line'),
    ('if not target and wf.done == "commit":', 'if False:'),
    ('if not target and wf.done == "commit":', 'if wf.done == "commit":'),
    ('if not target and wf.done == "commit":', 'if not target and wf.done:'),
    ('e.uses += [u for u in uses if u not in e.uses]', 'e.uses = uses'),
    ('e.uses += [u for u in uses if u not in e.uses]', 'e.uses += uses'),
    ('e.final = e.final or', 'e.final ='),
    ('e.final = e.final or o.get("final", False)', 'pass'),
    ('            if o["id"] in answered:\n', '            if False:\n'),
    ('not isinstance(o["outcome"], str) or', ''),
    ('if not isinstance(o["found"], bool):', 'if False:'),
    ('            if wf.done:\n', '            if False:\n'),
    ('unsure = [e for e in wf.effects if e.now() == "unknown"]', 'unsure = []'),
    ('unsure = [e for e in wf.effects if e.now() == "unknown"]',
     'unsure = [e for e in wf.effects if e.now() == "unknown" and e.op in wf.needs]'),
    ('if op not in {e.op for e in unsure}:', 'if True:'),
    ('if op not in {e.op for e in unsure}:', 'if False:'),
    ('if e.op == op and e.now() == "live"]', 'if e.op == op]'),
    ('if e.op == op and e.now() == "live"]', 'if e.now() == "live"]'),
    ('if len(live) > 1 and wf.done == "commit":', 'if len(live) > 1:'),
    ('if len(live) > 1 and wf.done == "commit":', 'if False:'),
    ('if wf.done == "abort" and now == "live":', 'if False:'),
    ('if wf.done == "abort" and now == "live":', 'if wf.done and now == "live":'),
    ('if wf.done == "abort" and now == "live":', 'if wf.done != "commit" and now == "live":'),
    ('if wf.done == "abort" and now == "unknown":', 'if False:'),
    ('if wf.done == "abort" and now == "unknown":', 'if now == "unknown":'),
    ('if wf.done == "commit" and now == "live":', 'if wf.done == "commit":'),
    ('if wf.done == "commit" and now == "live":', 'if now == "live":'),
    ('if u.now() != "live":', 'if u.now() == "absent":'),
    ('if u.now() != "live":', 'if u.now() == "undone":'),
    ('if u.now() != "live":', 'if u.now() in ("undone", "absent"):'),
    ('done = e.undone_by()\n', 'done = e.undos\n'),
    ('if len(done) > 1:', 'if False:'),
    ('and u.state() != "absent":', 'and u.state():'),
    ('if u.blind and u.state() != "absent"', 'if False'),
    ('findings.sort(key=lambda f: f["line"])', 'pass'),
    ('open_wfs = [w.name for w in wfs.values() if not w.done]', 'open_wfs = []'),
    ('3 if open_wfs or not wfs else 0', '3 if open_wfs else 0'),
    ('1 if findings else 3 if', '3 if'),
    ('for e in reversed(left)', 'for e in left'),
    ('and not e.final]', ']'),
    ('and e.wf.done == "abort"]', ']'),
    ('wf.missing())\n', '[])\n'),
    ('s.reconfigure(errors="backslashreplace")', 'pass'),
]


def run(src):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "residue_gate.py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(src)
        try:
            return subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_residue_gate.py"), "-f"],
                                  env=dict(os.environ, GATE=path), capture_output=True, timeout=60).returncode
        except subprocess.TimeoutExpired:
            return 1


def main():
    for old, _ in M:
        if SRC.count(old) != 1:
            print(f"target found {SRC.count(old)} times: {old!r}")
            return 2
    if run(SRC) != 0:
        print("the unbroken gate fails its tests")
        return 2
    with cf.ThreadPoolExecutor(os.cpu_count()) as ex:
        codes = list(ex.map(lambda m: run(SRC.replace(*m)), M))
    alive = [m for m, c in zip(M, codes) if c == 0]
    for old, new in alive:
        print(f"SURVIVED {old!r} -> {new!r}")
    print(f"{len(M) - len(alive)}/{len(M)} caught")
    return 1 if alive else 0


if __name__ == "__main__":
    sys.exit(main())
