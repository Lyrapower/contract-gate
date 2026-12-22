#!/usr/bin/env python3
"""Tests for purge-gate. They check exit codes and --json fields only, never printed summaries.
Expected values are written by hand or computed by separate brute-force functions here."""
import io, json, os, random, shutil, subprocess, sys, tempfile, time, unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import purge_gate  # noqa: E402


def write(d, name, rows):
    path = os.path.join(d, name)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write((r if isinstance(r, str) else json.dumps(r)) + "\n")
    return path


def gate(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = purge_gate.run(argv + ["--json"])
    return code, (json.loads(out.getvalue()) if code != 2 else None), err.getvalue()


def brute(samples, train, test, embargo, walk_forward=False):
    """Independent O(n*m) reference: returns dict code -> set of ids."""
    test_s = set(test)
    out = {"SAME_ID_IN_TRAIN_AND_TEST": set(i for i in train if i in test_s), "OVERLAP": set(),
           "EMBARGO": set(), "TRAIN_AFTER_TEST": set()}
    for i in train:
        if i in test_s:
            continue
        a, b = samples[i]
        for j in test:
            c, d = samples[j]
            if max(a, c) <= min(b, d):
                out["OVERLAP"].add(i)
                break
    order = sorted(samples, key=lambda i: (samples[i][0], samples[i][1], i))
    removed = out["SAME_ID_IN_TRAIN_AND_TEST"] | out["OVERLAP"]
    train_s = set(train)
    block_end = None
    for k, sid in enumerate(order):
        if sid in test_s:
            block_end = samples[sid][1] if block_end is None else max(block_end, samples[sid][1])
        nxt = order[k + 1] if k + 1 < len(order) else None
        if sid in test_s and nxt not in test_s:
            later = [q for q in order if samples[q][0] > block_end]
            for q in later[:embargo]:
                if q in train_s and q not in removed:
                    out["EMBARGO"].add(q)
            block_end = None
    removed |= out["EMBARGO"]
    if walk_forward:
        first = min(samples[j][0] for j in test)
        out["TRAIN_AFTER_TEST"] = set(i for i in train if i not in removed and samples[i][1] >= first)
    return out


def found(rep, split=0):
    out = {}
    for f in rep["splits"][split]["findings"]:
        out.setdefault(f["code"], set()).add(f["id"])
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def files(self, samples, splits):
        return (write(self.d, "s.jsonl", samples), write(self.d, "p.jsonl", splits))


class TestExamples(Base):
    def setUp(self):
        super().setUp()
        subprocess.run([sys.executable, "-B", os.path.join(HERE, "make_examples.py"), self.d], check=True,
                       capture_output=True)
        self.s, self.p = os.path.join(self.d, "samples.jsonl"), os.path.join(self.d, "splits_kfold.jsonl")

    def test_kfold_overlap_counts_by_hand(self):
        code, rep, _ = gate(["--samples", self.s, "--splits", self.p])
        self.assertEqual(code, 1)
        # fold k tests days 10k..10k+9 whose labels reach 10k+14: train days 10k-5..10k-1 and
        # 10k+10..10k+14 overlap -> 5, 10, 10, 5 = 30
        self.assertEqual([s["n_removed"] for s in rep["splits"]], [5, 10, 10, 5])
        self.assertEqual(rep["counts"], {"OVERLAP": 30})
        self.assertEqual(found(rep, 1)["OVERLAP"], {"d%02d" % i for i in list(range(5, 10)) + list(range(20, 25))})

    def test_embargo_counts_from_last_label_end(self):
        code, rep, _ = gate(["--samples", self.s, "--splits", self.p, "--embargo", "7"])
        # changed in v1.1: fold k's labels end at 10k+14, so the 7 samples are 10k+15..10k+21;
        # fold2 only has 35..39 left, fold3 none -> 7 + 7 + 5 = 19
        self.assertEqual(rep["counts"], {"OVERLAP": 30, "EMBARGO": 19})
        self.assertEqual(found(rep, 0)["EMBARGO"], {"d%02d" % i for i in range(15, 22)})
        code, rep, _ = gate(["--samples", self.s, "--splits", self.p, "--embargo-frac", "0.15"])
        self.assertEqual((rep["embargo"], rep["counts"]["EMBARGO"]), (6, 17))
        # 0.16 * 40 = 6.4 -> rounded up to 7
        code, rep, _ = gate(["--samples", self.s, "--splits", self.p, "--embargo-frac", "0.16"])
        self.assertEqual((rep["embargo"], rep["counts"]["EMBARGO"]), (7, 19))

    def test_fix_output_passes(self):
        out = os.path.join(self.d, "fixed.jsonl")
        code, rep, _ = gate(["--samples", self.s, "--splits", self.p, "--embargo", "7", "--fix", out])
        self.assertEqual(code, 1)
        code2, rep2, _ = gate(["--samples", self.s, "--splits", out, "--embargo", "7"])
        self.assertEqual((code2, rep2["counts"]), (0, {}))
        with open(out) as f:
            rows = [json.loads(x) for x in f]
        self.assertEqual([len(r["train"]) for r in rows], [30 - 12, 30 - 17, 30 - 15, 30 - 5])

    def test_cli_exit_code(self):
        r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "purge_gate.py"), "--samples", self.s,
                            "--splits", self.p, "--json"], capture_output=True, text=True)
        self.assertEqual((r.returncode, json.loads(r.stdout)["exit"]), (1, 1))


