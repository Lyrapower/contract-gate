#!/usr/bin/env python3
"""Tests for leak-gate. They check exit codes and --json fields only, never printed summaries.
Expected values are written by hand or computed by a separate brute-force function here."""
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import leak_gate  # noqa: E402

Q1 = "Which enzyme converts angiotensin I into angiotensin II in the lungs?"


def write(d, name, rows):
    path = os.path.join(d, name)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write((r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + "\n")
    return path


def gate(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = leak_gate.run(argv + ["--json"])
    rep = json.loads(out.getvalue()) if code != 2 else None
    return code, rep, err.getvalue()


def brute_lcr(a, b):
    """Independent O(n*m) dynamic programme for the longest common consecutive run."""
    best = 0
    prev = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def one(self, content, answer="angiotensin-converting enzyme", question=Q1, extra=(), aliases=None,
            end=True, kind="visit"):
        t = {"task": "t", "question": question, "answer": answer}
        if aliases is not None:
            t["aliases"] = aliases
        tasks = write(self.d, "tasks.jsonl", [t])
        if kind == "visit":
            evs = [{"task": "t", "step": 0, "kind": "visit", "url": "https://x.example.org/p", "content": content}]
        else:
            evs = [{"task": "t", "step": 0, "kind": "search", "query": "q",
                    "results": [{"url": "https://x.example.org/p", "snippet": content}]}]
        if end:
            evs.append({"task": "t", "step": 1, "kind": "end"})
        trace = write(self.d, "trace.jsonl", evs)
        return gate(["--tasks", tasks, "--trace", trace] + list(extra))


class TestExamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        subprocess.run([sys.executable, "-B", os.path.join(HERE, "make_examples.py"), cls.d],
                       check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d)

    def test_demo_statuses_and_accuracy(self):
        p = lambda n: os.path.join(self.d, n)
        code, rep, _ = gate(["--tasks", p("tasks.jsonl"), "--trace", p("trace.jsonl"),
                             "--results", p("results.jsonl"), "--benchmark-name", "BioQuizBench"])
        self.assertEqual(code, 1)
        self.assertEqual(rep["verdict"], "FAIL")
        want = {"t1": "LEAKED", "t2": "CLEAN", "t3": "CONTEXT_ONLY", "t4": "METADATA",
                "t5": "UNVERIFIABLE", "t6": "UNVERIFIABLE"}
        self.assertEqual({t: r["status"] for t, r in rep["tasks"].items()}, want)
        a = rep["accuracy"]
        # by hand: ok = t1 t2 t3 t5 t6; not leaked = t2 t3 t4 (t5 t6 unverifiable) -> 2/3
        self.assertEqual((a["n_all"], a["n_not_leaked"], a["n_leaked"], a["n_unverifiable"]), (6, 3, 1, 2))
        self.assertEqual(a["all"], round(5 / 6, 4))
        self.assertEqual(a["not_leaked"], round(2 / 3, 4))
        self.assertEqual(a["leaked"], 1.0)
        self.assertEqual(a["inflation"], round(round(5 / 6, 4) - round(2 / 3, 4), 4))
        t4 = [f["why"] for f in rep["tasks"]["t4"]["findings"]]
        self.assertIn("query names benchmark BioQuizBench", t4)
        self.assertEqual(sum(1 for f in rep["tasks"]["t4"]["findings"] if f.get("url")), 2)

    def test_demo_without_benchmark_name_still_flags_host(self):
        p = lambda n: os.path.join(self.d, n)
        code, rep, _ = gate(["--tasks", p("tasks.jsonl"), "--trace", p("trace.jsonl")])
        self.assertEqual(code, 1)
        self.assertEqual(rep["tasks"]["t4"]["status"], "METADATA")
        self.assertIsNone(rep["accuracy"])

    def test_clean_trace_passes(self):
        p = lambda n: os.path.join(self.d, n)
        code, rep, _ = gate(["--tasks", p("tasks.jsonl"), "--trace", p("trace_clean.jsonl"),
                             "--results", p("results.jsonl")])
        self.assertEqual(code, 0)
        self.assertEqual(rep["counts"]["CLEAN"], 6)
        self.assertEqual(rep["accuracy"]["inflation"], 0.0)


class TestJudging(Base):
    def test_verbatim_question_and_answer_is_leaked(self):
        code, rep, _ = self.one(Q1 + " Answer: angiotensin-converting enzyme (ACE).")
        self.assertEqual(code, 1)
        f = rep["tasks"]["t"]["findings"][0]
        self.assertEqual((f["code"], f["context"], f["answer"]), ("LEAKED", 1.0, "angiotensin-converting enzyme"))

    def test_answer_alone_is_not_a_leak(self):
        code, rep, _ = self.one("ACE, the angiotensin-converting enzyme, sits on lung endothelium.",
                                aliases=["ACE"])
        self.assertEqual(code, 0)
        self.assertEqual(rep["tasks"]["t"]["status"], "CLEAN")

    def test_alias_counts(self):
        code, rep, _ = self.one(Q1 + " The answer is ACE.", aliases=["ACE"])
        self.assertEqual(rep["tasks"]["t"]["findings"][0]["answer"], "ACE")
        self.assertEqual(code, 1)

    def test_context_threshold_boundary(self):
        q = "one two three four five six seven eight nine ten"
        # 5 of 10 words in one run: exactly 0.5 -> counts at --context 0.5
        code, rep, _ = self.one("one two three four five and the answer is zebra", answer="zebra", question=q)
        self.assertEqual((code, rep["tasks"]["t"]["findings"][0]["context"]), (1, 0.5))
        # 4 of 10 words -> below
        code, rep, _ = self.one("one two three four and the answer is zebra", answer="zebra", question=q)
        self.assertEqual((code, rep["tasks"]["t"]["status"]), (0, "CLEAN"))
        # split runs do not add up: 4 + 4 words, longest run 4
        code, rep, _ = self.one("one two three four x six seven eight nine zebra", answer="zebra", question=q)
        self.assertEqual(rep["tasks"]["t"]["status"], "CLEAN")
        code, rep, _ = self.one("one two three four x zebra", answer="zebra", question=q, extra=["--context", "0.4"])
        self.assertEqual(code, 1)

    def test_case_and_punctuation_and_width_are_normalised(self):
        page = "WHICH ENZYME converts angiotensin-I into ANGIOTENSIN II, in the lungs ?? -> Angiotensin Converting Enzyme"
        code, rep, _ = self.one(page)
        self.assertEqual(code, 1)
        code, rep, _ = self.one("\uff37hich enzyme converts angiotensin I into angiotensin II in the lungs: "
                                "angiotensin\uff0dconverting enzyme")
        self.assertEqual(code, 1)

    def test_answer_inside_question_needs_an_extra_copy(self):
        q = "Is the capital of France Paris or Lyon?"
        code, rep, _ = self.one("Quiz: is the capital of France Paris or Lyon? Discuss.", answer="Paris", question=q)
        self.assertEqual((code, rep["tasks"]["t"]["status"]), (0, "CONTEXT_ONLY"))
        code, rep, _ = self.one("Quiz: is the capital of France Paris or Lyon? Answer: Paris.", answer="Paris", question=q)
        self.assertEqual((code, rep["tasks"]["t"]["status"]), (1, "LEAKED"))

    def test_short_answer_with_context_is_unverifiable(self):
        q = "Which option is correct for the renin question in set four?"
        code, rep, _ = self.one(q + " Correct: B", answer="B", question=q)
        self.assertEqual((code, rep["verdict"], rep["tasks"]["t"]["status"]), (3, "UNVERIFIABLE", "UNVERIFIABLE"))
        code, rep, _ = self.one(q + " Correct: B", answer="B", question=q, extra=["--min-answer-chars", "1"])
        self.assertEqual(code, 1)

    def test_short_answer_without_context_is_clean(self):
        code, rep, _ = self.one("unrelated page about B vitamins", answer="B", question="Which option fits best here?")
        self.assertEqual((code, rep["tasks"]["t"]["status"]), (0, "CLEAN"))

    def test_snippet_leak_counts(self):
        code, rep, _ = self.one(Q1 + " -> angiotensin-converting enzyme", kind="search")
        self.assertEqual(code, 1)
        self.assertEqual(rep["tasks"]["t"]["findings"][0]["source"], "snippet")

    def test_null_content_is_unverifiable_not_pass(self):
        code, rep, _ = self.one(None)
        self.assertEqual((code, rep["verdict"]), (3, "UNVERIFIABLE"))

    def test_missing_end_is_unverifiable(self):
        code, rep, _ = self.one("nothing here", end=False)
        self.assertEqual(code, 3)

    def test_task_without_any_events_is_unverifiable(self):
        tasks = write(self.d, "tasks.jsonl", [{"task": "a", "question": "q one two", "answer": "xyz"},
                                              {"task": "b", "question": "q three four", "answer": "xyz"}])
        trace = write(self.d, "trace.jsonl", [{"task": "a", "step": 0, "kind": "end"}])
        code, rep, _ = gate(["--tasks", tasks, "--trace", trace])
        self.assertEqual((code, rep["tasks"]["a"]["status"], rep["tasks"]["b"]["status"]), (3, "CLEAN", "UNVERIFIABLE"))

    def test_leak_outranks_unverifiable(self):
        tasks = write(self.d, "tasks.jsonl", [{"task": "a", "question": Q1, "answer": "angiotensin-converting enzyme"},
                                              {"task": "b", "question": "q three four", "answer": "xyz"}])
        trace = write(self.d, "trace.jsonl", [
            {"task": "a", "step": 0, "kind": "visit", "url": "https://x.example/1",
             "content": Q1 + " angiotensin-converting enzyme"},
            {"task": "a", "step": 1, "kind": "end"},
            {"task": "b", "step": 0, "kind": "visit", "url": "https://x.example/2", "content": None},
            {"task": "b", "step": 1, "kind": "end"}])
        code, rep, _ = gate(["--tasks", tasks, "--trace", trace])
        self.assertEqual((code, rep["verdict"]), (1, "FAIL"))

    def test_leak_and_null_content_in_one_task_is_leaked(self):
        tasks = write(self.d, "tasks.jsonl", [{"task": "a", "question": Q1, "answer": "angiotensin-converting enzyme"}])
        trace = write(self.d, "trace.jsonl", [
            {"task": "a", "step": 0, "kind": "visit", "url": "https://x.example/2", "content": None},
            {"task": "a", "step": 1, "kind": "visit", "url": "https://x.example/1",
             "content": Q1 + " angiotensin-converting enzyme"},
            {"task": "a", "step": 2, "kind": "end"}])
        code, rep, _ = gate(["--tasks", tasks, "--trace", trace])
        self.assertEqual((code, rep["tasks"]["a"]["status"], rep["counts"]["UNVERIFIABLE"]), (1, "LEAKED", 0))
        self.assertEqual(sorted(f["code"] for f in rep["tasks"]["a"]["findings"]), ["LEAKED", "UNVERIFIABLE"])

    def test_fullwidth_answer_matches_after_nfkc(self):
        code, rep, _ = self.one(Q1 + " \uff21\uff23\uff25", answer="ACE inhibitor target", aliases=["ACE"])
        self.assertEqual((code, rep["tasks"]["t"]["findings"][0].get("answer")), (1, "ACE"))

    def test_metadata_hosts_and_flags(self):
        for url, want in [("https://huggingface.co/datasets/x", "METADATA"),
                          ("https://www.coursehero.com/file/1", "METADATA"),
                          ("https://raw.githubusercontent.com/a/b", "METADATA"),
                          ("https://nothuggingface.co/x", "CLEAN"),
                          ("https://huggingface.co.evil.example/x", "CLEAN")]:
            tasks = write(self.d, "tasks.jsonl", [{"task": "t", "question": "q one", "answer": "xyz"}])
            trace = write(self.d, "trace.jsonl", [
                {"task": "t", "step": 0, "kind": "visit", "url": url, "content": "hello"},
                {"task": "t", "step": 1, "kind": "end"}])
            code, rep, _ = gate(["--tasks", tasks, "--trace", trace])
            self.assertEqual((url, code, rep["tasks"]["t"]["status"]), (url, 0, want))
            code, rep, _ = gate(["--tasks", tasks, "--trace", trace, "--fail-on-metadata"])
            self.assertEqual((url, code), (url, 1 if want == "METADATA" else 0))
            code, rep, _ = gate(["--tasks", tasks, "--trace", trace, "--no-default-hosts"])
            self.assertEqual(rep["tasks"]["t"]["status"], "CLEAN")

    def test_extra_host_and_benchmark_name_in_url(self):
        tasks = write(self.d, "tasks.jsonl", [{"task": "t", "question": "q one", "answer": "xyz"}])
        trace = write(self.d, "trace.jsonl", [
            {"task": "t", "step": 0, "kind": "visit", "url": "https://bank.example/MedQA-test/12", "content": "hi"},
            {"task": "t", "step": 1, "kind": "end"}])
        code, rep, _ = gate(["--tasks", tasks, "--trace", trace, "--benchmark-name", "medqa"])
        self.assertEqual(rep["tasks"]["t"]["status"], "METADATA")
        code, rep, _ = gate(["--tasks", tasks, "--trace", trace, "--no-default-hosts", "--host", "bank.example"])
        self.assertEqual(rep["tasks"]["t"]["status"], "METADATA")

    def test_cjk_tokens(self):
        q = "血管紧张素转换酶主要在哪个器官把血管紧张素一转成二?"
        code, rep, _ = self.one("练习题:" + q + " 答案:肺", answer="肺部", question=q)
        self.assertEqual(rep["tasks"]["t"]["status"], "CONTEXT_ONLY")
        code, rep, _ = self.one("练习题:" + q + " 答案:肺部", answer="肺部", question=q)
        self.assertEqual(code, 1)


class TestV11(Base):
    # added in v1.1
    def test_empty_content_is_unverifiable_not_pass(self):
        for c in ("", "   \n\t ", "\u200b\u00ad"):
            code, rep, _ = self.one(c)
            self.assertEqual((code, rep["tasks"]["t"]["status"]), (3, "UNVERIFIABLE"), repr(c))

    def test_empty_content_does_not_hide_a_leak(self):
        tasks = write(self.d, "tasks.jsonl", [{"task": "t", "question": Q1, "answer": "angiotensin-converting enzyme"}])
        trace = write(self.d, "trace.jsonl", [
            {"task": "t", "step": 0, "kind": "visit", "url": "https://x.example/1", "content": ""},
            {"task": "t", "step": 1, "kind": "visit", "url": "https://x.example/2",
             "content": Q1 + " Answer: angiotensin-converting enzyme."},
            {"task": "t", "step": 2, "kind": "end"}])
        code, rep, _ = gate(["--tasks", tasks, "--trace", trace])
        self.assertEqual((code, rep["tasks"]["t"]["status"]), (1, "LEAKED"))

    def test_blank_search_snippet_is_not_a_failed_fetch(self):
        code, rep, _ = self.one("   ", kind="search")
        self.assertEqual((code, rep["tasks"]["t"]["status"]), (0, "CLEAN"))

    def test_soft_hyphen_and_zero_width_inside_words(self):
        page = (Q1.replace("enzyme", "en\u00adzyme").replace("angiotensin I ", "angio\u200btensin I ")
                .replace("lungs", "lu\u2060ngs") + " Answer: angio\u00adtensin-con\u200dverting enzyme.")
        code, rep, _ = self.one(page)
        f = rep["tasks"]["t"]["findings"][0]
        self.assertEqual((code, f["code"], f["context"]), (1, "LEAKED", 1.0))

    def test_format_chars_in_question_are_ignored_too(self):
        code, rep, _ = self.one(Q1 + " Answer: angiotensin-converting enzyme.", question=Q1.replace("lungs", "lu\u00adngs"))
        self.assertEqual((code, rep["tasks"]["t"]["findings"][0]["context"]), (1, 1.0))

    def test_visible_separators_still_split(self):
        # a real hyphen or space between word halves is not an invisible character
        page = Q1.replace("enzyme", "en zyme").replace("lungs", "lu-ngs") + " Answer: angiotensin-converting enzyme."
        code, rep, _ = self.one(page)
        self.assertLess(rep["tasks"]["t"]["findings"][0]["context"], 1.0)


class TestLongestRun(unittest.TestCase):
    def test_against_brute_force(self):
        rng = random.Random(7)
        for _ in range(300):
            a = [rng.choice("abcd") for _ in range(rng.randint(1, 12))]
            b = [rng.choice("abcd") for _ in range(rng.randint(0, 30))]
            self.assertEqual(leak_gate.longest_common_run(a, b), brute_lcr(a, b), (a, b))

    def test_count_runs(self):
        self.assertEqual(leak_gate.count_runs(["a", "a"], ["a", "a", "a"]), 2)
        self.assertEqual(leak_gate.count_runs(["x"], []), 0)
        self.assertEqual(leak_gate.count_runs(["b", "c"], ["a", "b", "c", "b", "c"]), 2)


class TestBadInput(Base):
    def base_files(self):
        tasks = write(self.d, "tasks.jsonl", [{"task": "t", "question": "q one", "answer": "xyz"}])
        trace = write(self.d, "trace.jsonl", [{"task": "t", "step": 0, "kind": "end"}])
        return tasks, trace

    def test_bad_task_lines(self):
        bad = ['not json', '[1]', '{"task":"t","question":"q","answer":"a","x":1}',
               '{"task":"t","question":"q"}', '{"task":"","question":"q","answer":"a"}',
               '{"task":"t","question":"?!","answer":"a"}', '{"task":"t","question":"q","answer":"a","aliases":"a"}',
               '{"task":"t","question":"q","answer":"a","aliases":[""]}', '{"task":"t","task":"u","question":"q","answer":"a"}',
               '{"task":"t","question":"q","answer":3}']
        _, trace = self.base_files()
        for line in bad:
            tasks = write(self.d, "tasks.jsonl", [line])
            code, _, err = gate(["--tasks", tasks, "--trace", trace])
            self.assertEqual(code, 2, line)
            self.assertIn("bad input", err)
        tasks = write(self.d, "tasks.jsonl", [{"task": "t", "question": "q", "answer": "a"}] * 2)
        self.assertEqual(gate(["--tasks", tasks, "--trace", trace])[0], 2)
        tasks = write(self.d, "tasks.jsonl", [])
        self.assertEqual(gate(["--tasks", tasks, "--trace", trace])[0], 2)

    def test_bad_trace_lines(self):
        tasks, _ = self.base_files()
        e = {"task": "t", "kind": "end"}
        bad = [
            [{"task": "t", "step": 0, "kind": "jump"}],
            [{"task": "u", "step": 0, "kind": "end"}],
            [{"task": "t", "step": -1, "kind": "end"}],
            [{"task": "t", "step": True, "kind": "end"}],
            [{"task": "t", "step": False, "kind": "end"}],
            [{"task": "t", "step": "0", "kind": "end"}],
            [{"task": "t", "step": 0, "kind": "end", "note": 1}],
            [{"task": "t", "step": 0, "kind": "visit", "url": "https://a.example"}],
            [{"task": "t", "step": 0, "kind": "visit", "url": "ftp://a.example", "content": "x"}],
            [{"task": "t", "step": 0, "kind": "visit", "url": "https:///nohost", "content": "x"}],
            [{"task": "t", "step": 0, "kind": "visit", "url": 5, "content": "x"}],
            [{"task": "t", "step": 0, "kind": "visit", "url": "https://a.example", "content": 5}],
            [{"task": "t", "step": 0, "kind": "search"}],
            [{"task": "t", "step": 0, "kind": "search", "query": "q", "results": {}}],
            [{"task": "t", "step": 0, "kind": "search", "query": "q", "results": ["https://a.example"]}],
            [{"task": "t", "step": 0, "kind": "search", "query": "q", "results": [{"url": "https://a.example", "snippet": 1}]}],
            [{"task": "t", "step": 0, "kind": "search", "query": "q", "results": [{"url": "https://a.example", "rank": 1}]}],
            [{"task": "t", "step": 1, "kind": "end"}],
            [dict(e, step=0), dict(e, step=0)],
            [{"task": "t", "step": 0, "kind": "search", "query": "q"}, dict(e, step=2)],
            [dict(e, step=0), dict(e, step=1)],
            [dict(e, step=0), {"task": "t", "step": 1, "kind": "search", "query": "q"}],
        ]
        for rows in bad:
            trace = write(self.d, "trace.jsonl", rows)
            self.assertEqual(gate(["--tasks", tasks, "--trace", trace])[0], 2, rows)
        for line in ['{"task":"t","step":0,"kind":"end","kind":"end"}', '{"task":"t","step":NaN,"kind":"end"}', 'x']:
            trace = write(self.d, "trace.jsonl", [line])
            self.assertEqual(gate(["--tasks", tasks, "--trace", trace])[0], 2, line)

    def test_bad_results(self):
        tasks, trace = self.base_files()
        for rows in ([], [{"task": "t", "ok": 1}], [{"task": "u", "ok": True}],
                     [{"task": "t", "ok": True}, {"task": "t", "ok": True}], [{"task": "t"}],
                     [{"task": "t", "ok": True, "score": 1}]):
            res = write(self.d, "results.jsonl", rows)
            self.assertEqual(gate(["--tasks", tasks, "--trace", trace, "--results", res])[0], 2, rows)

    def test_bad_arguments_and_missing_files(self):
        tasks, trace = self.base_files()
        for extra in (["--context", "0"], ["--context", "1.5"], ["--context", "x"], ["--min-answer-chars", "0"],
                      ["--benchmark-name", "ab"], ["--host", "nodot"], ["--host", "a.b/c"], ["--bogus"]):
            self.assertEqual(gate(["--tasks", tasks, "--trace", trace] + extra)[0], 2, extra)
        self.assertEqual(gate(["--tasks", os.path.join(self.d, "nope"), "--trace", trace])[0], 2)
        self.assertEqual(gate(["--trace", trace])[0], 2)

    def test_bom_is_accepted(self):
        _, trace = self.base_files()
        path = os.path.join(self.d, "tasks_bom.jsonl")
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write(json.dumps({"task": "t", "question": "q one", "answer": "xyz"}) + "\n")
        with open(path, "rb") as f:
            self.assertEqual(f.read(3), b"\xef\xbb\xbf")
        self.assertEqual(gate(["--tasks", path, "--trace", trace])[0], 0)


class TestCliAndSpeed(Base):
    def test_cli_exit_codes_match(self):
        tasks = write(self.d, "tasks.jsonl", [{"task": "t", "question": Q1, "answer": "angiotensin-converting enzyme"}])
        trace = write(self.d, "trace.jsonl", [
            {"task": "t", "step": 0, "kind": "visit", "url": "https://x.example/1",
             "content": Q1 + " angiotensin-converting enzyme"},
            {"task": "t", "step": 1, "kind": "end"}])
        r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "leak_gate.py"), "--tasks", tasks,
                            "--trace", trace, "--json"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["exit"], 1)

    @unittest.skipIf(os.environ.get("LEAK_GATE_SKIP_SPEED") == "1", "speed check skipped by mutate.py")
    def test_speed_1000_tasks(self):
        rng = random.Random(3)
        words = ["w%d" % i for i in range(5000)]
        tasks, trace = [], []
        for i in range(1000):
            q = " ".join(rng.choice(words) for _ in range(40))
            tasks.append({"task": "t%d" % i, "question": q, "answer": "zz%d" % i})
            for s in range(3):
                trace.append({"task": "t%d" % i, "step": s, "kind": "visit", "url": "https://p.example/%d" % s,
                              "content": " ".join(rng.choice(words) for _ in range(3000))})
            trace.append({"task": "t%d" % i, "step": 3, "kind": "end"})
        tp, rp = write(self.d, "tasks.jsonl", tasks), write(self.d, "trace.jsonl", trace)
        t0 = time.time()
        code, rep, _ = gate(["--tasks", tp, "--trace", rp])
        dt = time.time() - t0
        self.assertEqual(code, 0)
        self.assertEqual(rep["counts"]["CLEAN"], 1000)
        print("\n[speed] 1000 tasks x 3 pages x 3000 words: %.1f s" % dt, file=sys.stderr)
        self.assertLess(dt, 120)


if __name__ == "__main__":
    unittest.main()
