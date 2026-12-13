"""Tests for effect-gate. They read only exit codes and --json fields, never printed summaries.
Expected values are a hand-written table, not taken from the gate's output."""
import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.path.join(HERE, "effect_gate.py")
EX = os.path.join(HERE, "examples")

# scenario -> (effects, acked, set of violation codes), per example adapter
EXPECTED = {
    "full": {
        "clean": (1, True, set()), "crash_once": (1, True, set()), "lost_once": (1, True, set()),
        "lost_always": (1, False, set()), "crash_always": (0, False, set()), "duplicate": (1, True, set()),
    },
    "naive": {
        "clean": (1, True, set()), "crash_once": (1, True, set()),
        "lost_once": (2, True, {"DUPLICATE_EFFECT"}),
        "lost_always": (3, False, {"DUPLICATE_EFFECT", "AMBIGUOUS"}),
        "crash_always": (0, False, {"AMBIGUOUS"}),
        "duplicate": (2, True, {"DUPLICATE_EFFECT"}),
    },
    "idem_only": {
        "clean": (1, True, set()), "crash_once": (1, True, set()), "lost_once": (1, True, set()),
        "lost_always": (1, False, {"AMBIGUOUS"}), "crash_always": (0, False, {"AMBIGUOUS"}),
        "duplicate": (1, True, set()),
    },
    "liar": {
        "clean": (1, True, set()), "crash_once": (1, True, set()), "lost_once": (1, True, set()),
        "lost_always": (1, False, set()), "crash_always": (0, False, {"WRONG_STATUS"}),
        "duplicate": (1, True, set()),
    },
    "fake_ack": {
        "clean": (1, True, set()), "crash_once": (0, True, {"ACK_WITHOUT_EFFECT"}),
        "lost_once": (1, True, {"ACK_ID_MISMATCH"}), "lost_always": (1, True, {"ACK_ID_MISMATCH"}),
        "crash_always": (0, True, {"ACK_WITHOUT_EFFECT"}), "duplicate": (1, True, set()),
    },
}


def run(*args):
    p = subprocess.run([sys.executable, "-B", GATE, *args], capture_output=True, text=True, timeout=60)
    return p.returncode, p.stdout, p.stderr


def run_json(path, *extra):
    code, out, err = run(path, "--json", *extra)
    return code, (json.loads(out) if out.strip() else None), err


class Examples(unittest.TestCase):
    def check(self, name, want_exit):
        code, data, _ = run_json(os.path.join(EX, name + ".py"))
        self.assertEqual(code, want_exit)
        got = {r["name"]: (r["effects"], r["acked"], {v["code"] for v in r["violations"]}) for r in data["scenarios"]}
        self.assertEqual(got, EXPECTED[name])
        self.assertEqual(data["verdict"], "PASS" if want_exit == 0 else "FAIL")

    def test_full_passes(self): self.check("full", 0)
    def test_naive_duplicates(self): self.check("naive", 1)
    def test_idem_only_is_not_recovery(self): self.check("idem_only", 1)
    def test_liar_status_caught(self): self.check("liar", 1)
    def test_fake_ack_caught(self): self.check("fake_ack", 1)

    def test_idem_only_passes_without_recovery_requirement(self):
        code, data, _ = run_json(os.path.join(EX, "idem_only.py"), "--no-require-recovery")
        self.assertEqual(code, 0)
        self.assertFalse(data["require_recovery"])

    def test_no_require_recovery_does_not_hide_duplicates(self):
        code, data, _ = run_json(os.path.join(EX, "naive.py"), "--no-require-recovery")
        self.assertEqual(code, 1)
        codes = {v["code"] for r in data["scenarios"] for v in r["violations"]}
        self.assertEqual(codes, {"DUPLICATE_EFFECT"})

    def test_scenario_filter(self):
        code, data, _ = run_json(os.path.join(EX, "naive.py"), "--scenario", "clean", "--scenario", "crash_once")
        self.assertEqual(code, 0)
        self.assertEqual([r["name"] for r in data["scenarios"]], ["clean", "crash_once"])

    def test_text_mode_exit_code_matches_json(self):
        for name, want in (("full", 0), ("naive", 1)):
            self.assertEqual(run(os.path.join(EX, name + ".py"))[0], want)


