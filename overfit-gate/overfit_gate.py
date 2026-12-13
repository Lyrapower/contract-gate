#!/usr/bin/env python3
"""overfit-gate: zero-dependency backtest overfitting gate.

Input: CSV of per-period returns, one column per strategy trial (every
variant the search actually tried), one row per period, same rows for all.

Computes for the best in-sample trial:
  - Sharpe ratio (non-annualized), skew, raw kurtosis
  - PSR(0), expected max Sharpe under the null SR0, DSR = PSR(SR0)
    (Bailey & Lopez de Prado 2014)
  - PBO via CSCV (Bailey, Borwein, Lopez de Prado, Zhu 2015)

Exit codes: 0 pass, 1 gate failed, 2 bad input / cannot evaluate.
Only Python standard library.
"""
import argparse
import csv
import itertools
import json
import math
import sys
from statistics import NormalDist

VERSION = "1.0"
EULER_GAMMA = 0.5772156649015329
_N = NormalDist()


class InputError(Exception):
    pass


# ---------- statistics ----------

def moments(xs):
    """mean, population std, skew, raw kurtosis (normal = 3)."""
    n = len(xs)
    m = sum(xs) / n
    d = [x - m for x in xs]
    m2 = sum(v * v for v in d) / n
    if m2 <= 0:
        return m, 0.0, 0.0, 0.0
    m3 = sum(v ** 3 for v in d) / n
    m4 = sum(v ** 4 for v in d) / n
    return m, math.sqrt(m2), m3 / m2 ** 1.5, m4 / m2 ** 2


def sharpe(xs):
    m, s, _, _ = moments(xs)
    if s == 0:
        raise InputError("zero variance series, Sharpe undefined")
    return m / s


def psr(sr, sr_star, t, skew, kurt):
    """Probabilistic Sharpe Ratio. kurt is raw kurtosis."""
    if t < 2:
        raise InputError("need at least 2 observations")
    var = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    if var <= 0:
        raise InputError("PSR denominator non-positive (extreme skew/kurtosis)")
    z = (sr - sr_star) * math.sqrt(t - 1) / math.sqrt(var)
    return _N.cdf(z)


def expected_max_sr(n_trials, sr_var):
    """SR0: expected maximum Sharpe of n_trials under the null."""
    if n_trials < 2:
        return 0.0
    a = _N.inv_cdf(1.0 - 1.0 / n_trials)
    b = _N.inv_cdf(1.0 - 1.0 / (n_trials * math.e))
    return math.sqrt(sr_var) * ((1.0 - EULER_GAMMA) * a + EULER_GAMMA * b)


# ---------- CSCV / PBO ----------

def _perf(n, s1, s2, metric):
    mean = s1 / n
    if metric == "mean":
        return mean
    var = s2 / n - mean * mean
    if var <= 1e-300:
        return math.inf if mean > 0 else (-math.inf if mean < 0 else 0.0)
    return mean / math.sqrt(var)


