#!/usr/bin/env python3
"""purge-gate v1.1 — cross-validation split leakage gate for labels that span time.

Zero dependencies (Python 3 standard library).

A label built from future data (e.g. "return over the next 5 days") spans an interval
[t0, t1]. If a training sample's interval overlaps a test sample's interval, the model
trains on information the test score uses. Purging removes those training samples;
an embargo also removes the first training samples right after each test block
(Lopez de Prado, Advances in Financial Machine Learning, 2018, ch. 7).

Inputs
  --samples  JSONL  {"id": str, "t0": T, "t1": T}   T = integer, or ISO-8601 string with a
                    time zone; one kind for the whole file; t1 >= t0
  --splits   JSONL  {"split": str, "train": [id, ...], "test": [id, ...]}

Findings per split
  SAME_ID_IN_TRAIN_AND_TEST  an id in both lists
  OVERLAP                    a training interval intersects some test interval (closed)
  EMBARGO                    a training sample among the first --embargo samples whose t0 is
                             after the block's last test label end (samples ordered by t0, t1, id)
  TRAIN_AFTER_TEST           with --walk-forward: a training interval ends at or after the
                             first test t0

Exit codes: 0 no findings · 1 findings · 2 bad input.
--fix OUT writes the splits with the flagged training ids removed (test lists unchanged;
SAME_ID ids are removed from train).
"""
import argparse
import bisect
import datetime as dt
import json
import math
import os
import sys

VERSION = "1.1"


class BadInput(Exception):
    pass


def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise BadInput("duplicate key %r" % k)
        out[k] = v
    return out


def _reject_const(name):
    raise BadInput("non-finite number %s" % name)


def read_jsonl(path, label):
    try:
        fh = open(path, encoding="utf-8-sig")
    except OSError as e:
        raise BadInput("%s: cannot open %s (%s)" % (label, path, e.strerror))
    rows = []
    with fh:
        for ln, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line, object_pairs_hook=_no_dupes, parse_constant=_reject_const)
            except BadInput as e:
                raise BadInput("%s line %d: %s" % (label, ln, e))
            except ValueError as e:
                raise BadInput("%s line %d: not JSON (%s)" % (label, ln, e))
            if not isinstance(obj, dict):
                raise BadInput("%s line %d: not an object" % (label, ln))
            rows.append((ln, obj))
    return rows


def _keys(obj, allowed, where):
    extra = set(obj) - set(allowed)
    if extra:
        raise BadInput("%s: unknown field(s) %s" % (where, sorted(extra)))
    missing = [k for k in allowed if k not in obj]
    if missing:
        raise BadInput("%s: missing field(s) %s" % (where, missing))


def _time(v, where, key):
    """Return (kind, value): kind 'int' or 'iso'; iso values become UTC epoch microseconds."""
    if isinstance(v, bool):
        raise BadInput("%s: %s must be an integer or ISO-8601 string" % (where, key))
    if isinstance(v, int):
        return "int", v
    if isinstance(v, str):
        s = v.strip()
        if s.endswith("Z") or s.endswith("z"):
            s = s[:-1] + "+00:00"
        try:
            d = dt.datetime.fromisoformat(s)
        except ValueError:
            raise BadInput("%s: %s is not ISO-8601: %r" % (where, key, v))
        if d.tzinfo is None or d.utcoffset() is None:
            raise BadInput("%s: %s has no time zone: %r" % (where, key, v))
        delta = d - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
        return "iso", (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds
    raise BadInput("%s: %s must be an integer or ISO-8601 string" % (where, key))


def load_samples(path):
    samples, kind = {}, None
    for ln, o in read_jsonl(path, "samples"):
        where = "samples line %d" % ln
        _keys(o, ("id", "t0", "t1"), where)
        sid = o["id"]
        if not isinstance(sid, str) or not sid.strip():
            raise BadInput("%s: id must be a non-empty string" % where)
        if sid in samples:
            raise BadInput("%s: duplicate id %r" % (where, sid))
        k0, t0 = _time(o["t0"], where, "t0")
        k1, t1 = _time(o["t1"], where, "t1")
        if k0 != k1 or (kind is not None and k0 != kind):
            raise BadInput("%s: mixes integer and ISO times" % where)
        kind = k0
        if t1 < t0:
            raise BadInput("%s: t1 is before t0" % where)
        samples[sid] = (t0, t1)
    if not samples:
        raise BadInput("samples: file has no samples")
    return samples


def _id_list(o, key, where, samples):
    v = o[key]
    if not isinstance(v, list):
        raise BadInput("%s: %s must be a list of ids" % (where, key))
    seen = set()
    for x in v:
        if not isinstance(x, str):
            raise BadInput("%s: %s ids must be strings" % (where, key))
        if x not in samples:
            raise BadInput("%s: %s id %r is not in the samples file" % (where, key, x))
        if x in seen:
            raise BadInput("%s: %s lists id %r twice" % (where, key, x))
        seen.add(x)
    return list(v)


def load_splits(path, samples):
    splits, names = [], set()
    for ln, o in read_jsonl(path, "splits"):
        where = "splits line %d" % ln
        _keys(o, ("split", "train", "test"), where)
        name = o["split"]
        if not isinstance(name, str) or not name.strip():
            raise BadInput("%s: split must be a non-empty string" % where)
        if name in names:
            raise BadInput("%s: duplicate split %r" % (where, name))
        names.add(name)
        train = _id_list(o, "train", where, samples)
        test = _id_list(o, "test", where, samples)
        if not train or not test:
            raise BadInput("%s: train and test must both be non-empty" % where)
        splits.append({"split": name, "train": train, "test": test})
    if not splits:
        raise BadInput("splits: file has no splits")
    return splits


def merged(intervals):
    """Union of closed intervals as a sorted list of disjoint [a, b]."""
    out = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1]:
            if b > out[-1][1]:
                out[-1][1] = b
        else:
            out.append([a, b])
    return out