class Adversarial(unittest.TestCase):
    def tmp_adapter(self, body):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "a.py")
        with open(path, "w") as f:
            f.write(body)
        return path

    def test_bad_result_type(self):
        code, data, _ = run_json(self.tmp_adapter("def submit(t,a,x):\n    t.charge(x, idem_key=a)\n    return 'ok'\n"))
        self.assertEqual(code, 1)
        self.assertIn("BAD_RESULT", {v["code"] for r in data["scenarios"] for v in r["violations"]})

    def test_non_transport_exception(self):
        code, data, _ = run_json(self.tmp_adapter("def submit(t,a,x):\n    raise ValueError('boom')\n"), "--scenario", "clean")
        self.assertEqual(code, 1)
        self.assertEqual([v["code"] for v in data["scenarios"][0]["violations"]], ["ADAPTER_ERROR"])

    def test_status_raises(self):
        body = "def submit(t,a,x):\n    return t.charge(x, idem_key=a)\ndef status(t,a):\n    raise KeyError(a)\n"
        code, data, _ = run_json(self.tmp_adapter(body), "--scenario", "crash_always")
        self.assertEqual(code, 1)
        self.assertEqual([v["code"] for v in data["scenarios"][0]["violations"]], ["ADAPTER_ERROR"])

    def test_status_garbage(self):
        body = "def submit(t,a,x):\n    return t.charge(x, idem_key=a)\ndef status(t,a):\n    return 'probably'\n"
        code, data, _ = run_json(self.tmp_adapter(body), "--scenario", "crash_always")
        self.assertEqual(code, 1)
        self.assertEqual([v["code"] for v in data["scenarios"][0]["violations"]], ["BAD_RESULT"])

    def test_status_unknown_is_ambiguous(self):
        body = "def submit(t,a,x):\n    return t.charge(x, idem_key=a)\ndef status(t,a):\n    return 'unknown'\n"
        code, data, _ = run_json(self.tmp_adapter(body), "--scenario", "lost_always")
        self.assertEqual(code, 1)
        self.assertEqual([v["code"] for v in data["scenarios"][0]["violations"]], ["AMBIGUOUS"])

    def test_wrong_key_still_duplicates(self):
        # a fresh key per attempt defeats idempotency
        body = "import itertools\nc=itertools.count()\ndef submit(t,a,x):\n    return t.charge(x, idem_key=a+str(next(c)))\n"
        code, data, _ = run_json(self.tmp_adapter(body), "--scenario", "lost_once")
        self.assertEqual(code, 1)
        self.assertEqual(data["scenarios"][0]["effects"], 2)


class BadInput(unittest.TestCase):
    def bad(self, *args):
        code, out, err = run(*args)
        self.assertEqual(code, 2, (out, err))
        self.assertEqual(out, "")

    def write(self, body, name="a.py"):
        d = tempfile.mkdtemp()
        p = os.path.join(d, name)
        with open(p, "w") as f:
            f.write(body)
        return p

    def test_missing_file(self): self.bad("/nonexistent/adapter.py")
    def test_no_submit(self): self.bad(self.write("x = 1\n"))
    def test_submit_not_callable(self): self.bad(self.write("submit = 3\n"))
    def test_status_not_callable(self): self.bad(self.write("def submit(t,a,x): pass\nstatus = 'done'\n"))
    def test_syntax_error(self): self.bad(self.write("def submit(:\n"))
    def test_import_raises(self): self.bad(self.write("raise RuntimeError('at import')\n"))
    def test_not_python_extension(self): self.bad(self.write("def submit(t,a,x): pass\n", "a.txt"))
    def test_unknown_scenario(self): self.bad(os.path.join(EX, "full.py"), "--scenario", "nope")


if __name__ == "__main__":
    unittest.main()
