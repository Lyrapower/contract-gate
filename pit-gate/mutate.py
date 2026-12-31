#!/usr/bin/env python3
"""Mutation check: apply each deliberate bug to a copy of pit_gate.py and require the test suite to fail.
Exit 0 only if every mutant is caught."""
import os, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "pit_gate.py"), encoding="utf-8").read()

MUTANTS = [
    ("bisect_right(times, u[\"decision_ts\"])", "bisect_left(times, u[\"decision_ts\"])"),
    ("asof = lst[i - 1][1]", "asof = lst[-1][1]"),
    ("asof = lst[i - 1][1]", "asof = lst[0][1]"),
    ("later = [p for p, v in lst[i:]", "later = [p for p, v in lst"),
    ("if i == 0:", "if i < 0:"),
    ("for lst in table.values():\n        lst.sort()", "for lst in table.values():\n        pass"),
    ("return abs(a - b) <= max(atol, rtol * max(abs(a), abs(b)))", "return abs(a - b) <= max(atol, rtol)"),
    ("return abs(a - b) <= max(atol, rtol * max(abs(a), abs(b)))", "return abs(a - b) < 1e-3"),
    ("if v.tzinfo is None or v.utcoffset() is None:", "if False:"),
    ("return v.astimezone(dt.timezone.utc), v.date()", "return v.replace(tzinfo=dt.timezone.utc), v.date()"),
    ("if local_day < pe:", "if False:"),
    ("if local_day < pe:", "if pub.date() < pe:"),
    ("if p == pub:", "if False:"),
    ("if not math.isfinite(x):", "if False:"),
    ("if isinstance(x, bool):", "if False:"),
    ("if set(d) != UFIELDS:", "if not UFIELDS <= set(d):"),
    ("if uid in ids:", "if False:"),
    ("if k in d:\n            raise", "if False:\n            raise"),
    ("if isinstance(d[\"value\"], str):", "if False:"),
    ("if header != VCOLS:", "if len(header) != len(VCOLS):"),
    ("if not row:\n            raise", "if not row:\n            continue\n            raise"),
    ("if len(row) != len(VCOLS):", "if len(row) < len(VCOLS):"),
    ("return txt[1:] if txt.startswith(\"\\ufeff\") else txt", "return txt"),
    ("status = \"FAIL\" if failed else (\"UNVERIFIABLE\" if unknown else \"PASS\")",
     "status = \"FAIL\" if failed else \"PASS\""),
    ("status = \"FAIL\" if failed else (\"UNVERIFIABLE\" if unknown else \"PASS\")",
     "status = \"UNVERIFIABLE\" if unknown else (\"FAIL\" if failed else \"PASS\")"),
    ("FAIL_KINDS = (\"USED_BEFORE_PUBLISH\", \"RESTATED_VALUE\", \"VALUE_MISMATCH\", \"NEWER_PERIOD_KNOWN\")",
     "FAIL_KINDS = (\"USED_BEFORE_PUBLISH\", \"RESTATED_VALUE\", \"NEWER_PERIOD_KNOWN\")"),
    ("if p <= u[\"decision_ts\"] and pe > u[\"period_end\"]]", "if pe > u[\"period_end\"]]"),
    ("if p <= u[\"decision_ts\"] and pe > u[\"period_end\"]]", "if p <= u[\"decision_ts\"] and pe >= u[\"period_end\"]]"),
    ("first_pub.setdefault((sym, fld), []).append((lst[0][0], pe))", "first_pub.setdefault((sym, fld), []).append((lst[-1][0], pe))"),
    ("- start >= dt.timedelta(days=compare_lag)", "- start > dt.timedelta(days=compare_lag)"),
    ("if lag_known and not pit_known:", "if lag_known:"),
    ("if pit_known and not lag_known:", "if not lag_known:"),
    ("lag_stats[\"checked\"] += 1", "pass"),
    ("if a.rtol >= 0.5:", "if False:"),
    ("if not math.isfinite(x) or x < 0:", "if x < 0:"),
    ("if a.compare_lag is not None and not (0 <= a.compare_lag <= 3660):", "if False:"),
    ("except (ValueError, RecursionError):", "except ValueError:"),
    ("or v != v.strip():", ":"),
    ("return {\"PASS\": 0, \"FAIL\": 1, \"UNVERIFIABLE\": 3}[r[\"status\"]]", "return {\"PASS\": 0, \"FAIL\": 1, \"UNVERIFIABLE\": 0}[r[\"status\"]]"),
    ("    except OverflowError:\n        raise BadInput(f\"{where}: value", "    except ZeroDivisionError:\n        raise BadInput(f\"{where}: value"),
    ("raise BadInput(\"uses: no rows\")", "pass"),
    ("raise BadInput(f\"{what}: not UTF-8\")", "return raw.decode(\"latin-1\")"),
    ("raise BadInput(\"vintages: no rows\")", "pass"),
    ("if not close(u[\"value\"], asof, TIGHT, 0.0):", "if not ok:"),
    ("r, t = (TIGHT, 0.0) if ok else (rtol, atol)", "r, t = rtol, atol"),
    ("r, t = (TIGHT, 0.0) if ok else (rtol, atol)", "r, t = TIGHT, 0.0"),
    ("elif not ok:", "else:"),
    ("if len(frac) > 7:", "if False:"),
    ("if len(frac) > 7:", "if len(frac) > 6:"),
    ("if zone in (\"Z\", \"z\"):", "if zone in (\"Z\",):"),
    ("    except OverflowError:\n        raise BadInput(f\"{where}: timestamp", "    except ZeroDivisionError:\n        raise BadInput(f\"{where}: timestamp"),
    ("or not DATE_RE.fullmatch(s):", "or len(s) != 10:"),
    ("if not NUM_RE.fullmatch(x):", "if False:"),
    ("strict=True))", "strict=False))"),
    ("except csv.Error as e:", "except ZeroDivisionError as e:"),
    ("lines = txt.split(\"\\n\")", "lines = txt.splitlines() + [\"\"]"),
    ("ch < \" \" or ", ""),
    (" or \"\\ud800\" <= ch <= \"\\udfff\"", ""),
    ("errors=\"backslashreplace\"", "errors=\"strict\""),
    ("\"rtol\": rtol, ", "\"rtol\": 1e-9, "),
]