class TestRules(Base):
    def test_touching_endpoints_overlap_closed(self):
        s, p = self.files([{"id": "a", "t0": 0, "t1": 5}, {"id": "b", "t0": 5, "t1": 9},
                           {"id": "c", "t0": 6, "t1": 9}],
                          [{"split": "x", "train": ["a", "c"], "test": ["b"]}])
        code, rep, _ = gate(["--samples", s, "--splits", p])
        self.assertEqual(found(rep)["OVERLAP"], {"a", "c"})
        s, p = self.files([{"id": "a", "t0": 0, "t1": 4}, {"id": "b", "t0": 5, "t1": 9}],
                          [{"split": "x", "train": ["a"], "test": ["b"]}])
        self.assertEqual(gate(["--samples", s, "--splits", p])[0], 0)

    def test_long_train_label_covering_test(self):
        s, p = self.files([{"id": "a", "t0": 0, "t1": 100}, {"id": "b", "t0": 40, "t1": 41},
                           {"id": "c", "t0": 50, "t1": 51}],
                          [{"split": "x", "train": ["a"], "test": ["b", "c"]}])
        self.assertEqual(found(gate(["--samples", s, "--splits", p])[1])["OVERLAP"], {"a"})

    def test_train_in_gap_between_test_blocks(self):
        s, p = self.files([{"id": "b", "t0": 0, "t1": 1}, {"id": "g", "t0": 3, "t1": 4},
                           {"id": "c", "t0": 6, "t1": 7}],
                          [{"split": "x", "train": ["g"], "test": ["b", "c"]}])
        code, rep, _ = gate(["--samples", s, "--splits", p])
        self.assertEqual(code, 0)
        code, rep, _ = gate(["--samples", s, "--splits", p, "--embargo", "1"])
        self.assertEqual(found(rep)["EMBARGO"], {"g"})

    def test_same_id_in_both(self):
        s, p = self.files([{"id": "a", "t0": 0, "t1": 0}, {"id": "b", "t0": 9, "t1": 9}],
                          [{"split": "x", "train": ["a", "b"], "test": ["b"]}])
        code, rep, _ = gate(["--samples", s, "--splits", p])
        self.assertEqual((code, found(rep)), (1, {"SAME_ID_IN_TRAIN_AND_TEST": {"b"}}))

    def test_walk_forward(self):
        rows = [{"id": "s%d" % i, "t0": i, "t1": i + 2} for i in range(12)]
        # test s6, s7 -> labels cover [6, 9]; s5 [5, 7] overlaps; s3 [3, 5] does not; s11 [11, 13] is later
        s, p = self.files(rows, [{"split": "w", "train": ["s0", "s1", "s2", "s3", "s5", "s11"],
                                  "test": ["s6", "s7"]}])
        code, rep, _ = gate(["--samples", s, "--splits", p])
        self.assertEqual((code, found(rep)), (1, {"OVERLAP": {"s5"}}))
        code, rep, _ = gate(["--samples", s, "--splits", p, "--walk-forward"])
        self.assertEqual(found(rep), {"OVERLAP": {"s5"}, "TRAIN_AFTER_TEST": {"s11"}})
        s, p = self.files(rows, [{"split": "w", "train": ["s0", "s1", "s2", "s3"], "test": ["s6", "s7"]}])
        self.assertEqual(gate(["--samples", s, "--splits", p, "--walk-forward"])[0], 0)

    def test_iso_times_with_offsets(self):
        s, p = self.files([{"id": "a", "t0": "2026-01-05T09:30:00-05:00", "t1": "2026-01-05T15:00:00Z"},
                           {"id": "b", "t0": "2026-01-05T14:59:59+00:00", "t1": "2026-01-06T00:00:00Z"},
                           {"id": "c", "t0": "2026-01-05T10:00:01-05:00", "t1": "2026-01-06T00:00:00Z"}],
                          [{"split": "x", "train": ["a"], "test": ["b"]},
                           {"split": "y", "train": ["a"], "test": ["c"]}])
        code, rep, _ = gate(["--samples", s, "--splits", p])
        # a ends 15:00:00Z; b starts 14:59:59Z -> overlap; c starts 10:00:01-05:00 = 15:00:01Z -> none
        self.assertEqual((found(rep, 0), found(rep, 1)), ({"OVERLAP": {"a"}}, {}))

    def test_random_against_brute_force(self):
        rng = random.Random(11)
        for case in range(200):
            n = rng.randint(2, 30)
            rows, samples = [], {}
            for i in range(n):
                a = rng.randint(0, 40)
                b = a + rng.randint(0, 6)
                rows.append({"id": "x%d" % i, "t0": a, "t1": b})
                samples["x%d" % i] = (a, b)
            ids = list(samples)
            rng.shuffle(ids)
            k = rng.randint(1, n - 1)
            test = ids[:k]
            train = ids[k:] + (ids[:1] if rng.random() < 0.2 else [])
            emb = rng.randint(0, 4)
            wf = rng.random() < 0.5
            s, p = self.files(rows, [{"split": "r", "train": train, "test": test}])
            argv = ["--samples", s, "--splits", p, "--embargo", str(emb)] + (["--walk-forward"] if wf else [])
            code, rep, _ = gate(argv)
            want = {c: v for c, v in brute(samples, train, test, emb, wf).items() if v}
            self.assertEqual(found(rep), want, (case, rows, train, test, emb, wf))
            self.assertEqual(code, 1 if want else 0)
            self.assertEqual(rep["splits"][0]["n_removed"], len(set().union(*want.values())) if want else 0)


