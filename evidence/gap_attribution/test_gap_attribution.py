#!/usr/bin/env python3
"""Tests for gap_attribution.py against a contract-gate checkout (CG_REPO, default: this repository).
Each case works on a trimmed copy (3-4 mutants) so it runs in seconds. Reads exit codes and
--json fields only."""
import ast, json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "gap_attribution.py")
REPO = os.environ.get("CG_REPO") or os.path.abspath(os.path.join(HERE, "..", ".."))
KEEP = ["bool counts as integer", "minLength off", "enum off"]   # 2 first-round survivors + 1 caught


def trimmed(dst, keep=KEEP, drop_tests=(), add_test=None, extra_mutant=None, break_src=False):
    shutil.copytree(REPO, dst, ignore=shutil.ignore_patterns(".git"))
    mp = os.path.join(dst, "mutate.py")
    text = open(mp, encoding="utf-8").read()
    tree = ast.parse(text)
    node = next(n for n in tree.body if isinstance(n, ast.Assign)
                and any(getattr(t, "id", None) == "MUTANTS" for t in n.targets))
    muts = [m for m in ast.literal_eval(node.value) if m[0] in keep]
    assert len(muts) == len(keep), "fixture mutant names drifted"
    if extra_mutant:
        muts.append(extra_mutant)
    lines = text.splitlines(keepends=True)
    lines[node.lineno - 1:node.end_lineno] = ["MUTANTS = %r\n" % (muts,)]
    with open(mp, "w", encoding="utf-8") as f:
        f.write("".join(lines))
    gp = os.path.join(dst, "tests", "test_mutation_gaps.py")
    g = open(gp, encoding="utf-8").read()
    gtree = ast.parse(g)
    glines = g.splitlines(keepends=True)
    # a dropped test is renamed so unittest no longer collects it (keeps the class body valid)
    for c in gtree.body:
        if isinstance(c, ast.ClassDef):
            for f in c.body:
                if isinstance(f, ast.FunctionDef) and f.name in drop_tests:
                    i = f.lineno - 1
                    glines[i] = glines[i].replace("def " + f.name, "def _dropped_" + f.name, 1)
    g = "".join(glines)
    if add_test:
        g += "\n\nclass Extra(unittest.TestCase):\n    def test_noop(self):\n        self.assertTrue(True)\n"
    with open(gp, "w", encoding="utf-8") as f:
        f.write(g)
    if break_src:
        sp = os.path.join(dst, "contract_gate.py")
        s = open(sp, encoding="utf-8").read()
        with open(sp, "w", encoding="utf-8") as f:
            f.write(s.replace("    return 1 if viol else 0", "    return 0", 1))
    return dst


def run(*args):
    r = subprocess.run([sys.executable, "-I", "-B", TOOL, *args], capture_output=True, text=True,
                       timeout=600)
    return r


@unittest.skipUnless(REPO and os.path.isfile(os.path.join(REPO or "", "mutate.py")),
                     "set CG_REPO to a contract-gate checkout")
