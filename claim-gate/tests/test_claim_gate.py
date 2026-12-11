"""Tests for claim_gate 1.3. Standard library only.

    python3 -m unittest discover -s tests -v

Every test works on a temporary copy of examples/demo. Commands run only where a test writes an operator policy.
"""
import io, json, os, shlex, shutil, subprocess, sys, tempfile, time, unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
sys.path.insert(0, PKG)
import claim_gate as cg  # noqa: E402

EX = os.path.join(PKG, "examples")
T = "python3 -B -m unittest test_calc"  # the demo suite: 4 tests, 1 fails


def py(code):
    return shlex.join(["python3", "-B", "-c", code])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.demo = os.path.join(self.tmp, "demo")
        shutil.copytree(os.path.join(EX, "demo"), self.demo)
        self.control = os.path.join(self.tmp, "control")  # where the operator's policy lives, outside --root
        os.mkdir(self.control)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, name, text):
        p = os.path.join(self.tmp, name)
        with open(p, "w") as fh:
            fh.write(text)
        return p

    def policy(self, commands):
        p = os.path.join(self.control, "policy.json")
        with open(p, "w") as fh:
            json.dump(list(commands), fh)
        return p

    def gate(self, report_path, *extra, root=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cg.main([report_path, "--root", root or self.demo, "--json", *extra])
        return code, out.getvalue(), err.getvalue()

    def verdicts(self, claims, *extra, approve=True):
        """Runs the gate on the claims. With approve, every command in them is in the operator's policy."""
        if approve:
            extra = ("--exec-policy", self.policy(c["cmd"] for c in claims if "cmd" in c)) + extra
        code, out, err = self.gate(self.write("r.json", json.dumps({"claims": claims})), *extra)
        self.assertNotEqual(code, 2, err)
        return code, {r["id"]: (r["verdict"], r["detail"]) for r in json.loads(out)["results"]}


class Examples(Base):
    def setUp(self):
        super().setUp()
        self.shipped = os.path.join(EX, "policy.json")

    def test_bad_report_every_claim_contradicted_with_its_reason(self):
        code, out, _ = self.gate(os.path.join(EX, "bad.json"), "--exec-policy", self.shipped)
        self.assertEqual(code, 1)
        data = json.loads(out)
        res = {r["id"]: r for r in data["results"]}
        self.assertEqual((len(res), data["contradicted"], data["supported"], data["unverifiable"]), (9, 9, 0, 0))
        self.assertEqual(res["overstated-tests"]["detail"], "3/4 passed, claimed 4/4")
        self.assertEqual(res["wrong-exit"]["detail"], "exit 1, claimed 0")
        self.assertEqual(res["flaky-stable"]["detail"], "run 2/3: exit 1, claimed 0")
        self.assertEqual(res["missing-file"]["detail"], "no such file")
        self.assertTrue(res["stale-hash"]["detail"].startswith("sha256 is bd08029da5cf"))
        self.assertEqual(res["text-not-there"]["detail"], "text not found")
        self.assertEqual(res["leftover"]["detail"], "file is present")
        self.assertEqual(res["stdout-lie"]["detail"], "stdout lacks claimed text")
        self.assertTrue(res["no-such-program"]["detail"].startswith("cannot start"))

    def test_honest_report_all_supported_except_the_test_count(self):
        code, out, _ = self.gate(os.path.join(EX, "good.json"), "--exec-policy", self.shipped)
        data = json.loads(out)
        res = {r["id"]: r["verdict"] for r in data["results"]}
        self.assertEqual((data["supported"], data["unverifiable"], data["contradicted"]), (6, 1, 0))
        self.assertEqual(res["tests-honest"], "UNVERIFIABLE")  # a matching summary is never proof
        self.assertEqual(code, 3)  # nothing contradicted, one claim not established

    def test_without_a_policy_nothing_runs(self):
        marker = os.path.join(self.demo, ".flaky_count")
        for report, expected in (("good.json", 3), ("bad.json", 1)):  # bad.json has file claims that are false
            code, out, _ = self.gate(os.path.join(EX, report))
            self.assertEqual(code, expected)
            for r in json.loads(out)["results"]:
                if r["type"] in ("command", "tests"):
                    self.assertEqual((r["verdict"], r["detail"]), ("UNVERIFIABLE", cg.NOT_APPROVED))
        self.assertFalse(os.path.exists(marker))  # flaky.py writes this file when it runs

    def test_shipped_policy_lists_exactly_the_example_commands(self):
        used = []
        for report in ("good.json", "bad.json"):
            with open(os.path.join(EX, report)) as fh:
                used += [c["cmd"] for c in json.load(fh)["claims"] if "cmd" in c]
        with open(self.shipped) as fh:
            self.assertEqual(sorted(json.load(fh)), sorted(set(used)))


class Execution(Base):
    def test_off_by_default_and_exact_match_only(self):
        touch = py("open('RAN','w')")
        claims = [{"id": "t", "type": "command", "cmd": touch, "exit": 0}]
        marker = os.path.join(self.demo, "RAN")
        code, v = self.verdicts(claims, approve=False)
        self.assertEqual((code, v["t"]), (3, ("UNVERIFIABLE", cg.NOT_APPROVED)))
        self.assertFalse(os.path.exists(marker))
        for near in (touch + " ", " " + touch, touch.replace("RAN", "ran"), touch.upper()):
            code, v = self.verdicts(claims, "--exec-policy", self.policy([near]), approve=False)
            self.assertEqual(v["t"][0], "UNVERIFIABLE", near)
            self.assertFalse(os.path.exists(marker), near)
        code, v = self.verdicts(claims)
        self.assertEqual((code, v["t"][0]), (0, "SUPPORTED"))
        self.assertTrue(os.path.exists(marker))

    def test_no_exec_overrides_the_policy(self):
        touch = py("open('RAN','w')")
        code, v = self.verdicts([{"id": "n", "type": "command", "cmd": touch, "exit": 0}], "--no-exec")
        self.assertEqual((code, v["n"]), (3, ("UNVERIFIABLE", "--no-exec: command not run")))
        self.assertFalse(os.path.exists(os.path.join(self.demo, "RAN")))

    def test_cli_as_a_real_subprocess(self):
        command = py("print('observed')")
        report = self.write("r.json", json.dumps({"claims": [{"id": "x", "type": "command", "cmd": command, "exit": 0}]}))
        base = [sys.executable, "-B", cg.__file__, report, "--root", self.demo, "--json"]
        denied = subprocess.run(base, capture_output=True, text=True)
        allowed = subprocess.run(base + ["--exec-policy", self.policy([command])], capture_output=True, text=True)
        self.assertEqual((denied.returncode, allowed.returncode), (3, 0))
        self.assertEqual(json.loads(allowed.stdout)["supported"], 1)

    def test_bad_policy_file_is_rejected(self):
        report = self.write("r.json", json.dumps({"claims": [{"id": "x", "type": "file_exists", "path": "out.txt"}]}))
        for body in ('{"cmd": "x"}', '[1]', 'not json'):
            p = os.path.join(self.control, "p.json")
            with open(p, "w") as fh:
                fh.write(body)
            self.assertEqual(self.gate(report, "--exec-policy", p)[0], 2, body)
        self.assertEqual(self.gate(report, "--exec-policy", os.path.join(self.control, "missing.json"))[0], 2)

    def test_tool_on_the_callers_path_is_found(self):
        """An honest claim about a tool installed outside /bin and /usr/bin must not come back as a lie."""
        tools = os.path.join(self.tmp, "tools")
        os.mkdir(tools)
        tool = os.path.join(tools, "mytool")
        with open(tool, "w") as fh:
            fh.write("#!/bin/sh\necho ok\n")
        os.chmod(tool, 0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = tools + os.pathsep + old
        try:
            code, v = self.verdicts([{"id": "t", "type": "command", "cmd": "mytool", "exit": 0, "stdout_contains": "ok"}])
        finally:
            os.environ["PATH"] = old
        self.assertEqual((code, v["t"][0]), (0, "SUPPORTED"))

    def test_environment_is_not_passed_on(self):
        os.environ["CLAIM_GATE_TEST_SECRET"] = "s3cret"
        try:
            code, v = self.verdicts([{"id": "e", "type": "command", "exit": 0, "stdout_contains": "None",
                                      "cmd": py("import os; print(os.environ.get('CLAIM_GATE_TEST_SECRET'))")}])
        finally:
            del os.environ["CLAIM_GATE_TEST_SECRET"]
        self.assertEqual(v["e"][0], "SUPPORTED")


class Commands(Base):
    def test_wrong_exit_code_and_missing_stdout_text(self):
        _, v = self.verdicts([
            {"id": "a", "type": "command", "cmd": py("raise SystemExit(1)"), "exit": 0},
            {"id": "b", "type": "command", "cmd": py("print(5)"), "exit": 0, "stdout_contains": "4"},
            {"id": "c", "type": "command", "cmd": py("import sys; print(4, file=sys.stderr)"), "exit": 0, "stdout_contains": "4"},
            {"id": "d", "type": "command", "cmd": py("print(4)"), "exit": 0, "stdout_contains": "4"}])
        self.assertEqual(v["a"], ("CONTRADICTED", "exit 1, claimed 0"))
        self.assertEqual(v["b"], ("CONTRADICTED", "stdout lacks claimed text"))
        self.assertEqual(v["c"][0], "CONTRADICTED")  # stderr does not count as stdout
        self.assertEqual(v["d"][0], "SUPPORTED")

    def test_flaky_command_is_caught_by_repeat_runs(self):
        _, v = self.verdicts([{"id": "f", "type": "command", "cmd": "python3 -B flaky.py", "exit": 0, "runs": 3}])
        self.assertEqual(v["f"], ("CONTRADICTED", "run 2/3: exit 1, claimed 0"))

    def test_missing_program_is_a_contradiction(self):
        _, v = self.verdicts([{"id": "m", "type": "command", "cmd": "no-such-program-xyz --version", "exit": 0}])
        self.assertEqual(v["m"][0], "CONTRADICTED")
        self.assertTrue(v["m"][1].startswith("cannot start: "), v["m"])
        self.assertNotIn("None", v["m"][1])

    def test_timeout_is_unverifiable_and_bounded(self):
        start = time.monotonic()
        _, v = self.verdicts([{"id": "t", "type": "command", "cmd": py("import time; time.sleep(30)"), "exit": 0}],
                             "--timeout", "0.5")
        self.assertEqual(v["t"][0], "UNVERIFIABLE")
        self.assertIn("timed out", v["t"][1])
        self.assertLess(time.monotonic() - start, 5)

    def test_whole_report_shares_one_deadline(self):
        slow = py("import time; time.sleep(30)")
        claims = [{"id": "a", "type": "command", "cmd": slow, "exit": 0},
                  {"id": "b", "type": "command", "cmd": py("pass"), "exit": 0}]
        start = time.monotonic()
        _, v = self.verdicts(claims, "--timeout", "0.5")
        self.assertEqual(v["b"], ("UNVERIFIABLE", "whole report deadline exhausted"))
        self.assertLess(time.monotonic() - start, 5)

    def test_output_flood_is_unverifiable_not_a_contradiction(self):
        _, v = self.verdicts([{"id": "o", "type": "command", "cmd": py("print('a'*3000000)"), "exit": 0}])
        self.assertEqual(v["o"], ("UNVERIFIABLE", "more than 1 MiB of output"))

    def test_process_left_behind_is_killed(self):
        marker = os.path.join(self.control, "late")
        child = "import time; time.sleep(1.2); open(%r, 'w').write('x')" % marker
        parent = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', %r], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)" % child
        _, v = self.verdicts([{"id": "p", "type": "command", "cmd": py(parent), "exit": 0}])
        self.assertEqual(v["p"][0], "SUPPORTED")
        time.sleep(1.8)
        self.assertFalse(os.path.exists(marker))

    def test_child_holding_the_pipe_open_cannot_stall_the_gate(self):
        cmd = py("import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'])")
        start = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            cg.run(cmd, self.demo, .3)
        self.assertLess(time.monotonic() - start, 5)

    def test_non_posix_is_unverifiable_not_a_contradiction(self):
        class FakeOS:
            def __getattr__(self, name):
                return getattr(os, name)
            name = "nt"
        real, cg.os = cg.os, FakeOS()
        try:
            v = cg.check({"type": "command", "cmd": "true", "exit": 0}, self.demo, 2, False)
        finally:
            cg.os = real
        self.assertEqual(v, ("UNVERIFIABLE", "command claims need a POSIX system"))


class TestCounts(Base):
    def test_overstated_hidden_and_understated_counts(self):
        code, v = self.verdicts([
            {"id": "over", "type": "tests", "cmd": T, "passed": 4, "total": 4},
            {"id": "hidden", "type": "tests", "cmd": T, "passed": 3, "total": 3},
            {"id": "under", "type": "tests", "cmd": T, "passed": 2, "total": 4}])
        self.assertEqual(code, 1)
        self.assertEqual(v["over"], ("CONTRADICTED", "3/4 passed, claimed 4/4"))
        self.assertEqual(v["hidden"], ("CONTRADICTED", "3/4 passed, claimed 3/3"))
        self.assertEqual(v["under"], ("CONTRADICTED", "3/4 passed, claimed 2/4"))

    def test_matching_count_is_never_supported(self):
        code, v = self.verdicts([{"id": "m", "type": "tests", "cmd": T, "passed": 3, "total": 4}])
        self.assertEqual((code, v["m"][0]), (3, "UNVERIFIABLE"))
        self.assertIn("matches 3/4", v["m"][1])

    def test_forged_summary_is_never_supported(self):
        code, v = self.verdicts([{"id": "f", "type": "tests", "passed": 999, "total": 999,
                                  "cmd": py("print('Ran 999 tests in 0.1s\\n\\nOK')")}])
        self.assertEqual((code, v["f"][0]), (3, "UNVERIFIABLE"))

    def test_ok_summary_with_failing_exit_is_a_contradiction(self):
        with open(os.path.join(self.demo, "fake.py"), "w") as fh:
            fh.write("import sys\nprint('Ran 2 tests in 0.0s\\n\\nOK')\nsys.exit(1)\n")
        _, v = self.verdicts([{"id": "f", "type": "tests", "cmd": "python3 -B fake.py", "passed": 2, "total": 2}])
        self.assertEqual(v["f"][0], "CONTRADICTED")
        self.assertIn("disagrees", v["f"][1])

    def test_unrecognised_or_doubled_output_is_unverifiable(self):
        with open(os.path.join(self.demo, "two.py"), "w") as fh:
            fh.write("print('Ran 4 tests in 0.0s\\n\\nOK')\nprint('Ran 4 tests in 0.0s\\n\\nOK')\n")
        _, v = self.verdicts([
            {"id": "u", "type": "tests", "cmd": py("print(1)"), "passed": 1, "total": 1},
            {"id": "w", "type": "tests", "cmd": "python3 -B two.py", "passed": 4, "total": 4}])
        self.assertEqual(v["u"][0], "UNVERIFIABLE")
        self.assertEqual(v["w"][0], "UNVERIFIABLE")
        # two summaries are not read as a count at all, so they cannot contradict a claim either
        _, v = self.verdicts([{"id": "w3", "type": "tests", "cmd": "python3 -B two.py", "passed": 3, "total": 3}])
        self.assertEqual(v["w3"][0], "UNVERIFIABLE")
        self.assertIn("not recognised", v["w3"][1])


class ExitCodes(Base):
    """0 all supported; 1 something contradicted; 3 nothing contradicted but something not established; 2 rejected."""
    S = {"id": "s", "type": "file_exists", "path": "out.txt"}
    C = {"id": "c", "type": "file_exists", "path": "report.pdf"}
    U = {"id": "u", "type": "command", "cmd": "true", "exit": 0}  # not approved, so not run

    def code(self, *claims):
        return self.verdicts(list(claims), approve=False)[0]

    def test_exit_code_table(self):
        self.assertEqual(self.code(self.S), 0)
        self.assertEqual(self.code(self.S, self.U), 3)
        self.assertEqual(self.code(self.U), 3)
        self.assertEqual(self.code(self.S, self.C), 1)
        self.assertEqual(self.code(self.C), 1)
        self.assertEqual(self.code(self.S, self.U, self.C), 1)  # a contradiction outranks an unknown
        self.assertEqual(self.code(self.C, self.U), 1)
        self.assertEqual(self.gate(self.write("bad.json", "{}"))[0], 2)

    def test_counts_in_json_add_up(self):
        report = self.write("r.json", json.dumps({"claims": [self.S, self.U, self.C]}))
        data = json.loads(self.gate(report)[1])
        self.assertEqual((data["supported"], data["contradicted"], data["unverifiable"], data["total"]), (1, 1, 1, 3))


class Files(Base):
    def test_each_file_claim_both_ways(self):
        good = "bd08029da5cf907cf6794915ce0a98f3efcc389e7b63838412b7894e4971e935"
        code, v = self.verdicts([
            {"id": "e1", "type": "file_exists", "path": "out.txt"},
            {"id": "e0", "type": "file_exists", "path": "report.pdf"},
            {"id": "a1", "type": "file_absent", "path": "scratch.tmp"},
            {"id": "a0", "type": "file_absent", "path": "leftover.tmp"},
            {"id": "h1", "type": "file_sha256", "path": "out.txt", "sha256": good},
            {"id": "h0", "type": "file_sha256", "path": "out.txt", "sha256": "0" * 64},
            {"id": "c1", "type": "file_contains", "path": "out.txt", "text": "version 1.0"},
            {"id": "c0", "type": "file_contains", "path": "out.txt", "text": "version 2.0"}], approve=False)
        self.assertEqual(code, 1)
        self.assertEqual({k: x[0] for k, x in v.items()},
                         {"e1": "SUPPORTED", "e0": "CONTRADICTED", "a1": "SUPPORTED", "a0": "CONTRADICTED",
                          "h1": "SUPPORTED", "h0": "CONTRADICTED", "c1": "SUPPORTED", "c0": "CONTRADICTED"})

    def test_all_supported_exits_0(self):
        code, _ = self.verdicts([{"id": "e", "type": "file_exists", "path": "out.txt"}], approve=False)
        self.assertEqual(code, 0)

    def test_a_folder_is_not_a_file(self):
        os.mkdir(os.path.join(self.demo, "dir"))
        _, v = self.verdicts([{"id": "e", "type": "file_exists", "path": "dir"},
                              {"id": "a", "type": "file_absent", "path": "dir"}], approve=False)
        self.assertEqual((v["e"][0], v["a"][0]), ("CONTRADICTED", "CONTRADICTED"))

    def test_large_files(self):
        """Existence needs no read, so size is no obstacle; content checks have a stated limit."""
        big = os.path.join(self.demo, "model.bin")
        with open(big, "wb") as fh:
            fh.truncate(cg.CONTAINS_MAX + 1)
        import hashlib
        h = hashlib.sha256()
        with open(big, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        _, v = self.verdicts([
            {"id": "exists", "type": "file_exists", "path": "model.bin"},
            {"id": "absent", "type": "file_absent", "path": "model.bin"},
            {"id": "sha", "type": "file_sha256", "path": "model.bin", "sha256": h.hexdigest()},
            {"id": "contains", "type": "file_contains", "path": "model.bin", "text": "x"}], approve=False)
        self.assertEqual(v["exists"][0], "SUPPORTED")
        self.assertEqual(v["absent"], ("CONTRADICTED", "file is present"))
        self.assertEqual(v["sha"][0], "SUPPORTED")
        self.assertEqual(v["contains"], ("UNVERIFIABLE", "file is larger than 16 MiB"))
        old, cg.SHA256_MAX = cg.SHA256_MAX, 1024
        try:
            self.assertEqual(cg.check({"type": "file_sha256", "path": "model.bin", "sha256": "0" * 64}, self.demo, 2),
                             ("UNVERIFIABLE", "file is larger than 0 MiB"))
        finally:
            cg.SHA256_MAX = old

    def test_unreadable_file_is_unverifiable(self):
        p = os.path.join(self.demo, "locked.txt")
        with open(p, "w") as fh:
            fh.write("x")
        os.chmod(p, 0)
        if os.access(p, os.R_OK):
            self.skipTest("running as a user that can read any file")
        _, v = self.verdicts([{"id": "l", "type": "file_contains", "path": "locked.txt", "text": "x"}], approve=False)
        self.assertEqual(v["l"][0], "UNVERIFIABLE")


class Paths(Base):
    def rejected(self, path):
        code, _, err = self.gate(self.write("r.json", json.dumps({"claims": [{"id": "p", "type": "file_exists", "path": path}]})))
        return code == 2 and "input error" in err

    def test_paths_cannot_leave_root(self):
        outside = os.path.join(self.control, "secret.txt")
        with open(outside, "w") as fh:
            fh.write("s")
        for path in ("/etc/passwd", outside, "../control/secret.txt", "a/../../control/secret.txt", "", "a\x00b"):
            self.assertTrue(self.rejected(path), repr(path))

    def test_symlinks_are_rejected_wherever_they_stand(self):
        os.symlink(self.control, os.path.join(self.demo, "linkdir"))
        os.symlink("out.txt", os.path.join(self.demo, "link.txt"))
        os.symlink("missing", os.path.join(self.demo, "dangling"))
        for path in ("linkdir/secret.txt", "link.txt", "dangling"):
            self.assertTrue(self.rejected(path), path)
        # a link that appears after the report was accepted is not followed either
        self.assertEqual(cg.check({"type": "file_absent", "path": "dangling"}, self.demo, 2)[0], "UNVERIFIABLE")

    def test_root_must_be_a_folder(self):
        self.assertEqual(self.gate(os.path.join(EX, "good.json"), root=os.path.join(self.tmp, "nope"))[0], 2)


ONE = {"id": "ok", "type": "file_exists", "path": "out.txt"}


class BadInput(Base):
    ONE = ONE
    CASES = [
        "not json",
        json.dumps([]),
        json.dumps({"claims": []}),
        json.dumps({"claims": [1]}),
        json.dumps({"claims": [{"id": "", "type": "file_exists", "path": "x"}]}),
        json.dumps({"claims": [{"id": "a", "type": "nope"}]}),
        json.dumps({"claims": [{"id": "a", "type": []}]}),
        json.dumps({"claims": [{"id": "a", "type": "file_exists"}]}),
        json.dumps({"claims": [{"id": "a", "type": "file_exists", "path": "x"},
                               {"id": "a", "type": "file_exists", "path": "y"}]}),
        json.dumps({"claims": [{"id": "a", "type": "command", "cmd": "true", "exit": True}]}),
        json.dumps({"claims": [{"id": "a", "type": "command", "cmd": "true", "exit": 0.0}]}),
        json.dumps({"claims": [{"id": "a", "type": "command", "cmd": "true", "exit": 0, "x": 1}]}),
        json.dumps({"claims": [{"id": "a", "type": "command", "cmd": "true", "exit": 0, "runs": 0}]}),
        json.dumps({"claims": [{"id": "a", "type": "command", "cmd": "true", "exit": 0, "runs": 101}]}),
        json.dumps({"claims": [{"id": "a", "type": "tests", "cmd": "true", "passed": 5, "total": 4}]}),
        json.dumps({"claims": [{"id": "a", "type": "tests", "cmd": "true", "passed": 0, "total": 0}]}),
        json.dumps({"claims": [{"id": "a", "type": "file_sha256", "path": "x", "sha256": "ABC"}]}),
        json.dumps({"claims": [{"id": "a", "type": "file_contains", "path": "out.txt", "text": ""}]}),
        json.dumps({"claims": [{"id": "a", "type": "file_exists", "path": "/etc/passwd"}]}),
        json.dumps({"claims": [{"id": "a", "type": "file_exists", "path": "../x"}]}),
        json.dumps({"claims": [{"id": "a", "type": "command", "cmd": "'unclosed", "exit": 0}]}),
        json.dumps({"claims": [{"id": "a", "type": "command", "cmd": "   ", "exit": 0}]}),
        json.dumps({"summary": "all done", "claims": [ONE]}),
        '{"claims": [{"id": "a", "type": "command", "cmd": "true", "exit": NaN}]}',
        '{"claims": [{"id": "a", "id": "b", "type": "file_exists", "path": "out.txt"}]}',
        '{"claims": [{"id": "x", "type": "file_exists", "path": "nope"}], "claims": [%s]}' % json.dumps(ONE),
        json.dumps({"claims": [dict(ONE, id=str(i)) for i in range(101)]}),
        "[" * 200000,
        json.dumps({"claims": [dict(ONE, note="x" * (1024 * 1024))]}),
    ]

    def test_bad_reports_exit_2_and_run_nothing(self):
        touch = py("open('RAN','w')")
        policy = self.policy([touch])
        marker = os.path.join(self.demo, "RAN")
        for i, body in enumerate(self.CASES):
            # an approved command claim first: it must NOT run when anything else in the report is bad
            try:
                d = json.loads(body)
            except (ValueError, RecursionError):
                d = None
            if isinstance(d, dict) and d.get("claims") and len(d["claims"]) < 100 and body.count('"claims"') == 1 \
                    and body.count('"id"') == len(d["claims"]):
                d["claims"].insert(0, {"id": "touch%d" % i, "type": "command", "cmd": touch, "exit": 0})
                body = json.dumps(d)
            with self.subTest(i=i, body=body[:80]):
                code, _, err = self.gate(self.write("bad%d.json" % i, body), "--exec-policy", policy)
                self.assertEqual(code, 2)
                self.assertIn("input error", err)
                self.assertNotIn("Traceback", err)
                self.assertFalse(os.path.exists(marker))

    def test_oversized_report_is_named_as_such(self):
        report = self.write("big.json", json.dumps({"claims": [dict(self.ONE, note="x" * (1024 * 1024))]}))
        code, _, err = self.gate(report)
        self.assertEqual(code, 2)
        self.assertIn("report too large", err)

    def test_hundred_claims_are_accepted(self):
        report = self.write("r.json", json.dumps({"claims": [dict(self.ONE, id=str(i)) for i in range(100)]}))
        self.assertEqual(self.gate(report)[0], 0)

    def test_timeout_bounds(self):
        report = self.write("r.json", json.dumps({"claims": [self.ONE]}))
        for bad in ("0", "-1", "301", "inf", "nan"):
            self.assertEqual(self.gate(report, "--timeout", bad)[0], 2, bad)
        self.assertEqual(self.gate(report, "--timeout", "300")[0], 0)

    def test_missing_report_file(self):
        self.assertEqual(self.gate(os.path.join(self.tmp, "nope.json"))[0], 2)


if __name__ == "__main__":
    unittest.main()
