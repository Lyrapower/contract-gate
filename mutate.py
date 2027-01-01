#!/usr/bin/env python3
"""Mutation check for contract_gate.py: every mutant must make the test suite fail.
Each mutant is written into a fresh copy of the repository (contract_gate.py, tests/, examples/,
and pin-gate/, which tests/test_review_catalog.py runs)
and the suite runs there with python3 -B -m unittest. Exit 0 only if every mutant is caught and the
unmutated copy passes. Judges the test run's exit code only."""
import os, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "contract_gate.py"), encoding="utf-8").read()
MUTANTS = [
    # schema subset (R2/R5)
    ("bool counts as integer", 'isinstance(v, int) and not isinstance(v, bool),\n    "number"', 'isinstance(v, int),\n    "number"'),
    ("bool counts as number", 'isinstance(v, (int, float)) and not isinstance(v, bool),\n    "boolean"', 'isinstance(v, (int, float)),\n    "boolean"'),
    ("type check off", "if not any(TYPES[x](value) for x in ts):", "if False:"),
    ("enum off", 'if "enum" in schema and value not in schema["enum"]:', "if False:"),
    ("minimum inclusive flipped", 'value < schema["minimum"]', 'value <= schema["minimum"]'),
    ("maximum off", 'if "maximum" in schema and value > schema["maximum"]:', "if False:"),
    ("minLength off", 'if isinstance(value, str) and "minLength" in schema and len(value) < schema["minLength"]:', "if False:"),
    ("required off", "            if k not in value:\n", "            if False:\n"),
    ("nested properties unchecked", '                errs.extend(check_schema(v, props[k], "%s.%s" % (path, k)))\n', "                pass\n"),
    ("extra fields allowed", 'elif schema.get("additionalProperties", True) is False:', "elif False:"),
    ("array items unchecked", '            errs.extend(check_schema(v, schema["items"], "%s[%d]" % (path, i)))\n', "            pass\n"),
    ("unknown schema type accepted", "            if x not in TYPES:\n", "            if False:\n"),
    # C1 lint
    ("missing field not linted", '                out.append(("C1", name, "missing %s', '                0 and out.append(("C1", name, "missing %s'),
    ("bad side_effect accepted", 'if "side_effect" in c and c["side_effect"] not in SIDE_EFFECTS:', "if False:"),
    ("non-bool idempotent accepted", 'if "idempotent" in c and not isinstance(c["idempotent"], bool):', "if False:"),
    ("unknown verifier accepted", 'if v not in contracts["tools"]:', "if False:"),
    # trace loading (exit 2)
    ("non-object args accepted", 'if not isinstance(rec.get("args", {}), dict):', "if False:"),
    ("non-object result accepted", 'if not isinstance(rec.get("result", {}), dict):', "if False:"),
    ("duplicate call_id accepted", "if len(ids) != len(set(ids)):", "if False:"),
    ("NaN accepted", "if not math.isfinite(value):", "if False:"),
    ("blank tool accepted", 'not _token(rec.get("tool"))', 'not rec.get("tool")'),
    # R1/R3
    ("unknown tool skipped silently", '            v.append(("R1", cid, "unknown tool %r" % name))\n', ""),
    ("R3 off", "if needs_yes and not _token(yes):", "if False:"),
    ("blank confirmed_by accepted", "if needs_yes and not _token(yes):", "if needs_yes and not yes:"),
    ("irreversible needs no confirmation by default", 'con.get("requires_confirmation", eff == "irreversible")', 'con.get("requires_confirmation", False)'),
    # R4
    ("R4 repeat off", "            if bad is not None:\n", "            if False:\n"),
    ("blank key counts as shared", "if not _token(key) or key != pkey", "if key != pkey"),
    ("retry check off", "elif retry is not None and (", "elif False and ("),
    ("idempotent tools also checked", 'if eff in WRITE_EFFECTS and not con.get("idempotent"):', 'if eff in WRITE_EFFECTS:'),
    # R5/R6
    ("R5 off", '            for e in output_errors:\n                v.append(("R5", cid, e))\n', "            pass\n"),
    ("R6 off", "            if hit:\n", "            if False:\n"),
    # R7
    ("R7 never reported", '        v.append(("R7", pid,', '        0 and v.append(("R7", pid,'),
    ("verify by any tool", "if pid in pending_verify and name in pending_verify[pid][1]:", "if pid in pending_verify:"),
    ("failed verify counts", "if out_field and ok and not input_errors and not output_errors:", "if out_field and not input_errors and not output_errors:"),
    ("verify of stale write counts", "                latest_write[outp] = cid\n", "                latest_write.setdefault(outp, cid)\n"),
    # number spelling in args
    ("5 and 5.0 are different args", "if isinstance(value, float) and value.is_integer():", "if False:"),
    ("numbers inside objects not folded", "return {k: _plain(x) for k, x in value.items()}", "return value"),
    ("numbers inside lists not folded", "return [_plain(x) for x in value]", "return value"),
    # R8
    ("R8 off", "if first_args != k[1] and not bad_retry:", "if False:"),
    ("R8 repeats R4", "if first_args != k[1] and not bad_retry:", "if first_args != k[1]:"),
    ("R8 flags every shared key", "if first_args != k[1] and not bad_retry:", "if pid != cid and not bad_retry:"),
    ("R8 key owned by last use", "pid, first_args = key_owner.setdefault((name, key), (cid, k[1]))",
     "pid, first_args = key_owner.get((name, key), (cid, k[1])); key_owner[(name, key)] = (cid, k[1])"),
    ("R8 key shared across tools", "key_owner.setdefault((name, key), (cid, k[1]))", "key_owner.setdefault(key, (cid, k[1]))"),
    ("R8 blank key counts", "if eff in WRITE_EFFECTS and _token(key):", "if eff in WRITE_EFFECTS and isinstance(key, str):"),
    ("R8 also on reads", "if eff in WRITE_EFFECTS and _token(key):", "if _token(key):"),
    ("R8 skips idempotent writes", "if eff in WRITE_EFFECTS and _token(key):", 'if eff in WRITE_EFFECTS and _token(key) and not con.get("idempotent"):'),
    # R9
    ("R9 off", "if action != k and not (reuse and shared) and not bad_retry:", "if False:"),
    ("R9 repeats R4", "if action != k and not (reuse and shared) and not bad_retry:", "if action != k and not (reuse and shared):"),
    ("R9 flags retries", "if action != k and not (reuse and shared) and not bad_retry:", "if pid != cid and not (reuse and shared) and not bad_retry:"),
    ("R9 ignores the tool", "if action != k and not (reuse and shared) and not bad_retry:", "if action[1] != k[1] and not (reuse and shared) and not bad_retry:"),
    ("R9 ignores the args", "if action != k and not (reuse and shared) and not bad_retry:", "if action[0] != k[0] and not (reuse and shared) and not bad_retry:"),
    ("R9 one contract is enough", "not (reuse and shared)", "not (reuse or shared)"),
    ("R9 only the later contract counts", "not (reuse and shared)", "not reuse"),
    ("R9 only the first contract counts", "not (reuse and shared)", "not shared"),
    ("R9 reuse allowed by default", 'reuse = con.get("confirmation_reuse", False)', 'reuse = con.get("confirmation_reuse", True)'),
    ("R9 confirmation owned by last use", "pid, action, shared = approved.setdefault(yes, (cid, k, reuse))",
     "pid, action, shared = approved.get(yes, (cid, k, reuse)); approved[yes] = (cid, k, reuse)"),
    ("R9 on tools that need no yes", "if needs_yes and _token(yes):", "if _token(yes):"),
    ("bad retry not remembered", "bad_retry = True", "bad_retry = False"),
    ("non-bool confirmation_reuse accepted", 'if not isinstance(c.get("confirmation_reuse", False), bool):', "if False:"),
    # exit codes
    ("deep nesting exits 1", '        print("input error: nested too deeply", file=sys.stderr)\n        return 2', '        return 1'),
    ("violations exit 0", "    return 1 if viol else 0", "    return 0"),
    ("lint failure exit 1", '            print("contracts incomplete; refusing to check trace (exit 2)", file=sys.stderr)\n            return 2', '            print("contracts incomplete; refusing to check trace (exit 2)", file=sys.stderr)\n            return 1'),
    ("input error exit 1", '        print("input error: %s" % e, file=sys.stderr)\n        return 2', '        print("input error: %s" % e, file=sys.stderr)\n        return 1'),
]