class Attribution(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def res(self, repo):
        out = os.path.join(self.d, "r.json")
        r = run(repo, "--json", out)
        if not os.path.exists(out):
            return r.returncode, None
        with open(out, encoding="utf-8") as f:
            return r.returncode, json.load(f)

    # all gap tests that are not relevant to the kept survivors must be dropped,
    # otherwise they are (correctly) reported as killing nothing
    OTHERS = ["test_minimum_is_inclusive", "test_array_items_are_checked",
              "test_unknown_schema_type_is_bad_input", "test_unknown_side_effect",
              "test_idempotent_must_be_boolean", "test_verify_with_unknown_tool",
              "test_blank_tool_name_is_bad_input", "test_blank_idempotency_key_is_not_shared",
              "test_idempotent_write_may_repeat", "test_only_declared_verifier_discharges_write"]

    def test_pass_diagonal(self):
        repo = trimmed(os.path.join(self.d, "r"), drop_tests=self.OTHERS)
        code, res = self.res(repo)
        self.assertEqual((code, res["verdict"]), (0, "PASS"))
        self.assertEqual(res["first_round_survivors"], ["bool counts as integer", "minLength off"])
        self.assertEqual(res["full_round_survivors"], [])
        self.assertEqual([k.split(".")[-1] for k in res["matrix"]["minLength off"]], ["test_min_length"])

    def test_dropped_gap_test_leaves_survivor_uncovered(self):
        repo = trimmed(os.path.join(self.d, "r"), drop_tests=self.OTHERS + ["test_min_length"])
        code, res = self.res(repo)
        self.assertEqual(code, 1)
        self.assertEqual(res["matrix"]["minLength off"], [])
        self.assertIn("minLength off", res["full_round_survivors"])

    def test_useless_gap_test_is_reported(self):
        repo = trimmed(os.path.join(self.d, "r"), drop_tests=self.OTHERS, add_test=True)
        code, res = self.res(repo)
        self.assertEqual(code, 1)
        self.assertTrue(any("Extra.test_noop" in p for p in res["problems"]))

    def test_unrelated_gap_tests_are_reported(self):
        repo = trimmed(os.path.join(self.d, "r"))          # keep all 12 gap tests, 2 survivors
        code, res = self.res(repo)
        self.assertEqual(code, 1)
        self.assertEqual(sum("kills no first-round survivor" in p for p in res["problems"]), 10)

    def test_equivalent_mutant_survives_full_round(self):
        eq = ("equivalent", "    return 1 if viol else 0", "    return 1 if viol else 0 if True else 0")
        repo = trimmed(os.path.join(self.d, "r"), drop_tests=self.OTHERS, extra_mutant=eq)
        code, res = self.res(repo)
        self.assertEqual(code, 1)
        self.assertEqual(res["full_round_survivors"], ["equivalent"])

    def test_broken_source_fails_before_any_mutant(self):
        repo = trimmed(os.path.join(self.d, "r"), drop_tests=self.OTHERS, break_src=True)
        code, res = self.res(repo)
        self.assertEqual((code, res["problems"]), (1, ["unmutated copy fails its own tests"]))

    def test_bad_inputs(self):
        self.assertEqual(run().returncode, 2)
        self.assertEqual(run(os.path.join(self.d, "nope")).returncode, 2)
        self.assertEqual(run(REPO, "--gap").returncode, 2)
        self.assertEqual(run(REPO, "--gap", "tests/none.py").returncode, 2)
        self.assertEqual(run(REPO, "--gap", "mutate.py").returncode, 2)
        bad = trimmed(os.path.join(self.d, "b"), drop_tests=self.OTHERS)
        mp = os.path.join(bad, "mutate.py")
        with open(mp, "w") as f:
            f.write("print('no list')\n")
        self.assertEqual(run(bad).returncode, 2)
        pat = trimmed(os.path.join(self.d, "p"), drop_tests=self.OTHERS,
                      extra_mutant=("gone", "this text is not in the source", "x"))
        self.assertEqual(run(pat).returncode, 2)
        syn = trimmed(os.path.join(self.d, "s"), drop_tests=self.OTHERS)
        with open(os.path.join(syn, "tests", "test_mutation_gaps.py"), "a") as f:
            f.write("\ndef broken(:\n")
        self.assertEqual(run(syn).returncode, 2)

    def test_repo_is_not_written(self):
        repo = trimmed(os.path.join(self.d, "r"), drop_tests=self.OTHERS)
        before = {p: os.stat(os.path.join(dp, p)).st_mtime_ns
                  for dp, _, fs in os.walk(repo) for p in fs}
        self.res(repo)
        after = {p: os.stat(os.path.join(dp, p)).st_mtime_ns
                 for dp, _, fs in os.walk(repo) for p in fs}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main(verbosity=1)
