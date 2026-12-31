#!/usr/bin/env python3
"""gap_attribution 1.0: show which added test kills which first-round survivor.

  python3 -B gap_attribution.py REPO [--gap tests/test_mutation_gaps.py] [--json OUT.json]

REPO is a contract-gate checkout with mutate.py, contract_gate.py, tests/, examples/.
Steps, all on temporary copies (REPO is never written):
  1. first round: run every mutant against tests/ WITHOUT the gap file -> survivors S.
  2. full round:  run every mutant against all of tests/ -> must be 0 survivors.
  3. matrix:      for each survivor in S and each test in the gap file, run that single
                  test against that mutant; "kills" = the test fails.
Exit 0: unmutated copy passes, full round has 0 survivors, every survivor in S is killed by
        at least one gap test, and every gap test kills at least one survivor.
Exit 1: one of those claims is false (printed).  Exit 2: bad input.
Standard library only. Judges unittest exit codes only.
"""
import ast, json, os, shutil, subprocess, sys, tempfile

VERSION = "1.0"


class BadInput(Exception):
    pass


def load_mutants(repo):
    path = os.path.join(repo, "mutate.py")
    try:
        tree = ast.parse(open(path, encoding="utf-8").read())
    except OSError:
        raise BadInput("no mutate.py in %s" % repo)
    except SyntaxError as e:
        raise BadInput("mutate.py does not parse: %s" % e.msg)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "MUTANTS" for t in node.targets):
            try:
                muts = ast.literal_eval(node.value)
            except ValueError:
                raise BadInput("MUTANTS is not a literal list")
            if not muts or not all(isinstance(m, tuple) and len(m) == 3 for m in muts):
                raise BadInput("MUTANTS must be a non-empty list of (name, old, new)")
            return muts
    raise BadInput("mutate.py has no MUTANTS list")


def gap_tests(gap_path):
    try:
        tree = ast.parse(open(gap_path, encoding="utf-8").read())
    except OSError:
        raise BadInput("cannot read gap file %s" % gap_path)
    except SyntaxError as e:
        raise BadInput("gap file does not parse: %s" % e.msg)
    mod = os.path.splitext(os.path.basename(gap_path))[0]
    out = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for f in node.body:
                if isinstance(f, ast.FunctionDef) and f.name.startswith("test"):
                    out.append("%s.%s.%s" % (mod, node.name, f.name))
    if not out:
        raise BadInput("gap file has no test methods")
    return out


def make_copy(repo, dst, src_text, drop=None):
    # The base test suite includes the catalog-review tests, which execute
    # pin-gate/review.py from the checkout. Keep that runtime dependency in
    # each temporary mutant copy; otherwise the unmutated preflight fails
    # before attribution starts.
    for d in ("tests", "examples", "pin-gate"):
        shutil.copytree(os.path.join(repo, d), os.path.join(dst, d))
    if drop:
        os.remove(os.path.join(dst, "tests", drop))
    with open(os.path.join(dst, "contract_gate.py"), "w", encoding="utf-8") as f:
        f.write(src_text)


def suite_fails(root, test_id=None):
    if test_id:
        cmd = [sys.executable, "-B", "-m", "unittest", test_id]
        cwd = os.path.join(root, "tests")
    else:
        cmd = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"]
        cwd = root
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=300)
    return r.returncode != 0


def survivors(repo, src, muts, drop):
    out = []
    for name, old, new in muts:
        if src.count(old) != 1:
            raise BadInput("mutant %r: pattern found %d times" % (name, src.count(old)))
        with tempfile.TemporaryDirectory() as td:
            make_copy(repo, td, src.replace(old, new), drop)
            if not suite_fails(td):
                out.append(name)
    return out


def run(repo, gap_rel):
    src_path = os.path.join(repo, "contract_gate.py")
    if not os.path.isfile(src_path) or not os.path.isdir(os.path.join(repo, "tests")):
        raise BadInput("%s is not a contract-gate checkout" % repo)
    gap_path = os.path.join(repo, gap_rel)
    if os.path.dirname(os.path.normpath(gap_rel)) != "tests":
        raise BadInput("--gap must be a file directly under tests/")
    src = open(src_path, encoding="utf-8").read()
    muts = load_mutants(repo)
    tests = gap_tests(gap_path)
    gap_file = os.path.basename(gap_path)
    with tempfile.TemporaryDirectory() as td:
        make_copy(repo, td, src)
        if suite_fails(td):
            return {"verdict": "FAIL", "problems": ["unmutated copy fails its own tests"]}
    first = survivors(repo, src, muts, drop=gap_file)
    full = survivors(repo, src, muts, drop=None)
    by_name = {m[0]: m for m in muts}
    matrix = {}
    for s in first:
        _, old, new = by_name[s]
        matrix[s] = []
        for t in tests:
            with tempfile.TemporaryDirectory() as td:
                make_copy(repo, td, src.replace(old, new))
                if suite_fails(td, t):
                    matrix[s].append(t)
    problems = []
    if full:
        problems.append("full round still has survivors: %s" % ", ".join(full))
    for s, ks in matrix.items():
        if not ks:
            problems.append("survivor not killed by any gap test: %s" % s)
    killers = {t for ks in matrix.values() for t in ks}
    for t in tests:
        if t not in killers:
            problems.append("gap test kills no first-round survivor: %s" % t)
    return {"gap_attribution": VERSION, "verdict": "FAIL" if problems else "PASS",
            "mutants": len(muts), "first_round_caught": len(muts) - len(first),
            "first_round_survivors": first, "full_round_survivors": full,
            "gap_tests": tests, "matrix": matrix, "problems": problems}


def main(argv):
    args, gap, out = [], "tests/test_mutation_gaps.py", None
    it = iter(argv)
    try:
        for a in it:
            if a == "--gap":
                gap = next(it)
            elif a == "--json":
                out = next(it)
            else:
                args.append(a)
        if len(args) != 1:
            raise BadInput("usage: gap_attribution.py REPO [--gap tests/FILE.py] [--json OUT]")
        res = run(args[0], gap)
    except StopIteration:
        print("BAD INPUT: option needs a value", file=sys.stderr)
        return 2
    except BadInput as e:
        print("BAD INPUT: %s" % e, file=sys.stderr)
        return 2
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1)
            f.write("\n")
    if "mutants" in res:
        print("first round: %d/%d caught; full round survivors: %d"
              % (res["first_round_caught"], res["mutants"], len(res["full_round_survivors"])))
        for s, ks in res["matrix"].items():
            short = [k.split(".")[-1] for k in ks]
            print("  %-48s killed by %s" % (s, ", ".join(short) or "NOTHING"))
    for p in res["problems"]:
        print("PROBLEM: " + p)
    print(res["verdict"])
    return 1 if res["problems"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
