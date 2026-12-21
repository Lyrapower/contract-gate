#!/usr/bin/env python3
"""Write examples/: one option quote tape and three fill logs of the same five round trips.
touch    - buys at ask, sells at bid (honest)            -> exit 0, loses money
mid      - every fill at mid                              -> exit 1, BETTER_THAN_TOUCH x10 + EDGE_FROM_FILLS
peek     - buys use the ask from 30 s after the fill      -> exit 1, LOOKAHEAD_QUOTE / BETTER_THAN_TOUCH
Numbers are fixed by hand, no randomness."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "examples")

# (day, entry bid, entry ask, ask 30 s later, exit bid, exit ask)
TRIPS = [
    ("2026-11-24", 12.80, 13.00, 12.70, 12.90, 13.10),
    ("2026-11-25", 2.35, 2.45, 2.30, 2.40, 2.55),
    ("2026-11-30", 7.90, 8.10, 7.85, 8.05, 8.25),
    ("2026-12-02", 2.28, 2.38, 2.25, 2.33, 2.45),
    ("2026-12-03", 1.36, 1.42, 1.34, 1.40, 1.48),
]


def main():
    os.makedirs(OUT, exist_ok=True)
    q = ["ts,symbol,bid,ask,bid_size,ask_size"]
    touch, mid, peek = [], [], []
    for i, (day, eb, ea, ea30, xb, xa) in enumerate(TRIPS, start=1):
        sym = f"OPT{i}"
        t_in, t_peek, t_out = f"{day}T10:30:00-05:00", f"{day}T10:30:35-05:00", f"{day}T13:00:00-05:00"
        q.append(f"{t_in},{sym},{eb:.2f},{ea:.2f},20,20")
        q.append(f"{t_peek},{sym},{ea30 - 0.10:.2f},{ea30:.2f},20,20")
        q.append(f"{t_out},{sym},{xb:.2f},{xa:.2f},20,20")
        fin, fout = f"{day}T10:30:05-05:00", f"{day}T13:00:05-05:00"
        base = {"symbol": sym, "qty": 1, "fee": 0.04}
        touch.append({**base, "id": f"b{i}", "ts": fin, "side": "buy", "price": ea, "decision_ts": t_in})
        touch.append({**base, "id": f"s{i}", "ts": fout, "side": "sell", "price": xb, "decision_ts": t_out})
        mid.append({**base, "id": f"b{i}", "ts": fin, "side": "buy", "price": round((eb + ea) / 2, 4), "decision_ts": t_in})
        mid.append({**base, "id": f"s{i}", "ts": fout, "side": "sell", "price": round((xb + xa) / 2, 4), "decision_ts": t_out})
        peek.append({**base, "id": f"b{i}", "ts": fin, "side": "buy", "price": ea30, "decision_ts": t_in, "quote_ts": t_peek})
        peek.append({**base, "id": f"s{i}", "ts": fout, "side": "sell", "price": xb, "decision_ts": t_out})
    with open(os.path.join(OUT, "quotes.csv"), "w") as f:
        f.write("\n".join(q) + "\n")
    for name, rows in (("touch", touch), ("mid", mid), ("peek", peek)):
        with open(os.path.join(OUT, f"fills_{name}.jsonl"), "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