class TestBadInput(Base):
    OK_S = [{"id": "a", "t0": 0, "t1": 1}, {"id": "b", "t0": 5, "t1": 6}]
    OK_P = [{"split": "x", "train": ["a"], "test": ["b"]}]

    def test_bad_samples(self):
        bad = ['x', '[1]', '{"id":"a","t0":0}', '{"id":"a","t0":0,"t1":1,"w":1}', '{"id":"","t0":0,"t1":1}',
               '{"id":3,"t0":0,"t1":1}', '{"id":"a","t0":2,"t1":1}', '{"id":"a","t0":true,"t1":1}',
               '{"id":"a","t0":0.5,"t1":1}', '{"id":"a","t0":NaN,"t1":1}', '{"id":"a","id":"b","t0":0,"t1":1}',
               '{"id":"a","t0":"2026-01-01T00:00:00","t1":"2026-01-02T00:00:00Z"}',
               '{"id":"a","t0":"yesterday","t1":"2026-01-02T00:00:00Z"}',
               '{"id":"a","t0":0,"t1":"2026-01-02T00:00:00Z"}', '{"id":"a","t0":0,"t0":0,"t1":1}']
        p = write(self.d, "p.jsonl", self.OK_P)
        for line in bad:
            s = write(self.d, "s.jsonl", [line, '{"id":"b","t0":5,"t1":6}'])
            code, _, err = gate(["--samples", s, "--splits", p])
            self.assertEqual(code, 2, line)
            self.assertIn("bad input", err)
        for rows in ([], [self.OK_S[0], self.OK_S[0], self.OK_S[1]], [self.OK_S[0], {"id": "b", "t0": "2026-01-01T00:00:00Z",
                                                                          "t1": "2026-01-01T00:00:00Z"}]):
            s = write(self.d, "s.jsonl", rows)
            self.assertEqual(gate(["--samples", s, "--splits", p])[0], 2, rows)

    def test_bad_splits(self):
        s = write(self.d, "s.jsonl", self.OK_S)
        bad = [[], [{"split": "x", "train": ["a"]}], [{"split": "x", "train": ["a"], "test": ["b"], "k": 1}],
               [{"split": "x", "train": [], "test": ["b"]}], [{"split": "x", "train": ["a"], "test": []}],
               [{"split": "x", "train": ["zz"], "test": ["b"]}], [{"split": "x", "train": ["a", "a"], "test": ["b"]}],
               [{"split": "x", "train": "a", "test": ["b"]}], [{"split": "x", "train": [1], "test": ["b"]}],
               [{"split": "", "train": ["a"], "test": ["b"]}], self.OK_P * 2]
        for rows in bad:
            p = write(self.d, "p.jsonl", rows)
            self.assertEqual(gate(["--samples", s, "--splits", p])[0], 2, rows)

    def test_bad_arguments(self):
        s, p = write(self.d, "s.jsonl", self.OK_S), write(self.d, "p.jsonl", self.OK_P)
        for extra in (["--embargo", "-1"], ["--embargo", "x"], ["--embargo-frac", "1"], ["--embargo-frac", "-0.1"],
                      ["--embargo-frac", "nan"], ["--embargo", "1", "--embargo-frac", "0.1"], ["--bogus"],
                      ["--fix", os.path.join(self.d, "no", "dir", "out.jsonl")]):
            self.assertEqual(gate(["--samples", s, "--splits", p] + extra)[0], 2, extra)
        self.assertEqual(gate(["--samples", os.path.join(self.d, "nope"), "--splits", p])[0], 2)
        self.assertEqual(gate(["--splits", p])[0], 2)

    def test_bom_accepted(self):
        path = os.path.join(self.d, "bom.jsonl")
        with open(path, "w", encoding="utf-8-sig") as f:
            for r in self.OK_S:
                f.write(json.dumps(r) + "\n")
        p = write(self.d, "p.jsonl", self.OK_P)
        self.assertEqual(gate(["--samples", path, "--splits", p])[0], 0)


