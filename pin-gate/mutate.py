#!/usr/bin/env python3
"""Mutation check: each mutant of pin_gate.py (v1.1) must make the test suite fail."""
import os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "pin_gate.py"), encoding="utf-8").read()
MUTANTS = [
    ('sort_keys=True, separators=(",", ":"),\n                      ensure_ascii=False', 'sort_keys=False, separators=(",", ":"),\n                      ensure_ascii=False'),
    ('separators=(",", ":"),\n                      ensure_ascii=False, allow_nan=False', 'separators=(", ", ": "),\n                      ensure_ascii=False, allow_nan=False'),
    ('"readOnlyHint": (True, False)', '"readOnlyHint": (False, True)'),
    ('"destructiveHint": (False, True)', '"destructiveHint": (True, False)'),
    ('"openWorldHint": (False, True),', '"openWorldHint": (True, True),'),
    ('HINT_DEFAULT = {"readOnlyHint": False', 'HINT_DEFAULT = {"readOnlyHint": True'),
    ('"destructiveHint": True,\n                "openWorldHint"', '"destructiveHint": False,\n                "openWorldHint"'),
    ('if name in tools:', 'if False:'),
    ('if "inputSchema" not in t or not isinstance(t["inputSchema"], dict):', 'if "inputSchema" not in t:'),
    ('if h in HINT_DEFAULT and not isinstance(v, bool):', 'if False:'),
    ('if cat == "Cf" or', 'if cat == "Zs" or'),
    ('(cat == "Cc" and ch not in "\\n\\t\\r")', '(cat == "Cc")'),
    ('(cat == "Cc" and ch not in', '(cat == "Cx" and ch not in'),
    ('if now["sha256"] == e["sha256"]:', 'if now["fields"].get("description") == e["fields"].get("description"):'),
    ('changed = ["<other>"]', 'continue'),
    ('if e["hints"][h] == old_v and now["hints"][h] == new_v:', 'if e["hints"][h] == old_v and now["hints"][h] == new_v and h != "destructiveHint":'),
    ('add("REMOVED_TOOL", s, n, "pinned tool not served now")', 'pass'),
    ('add("REMOVED_SERVER", s, None, "pinned server not served now")', 'pass'),
    ('add("UNPINNED_SERVER", s, None', 'None and add("UNPINNED_SERVER", s, None'),
    ('add("NEW_TOOL", s, n, "not in lock")', 'pass'),
    ('raise BadInput(f"{s}/{n}{p}: hidden characters; refuse to pin")', 'pass'),
    ('not HEX64.match(e["sha256"])', 'False'),
    ('set(hi) != set(HINT_DEFAULT)', 'False'),
    ('return 1 if f else 0', 'return 0'),
    ('doc.get("pin_gate") not in READS', 'False'),
    ('READS = ("1.0", "1.1")', 'READS = ("1.1",)'),
    ('if not set(ss) <= set(approved.get(n, [])):', 'if not approved.get(n):'),
    ('if not set(ss) <= set(approved.get(n, [])):', 'if False:'),
    ('return {n: sorted(ss) for n, ss in own.items() if len(ss) > 1}', 'return {n: sorted(ss) for n, ss in own.items() if len(ss) > 2}'),
    ('if sh != owners_of(doc["servers"]):', 'if False:'),
    ('        if "shadowed" in doc:\n            raise', '        if False:\n            raise'),
    ('f = check(lock, cur, approved)', 'f = check(lock, cur)'),
    ('for p, txt in strings(t):\n                hc', 'for p, txt in [("/description", t.get("description", ""))]:\n                hc'),
]


def main():
    tests = os.path.join(HERE, "test_pin_gate.py")
    survived = 0
    for i, (old, new) in enumerate(MUTANTS, 1):
        if SRC.count(old) != 1:
            print(f"mutant {i}: pattern not found exactly once: {old[:50]!r}")
            return 2
        d = tempfile.mkdtemp()
        try:
            mp = os.path.join(d, "pin_gate.py")
            with open(mp, "w", encoding="utf-8") as f:
                f.write(SRC.replace(old, new))
            r = subprocess.run([sys.executable, "-B", tests], capture_output=True,
                               env=dict(os.environ, PIN_GATE=mp), timeout=300)
            caught = r.returncode != 0
        finally:
            shutil.rmtree(d)
        survived += not caught
        print(f"mutant {i:2}: {'caught' if caught else 'SURVIVED'}  {old.splitlines()[0][:60]}")
    print(f"{len(MUTANTS) - survived}/{len(MUTANTS)} caught")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
