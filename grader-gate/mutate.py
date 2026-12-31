#!/usr/bin/env python3
"""Break grader_gate.py on purpose, one place at a time; the tests must notice.

Run as a normal user: root ignores the permission bits two of these depend on.
"""
import concurrent.futures as cf
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "grader_gate.py"), encoding="utf-8").read()
M = [  # (text that occurs exactly once, replacement)
    ('if kinds == {"pass"} and item["expect"] == "fail":', 'if False:'),
    ('if kinds == {"fail"} and item["expect"] == "pass":', 'if False:'),
    ('if "error" in kinds:', 'if False:'),
    ('if len(kinds) > 1:', 'if len(kinds) > 2:'),
    ('        if crash:\n', '        if False:\n'),
    ('        if work:\n', '        if False:\n'),
    ('        if left:\n', '        if False:\n'),
    ('for _ in range(repeats):', 'for _ in range(2):'),
    ('[i for i in idx for _ in (0, 1)]', 'idx'),
    ('("reverse", idx[::-1])', '("reverse", idx)'),
    ('if again[k] == got[k]:', 'if True:'),
    ('if again[k] == got[k]:', 'if False:'),
    ('return [room.grade(items[i])["verdict"] for i in order]',
     'return [Room(spec, tmp).grade(items[i])["verdict"] for i in order]'),
    ('TMPDIR=self.tmpdir', 'TMPDIR=tempfile.mkdtemp(dir=self.root)'),
    ('code = 1 if result["findings"] else 3 if thin else 0', 'code = 1 if result["findings"] else 0'),
    ('code = 1 if result["findings"] else 3 if thin else 0', 'code = 3 if thin else 1 if result["findings"] else 0'),
    ('n_pass < args.min_pass or', 'n_pass < args.min_pass and'),
    ('n_fail < args.min_fail', 'n_fail + 99 < args.min_fail'),
    ('n_fail = len(spec["cases"]) - n_pass', 'n_fail = len(result["cases"]) - n_pass'),
    ('probe("~empty", "empty", os.mkdir)', 'pass'),
    ('    if spec["start"]:', '    if False:'),
    ('("blank", b""), ', ''),
    ('("missing", None), ', ''),
    (', ("junk", JUNK)', ''),
    ('for o in spec["outputs"]:', 'for o in spec["outputs"][:1]:'),
    ('if kind in spec["skip"]:', 'if False:'),
    ('if content(snapshot(dst)) in [content(p) for p in passing]:', 'if False:'),
    ('len(items) + len(skipped)', 'len(items)'),
    ('and snapshot(c["src"]) in passing:', 'and False:'),
    ('elif code in spec["fail_codes"]:', 'else:\n            verdict = "fail"\n        if False:'),
    ('            verdict = "error"\n        elif code in', '            verdict = "fail"\n        elif code in'),
    ('os.killpg(proc.pid, signal.SIGKILL)', 'pass'),
    ('verdict == "fail" and uncaught(stderr)', 'verdict == "fail" and "Traceback" in stderr'),
    ('return lines[-1].startswith(("SyntaxError:"', 'return False and lines[-1].startswith(("SyntaxError:"'),
    ('work = os.path.join(self.root, "work")', 'work = os.path.join(self.root, item["id"].split(":")[0])'),
    ('        wipe(work)\n        shutil', '        shutil.rmtree(work, ignore_errors=True)\n        shutil'),
    ('digest.update(chunk)', 'pass'),
    ('out[rel] = ("file", stat.S_IMODE(st.st_mode), digest', 'out[rel] = ("file", 0, digest'),
    ('for name in dirs + files:\n            p = os.path.join(cur, name)\n            rel', 'for name in files:\n            p = os.path.join(cur, name)\n            rel'),
    ('if any(fnmatch.fnmatchcase(rel, g) for g in ignore):', 'if False:'),
    ('if k in out:', 'if False:'),
    ('raise BadInput(f"{name} is not allowed in the spec")', 'return 5'),
    ('if unknown:', 'if False:'),
    ('raw.decode("utf-8-sig")', 'raw.decode("latin-1").removeprefix("\\xef\\xbb\\xbf")'),
    ('"utf-8-sig"', '"utf-8"'),
    ('if type(timeout) not in (int, float) or', 'if not isinstance(timeout, (int, float)) or'),
    ('if type(v) is not int or', 'if not isinstance(v, int) or'),
    ('if pass_codes & fail_codes:', 'if False:'),
    ('if cid in ids:', 'if False:'),
    ('if "~" in cid:', 'if False:'),
    ('if s not in PROBES:', 'if False:'),
    ('if not any("{work}" in a for a in command):', 'if False:'),
    ('or os.path.normpath(o) != o', ''),
    ('if os.path.isabs(os.readlink(p)) or not real', 'if not real'),
    ('or not real.startswith(root + os.sep)', ''),
    ('if not 2 <= args.repeats <= 1000:', 'if False:'),
    ('if args.min_pass < 1 or args.min_fail < 1:', 'if args.min_pass < 1:'),
    ('                if first:\n', '                if False:\n'),
    ('        if tmp:\n            wipe(tmp)', '        pass'),
    ('                    os.chmod(d, 0o700)', '                    pass'),
    ('for c in items if c["expect"] == "pass"]\n    for', 'for c in items]\n    for'),
    ('if content(snapshot(dst)) in [content(p) for p in passing]:', 'if snapshot(dst) in passing:'),
    ('and snapshot(c["src"]) in passing:', 'and content(snapshot(c["src"])) in [content(p) for p in passing]:'),
    ('os.chmod(parent, mode | 0o700)', 'pass'),
    ('                    os.chmod(parent, mode)\n', ''),
    ('if spec["ignore"] else "")', 'if False else "")'),
    ('if spec["skip"] else "")', 'if False else "")'),
]


