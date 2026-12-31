#!/usr/bin/env python3
"""Tests for pit-gate. Only exit codes and --json fields are asserted, never the printed summary.
Expected values are hand-written or come from an independent linear-scan reference below.
Set PIT_GATE to test another copy (mutate.py does this)."""
import json, os, random, subprocess, sys, tempfile, unittest, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.environ.get("PIT_GATE", os.path.join(HERE, "pit_gate.py"))
HEADER = "symbol,field,period_end,value,published_at\n"


def run(vtext, uses, *args):
    with tempfile.TemporaryDirectory() as d:
        vp, up = os.path.join(d, "v.csv"), os.path.join(d, "u.jsonl")
        with open(vp, "wb") as f:
            f.write(vtext if isinstance(vtext, bytes) else vtext.encode("utf-8"))
        with open(up, "wb") as f:
            if isinstance(uses, bytes):
                f.write(uses)
            elif isinstance(uses, str):
                f.write(uses.encode("utf-8"))
            else:
                f.write("".join(json.dumps(x) + "\n" for x in uses).encode("utf-8"))
        p = subprocess.run([sys.executable, "-B", GATE, "--vintages", vp, "--uses", up, "--json", *args],
                           capture_output=True, text=True, timeout=120)
    out = json.loads(p.stdout) if p.stdout.strip() else None
    return p.returncode, out


def use(i, sym="A", pe="2026-03-31", ts="2026-06-01T00:00:00Z", v=1.0, field="rev"):
    return {"id": i, "symbol": sym, "field": field, "period_end": pe, "decision_ts": ts, "value": v}


V1 = HEADER + "A,rev,2026-03-31,1.0,2026-05-01T12:00:00Z\nA,rev,2026-03-31,2.0,2026-07-01T12:00:00Z\n"


def kinds(out):
    return {p["id"]: p["kinds"] for p in out["per_use"]}


def raw(vtext, uses, *args, env=None):
    """Like run() but without --json: the printed form must not crash either."""
    with tempfile.TemporaryDirectory() as d:
        vp, up = os.path.join(d, "v.csv"), os.path.join(d, "u.jsonl")
        with open(vp, "w", encoding="utf-8", newline="") as f:
            f.write(vtext)
        with open(up, "w", encoding="utf-8", newline="") as f:
            f.write("".join(json.dumps(x) + "\n" for x in uses))
        p = subprocess.run([sys.executable, "-B", GATE, "--vintages", vp, "--uses", up, *args],
                           capture_output=True, env=dict(os.environ, **(env or {})), timeout=60)
    return p.returncode, p.stderr