class TestV11(Base):
    """added in v1.1"""
    def daily(self, n, horizon):
        return [{"id": "s%03d" % i, "t0": i, "t1": i + horizon} for i in range(n)]

    def test_embargo_shorter_than_the_label_still_bites(self):
        # test 40..49, labels end at 54. Already purged by hand (train t1 < 40 or t0 > 54).
        train = ["s%03d" % i for i in range(100) if i + 5 < 40 or i > 54]
        s, p = self.files(self.daily(100, 5), [{"split": "x", "train": train,
                                                "test": ["s%03d" % i for i in range(40, 50)]}])
        self.assertEqual(gate(["--samples", s, "--splits", p])[0], 0)
        code, rep, _ = gate(["--samples", s, "--splits", p, "--embargo", "2"])
        self.assertEqual((code, found(rep)), (1, {"EMBARGO": {"s055", "s056"}}))

    def test_block_end_is_the_longest_label_in_that_block(self):
        S = [{"id": "a", "t0": 0, "t1": 6}, {"id": "b", "t0": 1, "t1": 2}] + \
            [{"id": "c%d" % i, "t0": i, "t1": i} for i in range(7, 13)] + \
            [{"id": "z", "t0": 20, "t1": 90}, {"id": "y", "t0": 95, "t1": 95}]
        s, p = self.files(S, [{"split": "x", "train": ["c%d" % i for i in range(7, 13)] + ["y"], "test": ["a", "b", "z"]}])
        code, rep, _ = gate(["--samples", s, "--splits", p, "--embargo", "1"])
        self.assertEqual(found(rep), {"EMBARGO": {"c7", "y"}})

    def test_embargo_frac_float_noise(self):
        s, p = self.files(self.daily(100, 0), [{"split": "x", "train": ["s000"], "test": ["s050"]}])
        for f, n in (("0.07", 7), ("0.29", 29), ("0.071", 8), ("0", 0)):
            self.assertEqual(gate(["--samples", s, "--splits", p, "--embargo-frac", f])[1]["embargo"], n)

    def test_fix_never_overwrites_an_input(self):
        s, p = self.files(self.daily(10, 1), [{"split": "x", "train": ["s004"], "test": ["s005"]}])
        for target in (s, p):
            before = open(target).read()
            self.assertEqual(gate(["--samples", s, "--splits", p, "--fix", target])[0], 2)
            self.assertEqual(open(target).read(), before)


class TestSpeed(Base):
    @unittest.skipIf(os.environ.get("PURGE_GATE_SKIP_SPEED") == "1", "skipped by mutate.py")
    def test_speed(self):
        n = 100000
        rows = [{"id": "s%d" % i, "t0": i, "t1": i + 20} for i in range(n)]
        ids = [r["id"] for r in rows]
        splits = [{"split": "f%d" % k, "test": ids[k * 20000:(k + 1) * 20000],
                   "train": ids[:k * 20000] + ids[(k + 1) * 20000:]} for k in range(5)]
        s, p = self.files(rows, splits)
        t = time.time()
        code, rep, _ = gate(["--samples", s, "--splits", p, "--embargo", "50"])
        dt = time.time() - t
        self.assertEqual(rep["counts"], {"OVERLAP": 20 * 8, "EMBARGO": 50 * 4})
        print("\n[speed] 100k samples x 5 folds: %.1f s" % dt, file=sys.stderr)
        self.assertLess(dt, 60)


if __name__ == "__main__":
    unittest.main()