def run_suite(root):
    r = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"],
                       cwd=root, capture_output=True)
    return r.returncode


def copy_repo(dst, src_text):
    for d in ("tests", "examples", "pin-gate"):
        shutil.copytree(os.path.join(HERE, d), os.path.join(dst, d))
    with open(os.path.join(dst, "contract_gate.py"), "w", encoding="utf-8") as f:
        f.write(src_text)


def main():
    with tempfile.TemporaryDirectory() as td:
        base = os.path.join(td, "base")
        copy_repo(base, SRC)
        if run_suite(base) != 0:
            print("unmutated copy fails its own tests"); return 2
    survived = []
    for name, old, new in MUTANTS:
        if SRC.count(old) != 1:
            print(f"BAD MUTANT (pattern count {SRC.count(old)}): {name}"); return 2

    def is_caught(mutant):
        with tempfile.TemporaryDirectory() as td:
            copy_repo(td, SRC.replace(mutant[1], mutant[2]))
            return run_suite(td) != 0

    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        results = list(pool.map(is_caught, MUTANTS))
    for (name, _, _), caught in zip(MUTANTS, results):
        print(f"{'caught  ' if caught else 'SURVIVED'} {name}")
        if not caught:
            survived.append(name)
    print(f"{len(MUTANTS) - len(survived)}/{len(MUTANTS)} caught")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
