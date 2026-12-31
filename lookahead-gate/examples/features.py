"""Example features. Contract: f(bars) -> list, one value per bar, None = no value.
bars is a list of dicts with keys ts, open, high, low, close, volume."""
import random


def good_sma10(bars):
    c = [b["close"] for b in bars]
    return [None if i < 9 else sum(c[i - 9:i + 1]) / 10 for i in range(len(c))]


def good_ema20(bars):
    out, e, a = [], None, 2 / 21
    for b in bars:
        e = b["close"] if e is None else a * b["close"] + (1 - a) * e
        out.append(e)
    return out


# --- leaky on purpose -------------------------------------------------
def bad_centered_ma(bars):
    """Mean of close[t-1..t+1], clipped at the edges: uses t+1."""
    c, n = [b["close"] for b in bars], len(bars)
    return [sum(c[max(0, i - 1):min(n, i + 2)]) / len(c[max(0, i - 1):min(n, i + 2)]) for i in range(n)]


def bad_forward_return(bars):
    """Next bar's return used as a feature. Last bar has none."""
    c = [b["close"] for b in bars]
    return [c[i + 1] / c[i] - 1 for i in range(len(c) - 1)] + ([None] if c else [])


def bad_global_zscore(bars):
    """z-score with mean/std of the whole sample."""
    c = [b["close"] for b in bars]
    m = sum(c) / len(c)
    sd = (sum((x - m) ** 2 for x in c) / len(c)) ** 0.5
    return [0.0 if sd == 0 else (x - m) / sd for x in c]


def gappy_close(bars):
    """close with every 5th bar missing (stands in for a series with gaps)."""
    return [None if i % 5 == 0 else b["close"] for i, b in enumerate(bars)]


def bad_backfill(bars):
    """Fill missing values from the next known one (backward fill)."""
    raw = gappy_close(bars)
    out, nxt = [None] * len(raw), None
    for i in range(len(raw) - 1, -1, -1):
        if raw[i] is not None:
            nxt = raw[i]
        out[i] = nxt
    return out


# --- other failure modes ----------------------------------------------
def random_feature(bars):
    return [random.random() for _ in bars]


def mutates_input(bars):
    for b in bars:
        b["close"] = round(b["close"], 1)
    return [b["close"] for b in bars]