class TestV11(unittest.TestCase):
    """Cases added in 1.1. Each one passed, crashed or was wrongly refused in 1.0."""
    W = "A,rev,2026-03-31,1.0,2026-05-01T12:00:00Z\n"

    def bad(self, v, uses, *args):
        rc, o = run(v, uses, *args)
        self.assertEqual((rc, o and o["status"]), (2, "BAD_INPUT"), (v[:120], uses, args))

    def test_loose_tolerance_does_not_hide_a_restatement(self):
        v = HEADER + "A,rev,2026-03-31,100.0,2026-05-01T12:00:00Z\nA,rev,2026-03-31,98.0,2026-07-01T12:00:00Z\n"
        for args in (("--rtol", "0.05"), ("--atol", "5")):
            rc, o = run(v, [use("a", v=98.0), use("b", v=100.0), use("c", v=99.0), use("d", v=80.0)], *args)
            self.assertEqual(rc, 1)
            self.assertEqual(kinds(o), {"a": ["RESTATED_VALUE"], "b": ["OK"], "c": ["OK"], "d": ["VALUE_MISMATCH"]})
        rc, o = run(v, [use("a", v=98.0, ts="2026-08-01T00:00:00Z")], "--rtol", "0.05")
        self.assertEqual(rc, 0)
        self.assertEqual((o["rtol"], o["atol"]), (0.05, 0.0))

    def test_loose_tolerance_applies_to_later_version_when_as_of_fails(self):
        v = HEADER + "A,rev,2026-03-31,100.0,2026-05-01T12:00:00Z\nA,rev,2026-03-31,50.0,2026-07-01T12:00:00Z\n"
        rc, o = run(v, [use("a", v=50.4)], "--rtol", "0.02")
        self.assertEqual((rc, kinds(o)), (1, {"a": ["RESTATED_VALUE"]}))

    def test_out_of_range_times_are_bad_input_not_findings(self):
        self.bad(HEADER + "A,rev,0001-01-01,1,0001-01-01T00:00:00+14:00\n", [use("a")])
        self.bad(HEADER + self.W, [use("a", ts="9999-12-31T23:59:59-12:00")])

    def test_lag_near_the_last_date(self):
        v = HEADER + "A,rev,9999-12-01,1,9999-12-02T00:00:00Z\n"
        rc, o = run(v, [use("a", pe="9999-12-01", ts="9999-12-03T00:00:00Z")], "--compare-lag", "3660")
        self.assertEqual(rc, 0)
        self.assertEqual(o["lag_compare"]["lag_says_unknown_but_published"], 1)

    def test_csv_that_cannot_be_read_cleanly(self):
        self.bad(HEADER + "A" * 140000 + self.W[1:], [use("a")])
        self.bad(HEADER + "A\0" + self.W[1:], [use("a")])
        self.bad(HEADER + '"A"x' + self.W[1:], [use("a", sym="Ax")])

    def test_numbers_must_be_plain_decimals(self):
        for s in ("1_0", "\uff11", " 1", "1 ", "0x1", "1e", "."):
            self.bad(HEADER + f"A,rev,2026-03-31,{s},2026-05-01T12:00:00Z\n", [use("a")])
        for s, x in (("1.", 1.0), (".5", 0.5), ("-2e3", -2000.0), ("+7", 7.0)):
            rc, _ = run(HEADER + f"A,rev,2026-03-31,{s},2026-05-01T12:00:00Z\n", [use("a", v=x)])
            self.assertEqual(rc, 0, s)

    def test_time_forms(self):
        self.bad(HEADER + "A,rev,2026-03-31,1,2026-05-01T12:00:00.0000009Z\n", [use("a")])
        self.bad(HEADER + self.W, [use("a", ts="2026-05-01T12:00:00.0000001Z")])
        self.bad(HEADER + "A,rev,2026-W14-2,1,2026-05-01T12:00:00Z\n", [use("a")])
        for s in ("2026-05-01T12:00:00z", "2026-05-01T12:00Z", "2026-05-01 12:00:00.5Z", "2026-05-01T05:00:00-0700"):
            rc, o = run(HEADER + f"A,rev,2026-03-31,1,{s}\n", [use("a", ts="2026-05-01T12:00:00.500Z")])
            self.assertEqual(rc, 0, (s, o))
        rc, _ = run(HEADER + "A,rev,2026-03-31,1,2026-05-01T12:00:00.5Z\n", [use("a", ts="2026-05-01T12:00:00.499999Z")])
        self.assertEqual(rc, 1)

    def test_publication_day_is_read_in_its_own_offset(self):
        rc, _ = run(HEADER + "A,rev,2026-03-31,1,2026-03-31T08:00:00+09:00\n", [use("a")])
        self.assertEqual(rc, 0)
        self.bad(HEADER + "A,rev,2026-03-31,1,2026-03-30T20:00:00-07:00\n", [use("a")])

    def test_line_separator_inside_a_name(self):
        line = json.dumps(use("a", field="r\u2028v"), ensure_ascii=False) + "\n"
        rc, _ = run(HEADER + self.W.replace("rev", "r\u2028v"), line)
        self.assertEqual(rc, 0)

    def test_control_characters_and_lone_surrogates_in_names(self):
        self.bad(HEADER + self.W, [use("\ud800")])
        self.bad(HEADER + self.W, [use("a\nb")])

    def test_printed_form_survives_an_ascii_terminal(self):
        rc, err = raw(HEADER + self.W, [use("\u4e2d", v=5.0)], env={"PYTHONIOENCODING": "ascii"})
        self.assertEqual((rc, err), (1, b""))