# Test to try first for each mutant. A mutant that gets past it still faces the whole suite.
FIRST = """
Verdicts.test_accept_everything Verdicts.test_reject_everything Errors.test_strange_exit_and_signal
State.test_nondeterministic Errors.test_uncaught_exception_exits_1 State.test_mutates_work
State.test_leaves_state_only_on_the_fail_path State.test_repeats_are_real
State.test_only_the_same_case_twice_in_a_row State.test_only_visible_in_reverse
State.test_one_odd_run_in_a_pass_is_not_called_order_dependence State.test_cached_verdict_in_tmpdir
State.test_cached_verdict_in_tmpdir State.test_cached_verdict_in_tmpdir Verdicts.test_too_few_cases_is_not_a_pass
Verdicts.test_too_few_cases_is_not_a_pass Verdicts.test_too_few_cases_is_not_a_pass
Verdicts.test_too_few_cases_is_not_a_pass Verdicts.test_too_few_cases_is_not_a_pass
Verdicts.test_good_grader_passes Verdicts.test_good_grader_passes Verdicts.test_good_grader_passes
Verdicts.test_good_grader_passes Verdicts.test_good_grader_passes Verdicts.test_each_output_is_probed
Verdicts.test_skip_probes Verdicts.test_probe_equal_to_passing_case_is_not_a_finding
Verdicts.test_probe_equal_to_passing_case_is_not_a_finding BadInput.test_bad_fields
Errors.test_strange_exit_and_signal Errors.test_timeout_is_an_error_not_a_verdict
Errors.test_background_child_cannot_hang_or_write_later Errors.test_unittest_report_is_not_a_crash
Errors.test_syntax_error Verdicts.test_grader_never_sees_the_case_name State.test_no_temp_left_behind
Verdicts.test_probe_equal_to_passing_case_is_not_a_finding State.test_permission_change_and_delete_count
State.test_permission_change_and_delete_count State.test_mutates_work BadInput.test_bad_files
BadInput.test_bad_files BadInput.test_bad_fields BadInput.test_bad_files BadInput.test_bom_is_fine
BadInput.test_bad_fields BadInput.test_bad_fields BadInput.test_bad_fields BadInput.test_bad_fields
BadInput.test_bad_fields BadInput.test_bad_fields BadInput.test_bad_fields BadInput.test_bad_fields
BadInput.test_links_and_pipes BadInput.test_links_and_pipes BadInput.test_bad_files BadInput.test_bad_files
BadInput.test_command_that_cannot_start State.test_no_temp_left_behind State.test_no_temp_left_behind
Verdicts.test_good_grader_passes Verdicts.test_blank_output_of_a_correct_case_with_other_permissions
Verdicts.test_known_wrong_case_may_differ_only_in_permissions Verdicts.test_read_only_submission
Verdicts.test_read_only_submission Verdicts.test_pass_line_says_what_was_not_checked
Verdicts.test_pass_line_says_what_was_not_checked
""".split()


def survives(m, d, n):
    old, new = m
    if SRC.count(old) != 1:
        return n, f"pattern occurs {SRC.count(old)} times"
    path = os.path.join(d, f"m{n}.py")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(SRC.replace(old, new))
    for which in ([FIRST[n]], []):
        try:
            r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_grader_gate.py"), "-f", *which],
                               env=dict(os.environ, GATE=path), capture_output=True, timeout=240)
        except subprocess.TimeoutExpired:
            return n, None
        if r.returncode:
            return n, None
    return n, "SURVIVED"


def main():
    assert len(FIRST) == len(M)
    lo, hi = (int(x) for x in sys.argv[1].split(":")) if len(sys.argv) > 1 else (0, len(M))
    test = [sys.executable, "-B", os.path.join(HERE, "test_grader_gate.py")]
    clean = [subprocess.Popen(test + [c], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
             for c in ("Verdicts", "Errors", "State", "BadInput", "Examples")]
    if any([p.wait() for p in clean]):
        print("the unmodified gate fails its own tests")
        return 2
    bad = 0
    with tempfile.TemporaryDirectory() as d, cf.ThreadPoolExecutor(max(1, (os.cpu_count() or 2))) as ex:
        for n, why in ex.map(lambda n: survives(M[n], d, n), range(lo, min(hi, len(M)))):
            if why:
                bad += 1
                print(n, why, repr(M[n][0][:70]), flush=True)
    print(f"mutants {lo}:{min(hi, len(M))}, not caught: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