def pbo_cscv(cols, s, metric="sharpe"):
    """cols: list of N return lists, equal length T. Returns dict."""
    n_trials = len(cols)
    t = len(cols[0])
    blk = t // s
    drop = t - blk * s
    # per-block sufficient stats [trial][block] = (sum, sumsq)
    stats = []
    for c in cols:
        c = c[drop:]
        row = []
        for b in range(s):
            seg = c[b * blk:(b + 1) * blk]
            row.append((sum(seg), sum(v * v for v in seg)))
        stats.append(row)
    total = [(sum(a for a, _ in r), sum(q for _, q in r)) for r in stats]
    half_n = blk * (s // 2)
    logits = []
    overfit = 0
    combos = 0
    for combo in itertools.combinations(range(s), s // 2):
        combos += 1
        is_perf = []
        oos_perf = []
        for k in range(n_trials):
            a = sum(stats[k][b][0] for b in combo)
            q = sum(stats[k][b][1] for b in combo)
            is_perf.append(_perf(half_n, a, q, metric))
            oos_perf.append(_perf(half_n, total[k][0] - a, total[k][1] - q, metric))
        best = max(range(n_trials), key=lambda k: (is_perf[k], -k))
        # OOS rank 1..N, ties ranked low (conservative)
        rank = 1 + sum(1 for k in range(n_trials) if oos_perf[k] < oos_perf[best])
        w = rank / (n_trials + 1.0)
        lam = math.log(w / (1.0 - w))
        logits.append(lam)
        if lam <= 0:
            overfit += 1
    return {"pbo": overfit / combos, "combinations": combos,
            "rows_dropped": drop, "block_len": blk,
            "logit_median": sorted(logits)[len(logits) // 2]}


# ---------- input ----------

def load_csv(path, skip_first_col=False):
    try:
        with open(path, newline="") as f:
            rows = list(csv.reader(f))
    except OSError as e:
        raise InputError(f"cannot read {path}: {e}")
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise InputError("need a header row and data rows")
    header = [h.strip() for h in rows[0]]
    if skip_first_col:
        header = header[1:]
    if len(header) < 2:
        raise InputError("need at least 2 trial columns")
    if len(set(header)) != len(header):
        raise InputError("duplicate trial names in header")
    cols = [[] for _ in header]
    for i, r in enumerate(rows[1:], start=2):
        if skip_first_col:
            r = r[1:]
        if len(r) != len(header):
            raise InputError(f"line {i}: {len(r)} fields, header has {len(header)}")
        for j, cell in enumerate(r):
            try:
                v = float(cell)
            except ValueError:
                raise InputError(f"line {i} col {header[j]!r}: not a number: {cell!r}")
            if not math.isfinite(v):
                raise InputError(f"line {i} col {header[j]!r}: non-finite value")
            if v <= -1.0:
                raise InputError(f"line {i} col {header[j]!r}: return {v} <= -100%")
            cols[j].append(v)
    return header, cols


# ---------- gate ----------

def evaluate(header, cols, n_trials=None, s=16, metric="sharpe",
             dsr_min=0.95, pbo_max=0.5, ppy=252):
    t = len(cols[0])
    n_cols = len(cols)
    if s < 2 or s % 2:
        raise InputError("--splits must be an even number >= 2")
    if t < 2 * s:
        raise InputError(f"T={t} rows too short for {s} splits (need >= {2 * s})")
    if n_trials is None:
        n_trials = n_cols
    if n_trials < n_cols:
        raise InputError(f"--n-trials {n_trials} < {n_cols} columns provided")
    srs = []
    for name, c in zip(header, cols):
        m, sd, _, _ = moments(c)
        if sd == 0:
            raise InputError(f"trial {name!r} has zero variance")
        srs.append(m / sd)
    mu = sum(srs) / n_cols
    sr_var = sum((x - mu) ** 2 for x in srs) / (n_cols - 1)
    best = max(range(n_cols), key=lambda k: (srs[k], -k))
    _, _, sk, ku = moments(cols[best])
    sr = srs[best]
    sr0 = expected_max_sr(n_trials, sr_var)
    p0 = psr(sr, 0.0, t, sk, ku)
    dsr = psr(sr, sr0, t, sk, ku)
    pb = pbo_cscv(cols, s, metric)
    reasons = []
    if dsr < dsr_min:
        reasons.append(f"DSR {dsr:.3f} < {dsr_min}")
    if pb["pbo"] > pbo_max:
        reasons.append(f"PBO {pb['pbo']:.3f} > {pbo_max}")
    return {
        "version": VERSION,
        "T": t, "columns": n_cols, "n_trials": n_trials,
        "best_trial": header[best],
        "sr": sr, "sr_annualized": sr * math.sqrt(ppy),
        "skew": sk, "kurtosis_raw": ku,
        "sr_var_across_trials": sr_var,
        "sr0_expected_max": sr0,
        "psr0": p0, "dsr": dsr,
        "pbo": pb["pbo"], "cscv": pb, "metric": metric,
        "thresholds": {"dsr_min": dsr_min, "pbo_max": pbo_max},
        "pass": not reasons, "reasons": reasons,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("csv")
    ap.add_argument("--n-trials", type=int, help="trials actually run (>= columns)")
    ap.add_argument("--splits", type=int, default=16)
    ap.add_argument("--metric", choices=["sharpe", "mean"], default="sharpe")
    ap.add_argument("--dsr-min", type=float, default=0.95)
    ap.add_argument("--pbo-max", type=float, default=0.5)
    ap.add_argument("--periods-per-year", type=float, default=252)
    ap.add_argument("--skip-first-col", action="store_true",
                    help="first column is a date/index")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        if not (0 <= a.dsr_min <= 1 and 0 <= a.pbo_max <= 1):
            raise InputError("thresholds must be in [0, 1]")
        header, cols = load_csv(a.csv, a.skip_first_col)
        r = evaluate(header, cols, a.n_trials, a.splits, a.metric,
                     a.dsr_min, a.pbo_max, a.periods_per_year)
    except InputError as e:
        print(f"overfit-gate: INPUT ERROR: {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(r, indent=2, default=str))
    else:
        print(f"overfit-gate {VERSION}: T={r['T']} columns={r['columns']} "
              f"n_trials={r['n_trials']}")
        print(f"best trial      {r['best_trial']}  SR={r['sr']:.4f} "
              f"(ann {r['sr_annualized']:.2f})  skew={r['skew']:.2f} "
              f"kurt={r['kurtosis_raw']:.2f}")
        print(f"PSR(0)          {r['psr0']:.4f}")
        print(f"SR0 (exp. max)  {r['sr0_expected_max']:.4f}")
        print(f"DSR             {r['dsr']:.4f}  (min {a.dsr_min})")
        print(f"PBO (CSCV)      {r['pbo']:.4f}  (max {a.pbo_max}, "
              f"{r['cscv']['combinations']} combos, metric {r['metric']}, "
              f"rows dropped {r['cscv']['rows_dropped']})")
        print("PASS" if r["pass"] else "FAIL: " + "; ".join(r["reasons"]))
    return 0 if r["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