class TestExample(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        subprocess.run([sys.executable, "-B", os.path.join(HERE, "make_examples.py"), self.d], check=True)

    def ex(self, name, *args):
        p = subprocess.run([sys.executable, "-B", GATE, "--vintages", os.path.join(self.d, "vintages.csv"),
                            "--uses", os.path.join(self.d, name + ".jsonl"), "--json", *args],
                           capture_output=True, text=True, timeout=60)
        return p.returncode, json.loads(p.stdout)

    def test_pit_passes(self):
        rc, o = self.ex("pit", "--compare-lag", "30")
        self.assertEqual(rc, 0)
        self.assertEqual(o["status"], "PASS")
        self.assertEqual(o["counts"]["OK"], 9)
        self.assertEqual(o["findings"], [])
        self.assertEqual(o["lag_compare"]["lag_says_known_but_unpublished"], 0)

    def test_naive_fails_hand_counted(self):
        rc, o = self.ex("naive", "--compare-lag", "30")
        self.assertEqual(rc, 1)
        self.assertEqual(o["status"], "FAIL")
        want = {"n1": ["USED_BEFORE_PUBLISH"], "n2": ["RESTATED_VALUE"], "n3": ["RESTATED_VALUE"],
                "n4": ["RESTATED_VALUE"], "n5": ["OK"], "n6": ["USED_BEFORE_PUBLISH"],
                "n7": ["USED_BEFORE_PUBLISH"], "n8": ["OK"], "n9": ["USED_BEFORE_PUBLISH"], "n10": ["OK"],
                "n11": ["UNKNOWN_KEY"], "n12": ["VALUE_MISMATCH"]}
        self.assertEqual(kinds(o), want)
        L = o["lag_compare"]
        self.assertEqual((L["checked"], L["lag_says_known_but_unpublished"], L["lag_says_unknown_but_published"]),
                         (11, 4, 0))

    def test_stale_only_with_flag(self):
        self.assertEqual(self.ex("stale")[0], 0)
        rc, o = self.ex("stale", "--require-latest")
        self.assertEqual(rc, 1)
        self.assertEqual(kinds(o), {"s1": ["NEWER_PERIOD_KNOWN"], "s2": ["OK"]})

    def test_unknown_is_not_a_pass(self):
        rc, o = self.ex("unknown")
        self.assertEqual(rc, 3)
        self.assertEqual(o["status"], "UNVERIFIABLE")


class TestBoundaries(unittest.TestCase):
    def test_published_exactly_at_decision_counts_as_known(self):
        rc, o = run(V1, [use("a", ts="2026-05-01T12:00:00Z", v=1.0)])
        self.assertEqual((rc, kinds(o)["a"]), (0, ["OK"]))

    def test_one_second_before_publish(self):
        rc, o = run(V1, [use("a", ts="2026-05-01T11:59:59Z", v=1.0)])
        self.assertEqual((rc, kinds(o)["a"]), (1, ["USED_BEFORE_PUBLISH"]))

    def test_timezone_offsets_compared_as_instants(self):
        # 2026-05-01T05:00:00-07:00 == 12:00Z (known); 04:59:59-07:00 is one second early
        self.assertEqual(run(V1, [use("a", ts="2026-05-01T05:00:00-07:00")])[0], 0)
        self.assertEqual(run(V1, [use("a", ts="2026-05-01T04:59:59-07:00")])[0], 1)

    def test_restatement_boundary(self):
        rc, o = run(V1, [use("a", ts="2026-07-01T11:59:59Z", v=2.0), use("b", ts="2026-07-01T12:00:00Z", v=2.0),
                         use("c", ts="2026-07-01T12:00:00Z", v=1.0)])
        self.assertEqual(rc, 1)
        self.assertEqual(kinds(o), {"a": ["RESTATED_VALUE"], "b": ["OK"], "c": ["VALUE_MISMATCH"]})

    def test_old_value_after_restatement_is_mismatch_not_restated(self):
        rc, o = run(V1, [use("a", ts="2026-08-01T00:00:00Z", v=1.0)])
        self.assertEqual(kinds(o)["a"], ["VALUE_MISMATCH"])

    def test_vintage_row_order_does_not_matter(self):
        rev = HEADER + "A,rev,2026-03-31,2.0,2026-07-01T12:00:00Z\nA,rev,2026-03-31,1.0,2026-05-01T12:00:00Z\n"
        rc, o = run(rev, [use("a", ts="2026-06-01T00:00:00Z", v=1.0), use("b", ts="2026-06-01T00:00:00Z", v=2.0)])
        self.assertEqual(kinds(o), {"a": ["OK"], "b": ["RESTATED_VALUE"]})

    def test_tolerance(self):
        self.assertEqual(run(V1, [use("a", v=1.0 + 1e-12)])[0], 0)
        self.assertEqual(run(V1, [use("a", v=1.0 + 1e-6)])[0], 1)
        self.assertEqual(run(V1, [use("a", v=1.0 + 1e-6)], "--rtol", "1e-5")[0], 0)
        self.assertEqual(run(HEADER + "A,rev,2026-03-31,0,2026-05-01T12:00:00Z\n", [use("a", v=1e-7)])[0], 1)
        self.assertEqual(run(HEADER + "A,rev,2026-03-31,0,2026-05-01T12:00:00Z\n", [use("a", v=1e-7)],
                             "--atol", "1e-6")[0], 0)

    def test_tolerance_is_relative_for_large_values(self):
        v = HEADER + "A,rev,2026-03-31,1000000000.0,2026-05-01T12:00:00Z\n"
        self.assertEqual(run(v, [use("a", v=1000000000.5)])[0], 0)     # 5e-10 relative
        self.assertEqual(run(v, [use("a", v=1000000005.0)])[0], 1)     # 5e-9 relative

    def test_require_latest_counts_first_version_of_newer_period(self):
        v = V1 + "A,rev,2026-06-30,3.0,2026-08-01T00:00:00Z\nA,rev,2026-06-30,3.5,2026-09-01T00:00:00Z\n"
        rc, o = run(v, [use("a", ts="2026-08-15T00:00:00Z", v=2.0)], "--require-latest")
        self.assertEqual((rc, kinds(o)["a"]), (1, ["NEWER_PERIOD_KNOWN"]))

    def test_field_and_symbol_are_part_of_the_key(self):
        rc, o = run(V1, [use("a", field="eps"), use("b", sym="B")])
        self.assertEqual((rc, kinds(o)), (3, {"a": ["UNKNOWN_KEY"], "b": ["UNKNOWN_KEY"]}))

    def test_unknown_plus_failure_is_failure(self):
        rc, o = run(V1, [use("a", sym="B"), use("b", ts="2026-04-01T00:00:00Z")])
        self.assertEqual((rc, o["status"]), (1, "FAIL"))

    def test_require_latest_uses_first_publication_and_strict_period(self):
        v = V1 + "A,rev,2026-06-30,3.0,2026-08-01T00:00:00Z\n"
        self.assertEqual(run(v, [use("a", ts="2026-07-31T23:59:59Z", v=2.0)], "--require-latest")[0], 0)
        rc, o = run(v, [use("a", ts="2026-08-01T00:00:00Z", v=2.0), use("b", pe="2026-06-30", ts="2026-08-01T00:00:00Z", v=3.0)],
                    "--require-latest")
        self.assertEqual(kinds(o), {"a": ["NEWER_PERIOD_KNOWN"], "b": ["OK"]})
        # other field's newer period does not count
        v2 = V1 + "A,eps,2026-06-30,3.0,2026-08-01T00:00:00Z\n"
        self.assertEqual(run(v2, [use("a", ts="2026-08-02T00:00:00Z", v=2.0)], "--require-latest")[0], 0)

    def test_lag_compare_both_directions(self):
        # lag 10: known from 2026-04-10 00:00Z. published 05-01 12:00Z
        rc, o = run(V1, [use("a", ts="2026-04-10T00:00:00Z"), use("b", ts="2026-04-09T23:59:59Z")], "--compare-lag", "10")
        L = o["lag_compare"]
        self.assertEqual((L["checked"], L["lag_says_known_but_unpublished"], L["lag_says_unknown_but_published"]), (2, 1, 0))
        rc, o = run(V1, [use("a", ts="2026-05-02T00:00:00Z")], "--compare-lag", "60")
        L = o["lag_compare"]
        self.assertEqual((L["lag_says_known_but_unpublished"], L["lag_says_unknown_but_published"]), (0, 1))
        self.assertIsNone(run(V1, [use("a")])[1]["lag_compare"])

    def test_bom_and_crlf_accepted(self):
        rc, _ = run(("\ufeff" + V1).replace("\n", "\r\n"), "\ufeff" + json.dumps(use("a")) + "\r\n")
        self.assertEqual(rc, 0)

    def test_json_finding_fields(self):
        rc, o = run(V1, [use("a", ts="2026-04-01T00:00:00Z")])
        f = o["findings"][0]
        self.assertEqual((f["id"], f["kind"], f["symbol"], f["field"], f["period_end"]),
                         ("a", "USED_BEFORE_PUBLISH", "A", "rev", "2026-03-31"))
        self.assertEqual(o["uses"], 1)


def ref_classify(vint, u, rtol=1e-9):
    """Independent reference: linear scan, no sorting assumptions."""
    rows = [r for r in vint if (r[0], r[1], r[2]) == (u["symbol"], u["field"], u["period_end"])]
    if not rows:
        return ["UNKNOWN_KEY"]
    dts = parse(u["decision_ts"])
    known = [r for r in rows if parse(r[4]) <= dts]
    if not known:
        return ["USED_BEFORE_PUBLISH"]
    latest = known[0]
    for r in known:
        if parse(r[4]) > parse(latest[4]):
            latest = r
    eq = lambda a, b: abs(a - b) <= rtol * max(abs(a), abs(b))
    if eq(u["value"], latest[3]):
        return ["OK"]
    if any(eq(u["value"], r[3]) for r in rows if parse(r[4]) > dts):
        return ["RESTATED_VALUE"]
    return ["VALUE_MISMATCH"]


def parse(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


class TestRandomAgainstReference(unittest.TestCase):
    def test_random(self):
        rng = random.Random(20261223)
        base = dt.datetime(2026, 4, 1, tzinfo=dt.timezone.utc)
        for trial in range(150):
            vint, seen = [], set()
            for sym in "AB":
                for pe in ("2026-03-31", "2026-06-30"):
                    for _ in range(rng.randint(0, 3)):
                        while True:
                            t = base + dt.timedelta(days=100 if pe > "2026-04" else 0, hours=rng.randint(0, 2000))
                            if (sym, pe, t) not in seen:
                                break
                        seen.add((sym, pe, t))
                        vint.append((sym, "rev", pe, float(rng.randint(1, 4)), t.strftime("%Y-%m-%dT%H:%M:%SZ")))
            if not vint:
                continue
            text = HEADER + "".join(f"{a},{b},{c},{d},{e}\n" for a, b, c, d, e in vint)
            uses = []
            for k in range(8):
                t = base + dt.timedelta(hours=rng.randint(-100, 2300))
                uses.append(use(f"u{k}", sym=rng.choice("ABC"), pe=rng.choice(("2026-03-31", "2026-06-30")),
                                ts=t.strftime("%Y-%m-%dT%H:%M:%SZ"), v=float(rng.randint(1, 4))))
            rc, o = run(text, uses)
            got = kinds(o)
            want = {x["id"]: ref_classify(vint, x) for x in uses}
            self.assertEqual(got, want, f"trial {trial}")
            fail = any(k[0] in ("USED_BEFORE_PUBLISH", "RESTATED_VALUE", "VALUE_MISMATCH") for k in want.values())
            unk = any(k[0] == "UNKNOWN_KEY" for k in want.values())
            self.assertEqual(rc, 1 if fail else (3 if unk else 0), f"trial {trial}")


class TestBadInput(unittest.TestCase):
    def bad(self, vtext=V1, uses=None, *args):
        rc, o = run(vtext, [use("a")] if uses is None else uses, *args)
        self.assertEqual(rc, 2, (vtext, uses, args))
        self.assertEqual(o["status"], "BAD_INPUT")

    def test_bad_vintages(self):
        cases = [
            "", "symbol,field,period_end,value\nA,rev,2026-03-31,1\n",
            HEADER, HEADER + "A,rev,2026-03-31,1.0\n",
            HEADER + "A,rev,2026-03-31,1.0,2026-05-01T12:00:00Z,x\n",
            HEADER + "A,rev,2026-03-31,1.0,2026-05-01T12:00:00\n",          # no tz
            HEADER + "A,rev,2026-03-31,1.0,yesterday\n",
            HEADER + "A,rev,2026-3-31,1.0,2026-05-01T12:00:00Z\n",
            HEADER + "A,rev,2026-02-30,1.0,2026-05-01T12:00:00Z\n",
            HEADER + "A,rev,2026-03-31,abc,2026-05-01T12:00:00Z\n",
            HEADER + "A,rev,2026-03-31,nan,2026-05-01T12:00:00Z\n",
            HEADER + "A,rev,2026-03-31,inf,2026-05-01T12:00:00Z\n",
            HEADER + ",rev,2026-03-31,1.0,2026-05-01T12:00:00Z\n",
            HEADER + " A,rev,2026-03-31,1.0,2026-05-01T12:00:00Z\n",
            HEADER + "A,,2026-03-31,1.0,2026-05-01T12:00:00Z\n",
            HEADER + "A,rev,2026-03-31,1.0,2026-03-30T23:00:00Z\n",           # published before period end
            V1 + "A,rev,2026-03-31,5.0,2026-05-01T12:00:00Z\n",              # same instant twice
            V1 + "A,rev,2026-03-31,1.0,2026-05-01T05:00:00-07:00\n",          # same instant, other offset
            V1 + "\n",
            b"\xff\xfe" + V1.encode(),
            "symbol;field;period_end;value;published_at\n",
            "symbol,field,period_end,published_at,value\nA,rev,2026-03-31,2026-05-01T12:00:00Z,1.0\n",
            "Symbol,field,period_end,value,published_at\nA,rev,2026-03-31,1.0,2026-05-01T12:00:00Z\n",
        ]
        for c in cases:
            self.bad(c)

    def test_bad_uses(self):
        good = use("a")
        def w(**kw):
            d = dict(good); d.update(kw)
            return d
        def without(k):
            d = dict(good); del d[k]; return d
        cases = [
            [], "", "not json\n", "[1,2]\n", json.dumps(good) + "\n\n",
            [without("value")], [without("id")], [w(extra=1)],
            [w(value="1.0")], [w(value=True)], [w(value=None)],
            [w(decision_ts="2026-06-01T00:00:00")], [w(decision_ts="")], [w(decision_ts=5)],
            [w(period_end="2026/03/31")], [w(symbol="")], [w(symbol=" A")], [w(field=3)], [w(id=7)],
            [good, w()],                                                        # duplicate id
            '{"id":"a","id":"b","symbol":"A","field":"rev","period_end":"2026-03-31","decision_ts":"2026-06-01T00:00:00Z","value":1}\n',
            '{"id":"a","symbol":"A","field":"rev","period_end":"2026-03-31","decision_ts":"2026-06-01T00:00:00Z","value":NaN}\n',
            '{"id":"a","symbol":"A","field":"rev","period_end":"2026-03-31","decision_ts":"2026-06-01T00:00:00Z","value":1e999}\n',
            '{"id":"a","symbol":"A","field":"rev","period_end":"2026-03-31","decision_ts":"2026-06-01T00:00:00Z","value":' + "9" * 400 + "}\n",
            b'\xff' + json.dumps(good).encode() + b"\n",
            "[" * 100000 + "\n",
        ]
        for c in cases:
            self.bad(V1, c)

    def test_latin1_file_rejected_not_guessed(self):
        # would be a clean pass if the bytes were decoded as Latin-1
        v = (HEADER + "A\xe9,rev,2026-03-31,1.0,2026-05-01T12:00:00Z\n").encode("latin-1")
        self.bad(v, [use("a", sym="A\u00e9")])
        u = (json.dumps(use("a"), ensure_ascii=False).replace('"A"', '"A\u00e9"') + "\n").encode("latin-1")
        self.bad(HEADER + "A\u00e9,rev,2026-03-31,1.0,2026-05-01T12:00:00Z\n", u)

    def test_bad_args(self):
        # valid files, so only the argument can make it exit 2
        self.assertEqual(run(V1, [use("a")], "--rtol", "0.49", "--compare-lag", "3660", "--atol", "0")[0], 0)
        for args in (["--rtol", "-1"], ["--rtol", "nan"], ["--rtol", "inf"], ["--rtol", "0.5"], ["--atol", "inf"],
                     ["--atol", "nan"], ["--atol", "-1e-9"], ["--compare-lag", "-1"], ["--compare-lag", "3661"],
                     ["--max-print", "-1"], ["--bogus"], ["--rtol", "x"]):
            rc, _ = run(V1, [use("a")], *args)
            self.assertEqual(rc, 2, args)

    def test_missing_file(self):
        p = subprocess.run([sys.executable, "-B", GATE, "--vintages", "/nonexistent/v.csv", "--uses", "/nonexistent/u", "--json"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["status"], "BAD_INPUT")

    def test_missing_required_args(self):
        p = subprocess.run([sys.executable, "-B", GATE], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