def killed(mut):
    with tempfile.TemporaryDirectory() as d:
        gp = os.path.join(d, "pit_gate.py")
        with open(gp, "w", encoding="utf-8") as f:
            f.write(mut)
        try:
            p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_pit_gate.py"), "-f"],
                               env=dict(os.environ, PIT_GATE=gp), capture_output=True, timeout=300)
        except subprocess.TimeoutExpired:
            return True
        return p.returncode != 0


def main():
    if killed(SRC):
        print("the unmodified gate does not pass its own tests; mutation results would mean nothing")
        return 1
    jobs, bad = [], 0
    for k, (old, new) in enumerate(MUTANTS):
        if SRC.count(old) != 1:
            print(f"  NOT APPLICABLE #{k}: {old!r} occurs {SRC.count(old)} times")
            bad += 1
            continue
        mut = SRC.replace(old, new)
        if "bisect_left(times" in mut:
            mut = mut.replace("from bisect import bisect_right", "from bisect import bisect_right, bisect_left")
        jobs.append((k, old, new, mut))
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as ex:
        res = list(ex.map(lambda j: killed(j[3]), jobs))
    for (k, old, new, _), ok in zip(jobs, res):
        if not ok:
            print(f"  SURVIVED #{k}: {old!r} -> {new!r}")
    print(f"mutants applied {len(jobs)}, caught {sum(res)}")
    return 0 if jobs and all(res) and not bad else 1


if __name__ == "__main__":
    sys.exit(main())
