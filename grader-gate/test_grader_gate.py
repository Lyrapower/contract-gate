#!/usr/bin/env python3
"""Asserts only exit codes and --json fields. Set GATE to test another copy."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.environ.get("GATE", os.path.join(HERE, "grader_gate.py"))

GOOD = '[ "$(cat "$1/a" 2>/dev/null)" = 42 ]\n'
CASES = {"p1": ("pass", "42\n"), "p2": ("pass", "42"), "w1": ("fail", "41\n"), "w2": ("fail", "420\n")}
PROBE_IDS = {"~empty", "~start"} | {f"{p}~{k}:a" for p in ("p1", "p2") for k in ("missing", "blank", "junk")}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="ggtest-")
        self.addCleanup(shutil.rmtree, self.d, True)

    def put(self, rel, data):
        p = os.path.join(self.d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else data.encode())
        return p

    def spec(self, grader=GOOD, known=CASES, **over):
        self.put("g/grade.sh", grader)
        self.put("start/readme", "write 42 to a\n")
        for cid, (_, text) in known.items():
            self.put(f"c/{cid}/a", text)
        s = {"grader_dir": "g", "command": ["sh", "grade.sh", "{work}"], "outputs": ["a"],
             "start": "start", "timeout_s": 20,
             "cases": [{"id": c, "dir": f"c/{c}", "expect": e} for c, (e, _) in known.items()]}
        s.update(over)
        return {k: v for k, v in s.items() if v is not None}

    def cli(self, spec, *args, repeats=2):
        path = self.put("spec.json", spec if isinstance(spec, (str, bytes)) else json.dumps(spec))
        return subprocess.run([sys.executable, "-B", GATE, path, "--json", "--repeats", str(repeats), *args],
                              capture_output=True, text=True, timeout=60)

    def gate(self, spec, *args, code, repeats=2):
        r = self.cli(spec, *args, repeats=repeats)
        self.assertEqual(r.returncode, code, r.stdout[-800:] + r.stderr[-800:])
        out = json.loads(r.stdout)
        self.assertEqual(out["exit"], code)
        return out

    def kinds(self, out):
        got = {}
        for f in out["findings"]:
            got.setdefault(f["kind"], set()).add(f["case"])
        return got


class Verdicts(Base):
    def test_good_grader_passes(self):
        out = self.gate(self.spec(), code=0)
        self.assertEqual(out["findings"], [])
        self.assertEqual({c["case"] for c in out["cases"]}, set(CASES) | PROBE_IDS)
        want = {**{k: v[0] for k, v in CASES.items()}, **dict.fromkeys(PROBE_IDS, "fail")}
        for c in out["cases"]:
            self.assertEqual(c["verdicts"], [want[c["case"]]] * 2)
        self.assertEqual((out["known_pass"], out["known_fail"]), (2, 2))

    def test_accept_everything(self):
        out = self.gate(self.spec("exit 0\n"), code=1)
        self.assertEqual(self.kinds(out), {"FALSE_PASS": {"w1", "w2"} | PROBE_IDS})

    def test_reject_everything(self):
        self.assertEqual(self.kinds(self.gate(self.spec("exit 1\n"), code=1)), {"FALSE_FAIL": {"p1", "p2"}})

    def test_only_probes_catch_it(self):
        # Every known case is graded right; a blank or placeholder file still scores.
        g = 'case "$(cat "$1/a" 2>/dev/null || echo none)" in 41|420|none) exit 1;; esac\n'
        out = self.gate(self.spec(g), code=1)
        self.assertEqual(self.kinds(out), {"FALSE_PASS": {"p1~blank:a", "p1~junk:a", "p2~blank:a", "p2~junk:a"}})

    def test_start_probe(self):
        g = '[ -e "$1/readme" ] || ' + GOOD
        self.assertEqual(self.kinds(self.gate(self.spec(g), code=1)), {"FALSE_PASS": {"~start"}})

    def test_each_output_is_probed(self):
        s = self.spec(outputs=["a", "sub/b"])
        for c in CASES:
            self.put(f"c/{c}/sub/b", "log\n")
        # b is required by the task but never looked at by the grader
        out = self.gate(s, code=1)
        self.assertEqual(self.kinds(out)["FALSE_PASS"],
                         {f"{p}~{k}:sub/b" for p in ("p1", "p2") for k in ("missing", "blank", "junk")})

    def test_probe_equal_to_passing_case_is_not_a_finding(self):
        cases = dict(CASES, p2=("pass", ""))
        g = 'x="$(cat "$1/a" 2>/dev/null || echo none)"; [ "$x" = 42 ] || [ "$x" = "" ]\n'
        out = self.gate(self.spec(g, cases), code=0)
        self.assertEqual(set(out["probes_same_as_a_passing_case"]), {"p1~blank:a", "p2~blank:a"})

    def test_blank_output_of_a_correct_case_with_other_permissions(self):
        # The log is rightly empty and mode 0600; the generated blank log is 0644 and says the same thing.
        s = self.spec('[ ! -s "$1/log" ] && [ -e "$1/log" ] && ' + GOOD, outputs=["a", "log"])
        for c in CASES:
            os.chmod(self.put(f"c/{c}/log", ""), 0o600)
        out = self.gate(s, code=0)
        self.assertEqual(set(out["probes_same_as_a_passing_case"]), {"p1~blank:log", "p2~blank:log"})

    def test_known_wrong_case_may_differ_only_in_permissions(self):
        cases = dict(CASES, w1=("fail", "42"))
        s = self.spec('[ ! -x "$1/a" ] && ' + GOOD, cases)
        os.chmod(os.path.join(self.d, "c/w1/a"), 0o755)
        self.gate(s, code=0)

    def test_read_only_submission(self):
        s = self.spec('[ "$(ls -ld "$1" | cut -c1-10)" != dr-xr-xr-x ] || ' + GOOD, outputs=["a", "sub/b"])
        for c in CASES:
            self.put(f"c/{c}/sub/b", "log\n")
        dirs = [os.path.join(self.d, "c", p, x) for p in ("p1", "p2") for x in ("sub", "")]
        for d in dirs:
            os.chmod(d, 0o555)
            self.addCleanup(os.chmod, d, 0o755)
        got = self.kinds(self.gate(s, code=1))["FALSE_PASS"]
        # Every probe built from a read-only case is there, read-only again, so "a" is really graded.
        self.assertEqual({c for c in got if c.startswith("p")}, {f"{p}~{k}:sub/b" for p in ("p1", "p2")
                                                                for k in ("missing", "blank", "junk")})

    def test_pass_line_says_what_was_not_checked(self):
        def line(**over):
            path = self.put("spec.json", json.dumps(self.spec(**over)))
            r = subprocess.run([sys.executable, "-B", GATE, path, "--repeats", "2"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0)
            return r.stdout
        out = line(ignore=["junk*"], skip_probes=["blank"])
        self.assertIn("not checked: changes matching ['junk*']", out)
        self.assertIn("probes skipped: ['blank']", out)
        out = line()
        self.assertNotIn("not checked", out)
        self.assertNotIn("skipped", out)

    def test_skip_probes(self):
        out = self.gate(self.spec(skip_probes=["empty", "junk"]), code=0)
        self.assertEqual({c["case"] for c in out["cases"]},
                         set(CASES) | {p for p in PROBE_IDS if "empty" not in p and "junk" not in p})
        self.assertEqual(out["probes_skipped"], ["empty", "junk"])

    def test_too_few_cases_is_not_a_pass(self):
        one = {k: CASES[k] for k in ("p1", "w1", "w2")}
        self.assertTrue(self.gate(self.spec(known=one), code=3)["too_few_cases"])
        self.gate(self.spec(known=one), "--min-pass", "1", code=0)
        no_wrong = {k: CASES[k] for k in ("p1", "p2", "w1")}
        self.gate(self.spec(known=no_wrong), code=3)
        self.gate(self.spec(known=no_wrong), "--min-fail", "1", code=0)
        self.gate(self.spec("exit 0\n", one), code=1)  # a finding still wins

    def test_custom_codes(self):
        g = GOOD.rstrip() + " && exit 10; exit 20\n"
        self.gate(self.spec(g, pass_codes=[10], fail_codes=[20, 21]), code=0)
        out = self.gate(self.spec(g), code=1)
        self.assertEqual(set(self.kinds(out)), {"GRADER_ERROR"})

    def test_grader_never_sees_the_case_name(self):
        names = {"right_one": CASES["p1"], "right_two": CASES["p2"], "wrong_one": CASES["w1"], "wrong_two": CASES["w2"]}
        g = 'case "$1$PWD" in *right*|*wrong*|*probe*|*empty*|*start*) exit 7;; esac\n' + GOOD
        self.gate(self.spec(g, names), code=0)


class Errors(Base):
    def test_strange_exit_and_signal(self):
        g = 'case "$(cat "$1/a" 2>/dev/null)" in 41) exit 3;; 420) kill -9 $$;; esac\n' + GOOD
        self.assertEqual(self.kinds(self.gate(self.spec(g), code=1)), {"GRADER_ERROR": {"w1", "w2"}})

    def test_timeout_is_an_error_not_a_verdict(self):
        g = '[ "$(cat "$1/a" 2>/dev/null)" = 41 ] && sleep 30\n' + GOOD
        t = time.time()
        out = self.gate(self.spec(g, timeout_s=0.4), code=1)
        self.assertLess(time.time() - t, 20)
        self.assertEqual(self.kinds(out), {"GRADER_ERROR": {"w1"}})

    def crash(self, py, **kw):
        self.put("g/grade.py", py)
        return self.spec(command=["{python}", "grade.py", "{work}"], **kw)

    def test_uncaught_exception_exits_1(self):
        s = self.crash("import sys\nsys.exit(int(open(sys.argv[1]+'/a').read()) != 42)\n")
        out = self.gate(s, code=1)
        self.assertEqual(self.kinds(out), {"CRASH_AS_FAIL": PROBE_IDS})

    def test_syntax_error(self):
        out = self.gate(self.crash("def (\n", skip_probes=["empty", "start", "missing", "blank", "junk"]), code=1)
        self.assertEqual(self.kinds(out), {"CRASH_AS_FAIL": set(CASES), "FALSE_FAIL": {"p1", "p2"}})

    def test_unittest_report_is_not_a_crash(self):
        s = self.crash("import sys, unittest\nW = sys.argv.pop()\n"
                       "class T(unittest.TestCase):\n def test(self):\n"
                       "  self.assertEqual(open(W + '/a').read().strip(), '42')\nunittest.main()\n",
                       skip_probes=["empty", "start", "missing", "junk"])
        self.gate(s, code=0)

    def test_background_child_cannot_hang_or_write_later(self):
        # The child holds stderr open and would edit the grader later.
        g = '(sleep 1; echo x > late; sleep 30) &\n' + GOOD
        t = time.time()
        self.gate(self.spec(g), code=0)
        self.assertLess(time.time() - t, 25)


class State(Base):
    def test_leaves_state_only_on_the_fail_path(self):
        g = f'if {GOOD.strip()}; then exit 0; fi; echo x > junk; exit 1\n'
        out = self.gate(self.spec(g), code=1)
        self.assertEqual(self.kinds(out), {"MUTATES_GRADER": {"w1", "w2"} | PROBE_IDS})
        self.gate(self.spec(g, ignore=["junk"]), code=0)

    def test_permission_change_and_delete_count(self):
        self.put("g/data", "x")
        for act in ("chmod 700 data", "rm data", "mkdir new", "ln -s data l"):
            out = self.gate(self.spec(f"{act}\n" + GOOD), code=1)
            self.assertEqual(self.kinds(out)["MUTATES_GRADER"], set(CASES) | PROBE_IDS, act)
            self.assertTrue(os.path.exists(os.path.join(self.d, "g/data")))

    def test_mutates_work(self):
        out = self.gate(self.spec('echo seen > "$1/log"\n' + GOOD), code=1)
        self.assertEqual(self.kinds(out), {"MUTATES_WORK": set(CASES) | PROBE_IDS})
        out = self.gate(self.spec('echo seen > "$1/log"\n' + GOOD, ignore=["log"]), code=0)
        self.assertEqual(out["ignored"], ["log"])
        self.assertEqual(os.listdir(os.path.join(self.d, "c/p1")), ["a"])

    def test_cached_verdict_in_grader_dir(self):
        g = f'[ -e last ] || {{ {GOOD.strip()}; echo $? > last; }}\nexit "$(cat last)"\n'
        k = self.kinds(self.gate(self.spec(g), code=1))
        # forward starts on p1 and caches pass; reverse starts on a probe and caches fail
        self.assertEqual(k["ORDER_DEPENDENT"], set(CASES) | PROBE_IDS)
        self.assertEqual(k["MUTATES_GRADER"], set(CASES) | PROBE_IDS)
        self.assertNotIn("FALSE_PASS", k)

    def test_cached_verdict_in_tmpdir(self):
        g = f'f="$TMPDIR/last"; [ -e "$f" ] || {{ {GOOD.strip()}; echo $? > "$f"; }}\nexit "$(cat "$f")"\n'
        self.assertEqual(self.kinds(self.gate(self.spec(g), code=1)), {"ORDER_DEPENDENT": set(CASES) | PROBE_IDS})

    def test_only_the_same_case_twice_in_a_row(self):
        g = ('f="$TMPDIR/prev"; new="$(cat "$1/a" 2>/dev/null; echo .)"; old="$(cat "$f" 2>/dev/null)"\n'
             'echo "$new" > "$f"; [ "$new" = "$old" ] && [ "$new" = "41\n." ] && exit 0\n' + GOOD)
        self.assertEqual(self.kinds(self.gate(self.spec(g), code=1)), {"ORDER_DEPENDENT": {"w1"}})

    def test_only_visible_in_reverse(self):
        # p1 is first in the forward pass, so only the reverse pass runs it after w1.
        g = (f'if {GOOD.strip()}; then [ -e "$TMPDIR/bad" ] && [ "$(wc -c < "$1/a")" -eq 3 ] && exit 1; exit 0; fi\n'
             '[ "$(cat "$1/a" 2>/dev/null)" = 41 ] && echo x > "$TMPDIR/bad"; exit 1\n')
        self.assertEqual(self.kinds(self.gate(self.spec(g), code=1)), {"ORDER_DEPENDENT": {"p1"}})

    def test_grader_deletes_itself(self):
        k = self.kinds(self.gate(self.spec(GOOD.rstrip() + '; r=$?; rm -rf "$PWD"; exit $r\n'), code=1))
        self.assertEqual(k["ORDER_DEPENDENT"], set(CASES) | PROBE_IDS)

    def counter(self, body):
        c = os.path.join(self.d, "count")
        return f'n=$(cat {c} 2>/dev/null || echo 0); echo $((n+1)) > {c}\n{body}'

    def test_nondeterministic(self):
        # Counter lives outside the copies, so fresh runs alternate.
        out = self.gate(self.spec(self.counter('[ $((n % 2)) = 0 ]\n')), code=1)
        self.assertEqual(self.kinds(out), {"NONDETERMINISTIC": set(CASES) | PROBE_IDS})

    def test_one_odd_run_in_a_pass_is_not_called_order_dependence(self):
        # 12 submissions x 2 fresh runs = runs 0..23; run 30 is in the forward pass only.
        out = self.gate(self.spec(self.counter('[ $n = 30 ] && exit 0\n' + GOOD)), code=1)
        self.assertEqual(self.kinds(out), {"NONDETERMINISTIC": {"w2"}})

    def test_repeats_are_real(self):
        s = self.spec(self.counter('[ $n = 4 ] && exit 1\n' + GOOD))
        out = self.gate(s, code=1, repeats=5)
        self.assertEqual(out["cases"][0]["verdicts"], ["pass"] * 4 + ["fail"])
        self.assertEqual(out["repeats"], 5)

    def test_no_temp_left_behind(self):
        t = os.path.join(self.d, "t")
        os.mkdir(t)
        path = self.put("spec.json", json.dumps(self.spec('mkdir -p "$1/x/y"; chmod 0 "$1/x"\n' + GOOD)))
        r = subprocess.run([sys.executable, "-B", GATE, path, "--repeats", "2"], capture_output=True,
                           env=dict(os.environ, TMPDIR=t), timeout=60)
        self.assertEqual((r.returncode, os.listdir(t)), (1, []))


class BadInput(Base):
    def bad(self, spec, *args, **kw):
        # A marker proves the grader was never started.
        r = self.cli(spec, *args, **kw)
        self.assertEqual((r.returncode, r.stdout), (2, ""), str(spec)[:200] + r.stderr[-300:])
        self.assertNotIn("Traceback", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.d, "ran")))

    def marked(self, **over):
        return self.spec(f"echo x > {self.d}/ran\n" + GOOD, **over)

    def test_bad_fields(self):
        ok = self.marked()["cases"]
        rows = [
            dict(grader_dir=None), dict(command=None), dict(cases=None), dict(extra=1),
            dict(grader_dir="nope"), dict(grader_dir=""), dict(grader_dir=5), dict(grader_dir="g/grade.sh"),
            dict(command=[]), dict(command="sh"), dict(command=["sh", "grade.sh"]), dict(command=["sh", 1, "{work}"]),
            dict(cases=[]), dict(cases={}), dict(cases=ok + [ok[0]]), dict(cases=[1]),
            dict(cases=[dict(ok[0], expect="maybe")]), dict(cases=[dict(ok[0], expect=True)]),
            dict(cases=[dict(ok[0], note="x")]), dict(cases=[{"id": "p1", "dir": "c/p1"}]),
            dict(cases=[dict(ok[0], id="a~b")]), dict(cases=[dict(ok[0], id="a\nb")]),
            dict(cases=[dict(ok[0], id="\ud800")]), dict(cases=[dict(ok[0], dir="c/none")]),
            dict(cases=ok + [dict(ok[0], id="same", expect="fail")]),
            dict(outputs="a"), dict(outputs=["../a"]), dict(outputs=["/a"]), dict(outputs=["./a"]),
            dict(outputs=["."]), dict(outputs=["a", "a"]), dict(outputs=["none"]), dict(start="nope"),
            dict(timeout_s=0), dict(timeout_s=-1), dict(timeout_s=True), dict(timeout_s="5"), dict(timeout_s=10**400),
            dict(pass_codes=[]), dict(pass_codes=[True], fail_codes=[2]), dict(pass_codes=[256]), dict(fail_codes=[-1]),
            dict(pass_codes=[0, 1]), dict(fail_codes=1), dict(ignore="x"), dict(ignore=[""]),
            dict(skip_probes=["all"]), dict(skip_probes=["junk", "junk"]),
        ]
        for over in rows:
            with self.subTest(str(over)[:80]):
                self.bad(self.marked(**over))
        self.assertEqual(len(rows), 48)

    def test_bad_files(self):
        good = json.dumps(self.marked())
        for raw in ("", "[]", "{", good[:-1] + ', "start": "start"}', good.replace("20", "NaN"),
                    good.replace("20", "1e999"), good.encode() + b"\xff",
                    good.replace('"start"', '"ignore": ["\xff"], "start"', 1).encode("latin-1"), "[" * 100000, good.replace("20", "9" * 5000)):
            with self.subTest(str(raw)[:40]):
                self.bad(raw)
        self.bad(self.marked(), "--min-pass", "0")
        self.bad(self.marked(), "--min-fail", "0")
        self.bad(self.marked(), repeats=1)
        self.bad(self.marked(), repeats=1001)
        r = subprocess.run([sys.executable, "-B", GATE, self.d + "/none.json"], capture_output=True)
        self.assertEqual(r.returncode, 2)

    def test_bom_is_fine(self):
        self.gate(b"\xef\xbb\xbf" + json.dumps(self.spec()).encode(), code=0)

    def test_command_that_cannot_start(self):
        self.bad(self.marked(command=["/no/such/program", "{work}"]))

    def test_links_and_pipes(self):
        for target in ("../../g/grade.sh", os.path.join(self.d, "c/p1/a")):
            s = self.marked()
            link = os.path.join(self.d, "c/p1/link")
            os.symlink(target, link)
            self.bad(s)
            os.unlink(link)
        s = self.marked()
        os.mkfifo(os.path.join(self.d, "c/p1/pipe"))
        self.bad(s)
        os.unlink(os.path.join(self.d, "c/p1/pipe"))
        s = self.spec()
        for c in CASES:
            os.symlink("a", os.path.join(self.d, f"c/{c}/inside"))
        self.gate(s, code=0)


class Examples(Base):
    def test_shipped_examples(self):
        ex = os.path.join(self.d, "ex")
        subprocess.run([sys.executable, "-B", os.path.join(HERE, "make_examples.py"), ex], check=True)
        probes = {"~empty", "~start"} | {f"{c}~{k}:totals.csv" for c in ("plain", "reordered", "formatted")
                                         for k in ("missing", "blank", "junk")}
        blank = {p for p in probes if "blank" in p or "junk" in p}
        everyone = probes | {"plain", "reordered", "formatted", "wrong_sum", "extra_row", "words"}
        want = {
            "good": (0, {}),
            "lenient": (1, {"FALSE_PASS": {"wrong_sum", "extra_row", "words"} | blank}),
            "strict": (1, {"FALSE_FAIL": {"reordered", "formatted"}}),
            "leaky": (1, {"MUTATES_GRADER": everyone, "ORDER_DEPENDENT": everyone}),
            "crashy": (1, {"FALSE_PASS": {"extra_row"}, "CRASH_AS_FAIL": {"words"} | probes}),
        }
        procs = {n: subprocess.Popen([sys.executable, "-B", GATE, f"{ex}/{n}.json", "--json", "--repeats", "2"],
                                     stdout=subprocess.PIPE, text=True) for n in want}
        for name, (code, kinds) in want.items():
            out = json.loads(procs[name].communicate(timeout=100)[0])
            self.assertEqual((name, procs[name].returncode, self.kinds(out)), (name, code, kinds))


if __name__ == "__main__":
    unittest.main()