def hits(union, starts, a, b):
    """True if closed [a, b] intersects any interval of the union."""
    i = bisect.bisect_right(starts, b) - 1
    return i >= 0 and union[i][1] >= a


def check_split(sp, samples, order, pos, embargo, walk_forward):
    findings = []
    test = set(sp["test"])
    both = [i for i in sp["train"] if i in test]
    for i in sorted(both):
        findings.append({"code": "SAME_ID_IN_TRAIN_AND_TEST", "id": i})
    train = [i for i in sp["train"] if i not in test]
    union = merged([samples[i] for i in test])
    starts = [u[0] for u in union]
    bad = set(both)
    for i in train:
        a, b = samples[i]
        if hits(union, starts, a, b):
            findings.append({"code": "OVERLAP", "id": i})
            bad.add(i)
    if embargo:
        train_set = set(train)
        tpos = sorted(pos[i] for i in test)
        ends = [p for k, p in enumerate(tpos) if k + 1 == len(tpos) or tpos[k + 1] != p + 1]
        t0s = [samples[i][0] for i in order]
        begin = 0
        for p in ends:
            # v1.1: the window starts after the block's last label END; samples before that
            # already overlap, so counting them would use up the embargo without removing anything
            last_end = max(samples[order[x]][1] for x in tpos[begin:bisect.bisect_right(tpos, p)])
            begin = bisect.bisect_right(tpos, p)
            start = bisect.bisect_right(t0s, last_end)
            for q in range(start, min(start + embargo, len(order))):
                sid = order[q]
                if sid in train_set and sid not in bad:
                    findings.append({"code": "EMBARGO", "id": sid, "after_test_id": order[p]})
                    bad.add(sid)
    if walk_forward:
        first = min(samples[i][0] for i in test)
        for i in train:
            if i not in bad and samples[i][1] >= first:
                findings.append({"code": "TRAIN_AFTER_TEST", "id": i})
                bad.add(i)
    kept = [i for i in sp["train"] if i not in bad]
    return findings, kept


def run(argv):
    p = argparse.ArgumentParser(prog="purge_gate.py", description="CV split leakage gate")
    p.add_argument("--samples", required=True)
    p.add_argument("--splits", required=True)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--embargo", type=int, default=0, help="samples after each test block's last label end (default 0)")
    g.add_argument("--embargo-frac", type=float, help="embargo = ceil(frac * number of samples)")
    p.add_argument("--walk-forward", action="store_true")
    p.add_argument("--fix", metavar="OUT")
    p.add_argument("--json", action="store_true")
    p.add_argument("--version", action="version", version="purge-gate " + VERSION)
    try:
        args = p.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    try:
        if args.embargo < 0:
            raise BadInput("--embargo must be >= 0")
        samples = load_samples(args.samples)
        if args.embargo_frac is not None:
            if not (0.0 <= args.embargo_frac < 1.0) or math.isnan(args.embargo_frac):
                raise BadInput("--embargo-frac must be in [0, 1)")
            embargo = math.ceil(args.embargo_frac * len(samples) - 1e-9)  # 0.07 * 100 is 7, not 8
        else:
            embargo = args.embargo
        splits = load_splits(args.splits, samples)
        if args.fix and os.path.exists(args.fix) and any(
                os.path.samefile(args.fix, x) for x in (args.samples, args.splits)):
            raise BadInput("--fix would overwrite an input file")
    except BadInput as e:
        print("purge-gate: bad input: %s" % e, file=sys.stderr)
        return 2

    order = sorted(samples, key=lambda i: (samples[i][0], samples[i][1], i))
    pos = {sid: k for k, sid in enumerate(order)}
    report_splits, fixed, counts = [], [], {}
    for sp in splits:
        findings, kept = check_split(sp, samples, order, pos, embargo, args.walk_forward)
        for f in findings:
            counts[f["code"]] = counts.get(f["code"], 0) + 1
        report_splits.append({"split": sp["split"], "n_train": len(sp["train"]), "n_test": len(sp["test"]),
                              "n_removed": len(sp["train"]) - len(kept), "findings": findings})
        fixed.append({"split": sp["split"], "train": kept, "test": sp["test"]})
    code = 1 if counts else 0
    if args.fix:
        try:
            with open(args.fix, "w", encoding="utf-8") as fh:
                for row in fixed:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as e:
            print("purge-gate: cannot write %s (%s)" % (args.fix, e.strerror), file=sys.stderr)
            return 2
    report = {"tool": "purge-gate", "version": VERSION, "verdict": "FAIL" if code else "PASS", "exit": code,
              "n_samples": len(samples), "embargo": embargo, "walk_forward": args.walk_forward,
              "counts": counts, "splits": report_splits}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True))
    else:
        print("purge-gate %s: %s (exit %d) — %d samples, %d splits, embargo %d"
              % (VERSION, report["verdict"], code, len(samples), len(splits), embargo))
        for s in report_splits:
            c = {}
            for f in s["findings"]:
                c[f["code"]] = c.get(f["code"], 0) + 1
            print("  %s: train %d test %d removed %d %s" % (s["split"], s["n_train"], s["n_test"], s["n_removed"],
                                                           " ".join("%s %d" % kv for kv in sorted(c.items()))))
    return code


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
