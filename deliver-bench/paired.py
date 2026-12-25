"""Counterbalanced exact-copy trials on an existing loopback endpoint."""
import argparse
import hashlib
import json
import math
import platform
import random
import statistics

from deliver_bench import run

TEMPLATES = {
    "code": "Copy this code exactly. Output only the code, without punctuation or explanation. Code: {}",
    "plain": "Repeat the following string verbatim. No markdown, no backticks, no other words.\n{}",
}


def design(seed, pairs):
    if not 2 <= pairs <= 200 or pairs % 2:
        raise ValueError("use an even number of pairs from 2 to 200")
    rng = random.Random(seed)
    order = ["code", "plain"] * (pairs // 2)
    rng.shuffle(order)
    codes = [f"{rng.getrandbits(48):012x}" for _ in order]
    if len(set(codes)) != pairs:
        raise ValueError("duplicate code")
    return list(zip(codes, order))


def trial(port, model, timeout, style, expected, limit=128):
    row = {"style": style, "accepted": False}
    try:
        r = run(f"http://127.0.0.1:{port}", model, TEMPLATES[style].format(expected),
                max_tokens=limit, timeout=timeout, local_check=True)
    except (ValueError, OSError, OverflowError) as exc:
        row["error"] = type(exc).__name__
        return row
    row.update(stream_ok=r["ok"], text=r["text_head"], finish=r["finish_reason"],
               failed=[k for k, v in r["checks"].items() if not v],
               tokens=r["output_tokens"], ttft=r["ttft_s"], seconds=r["total_s"])
    row["accepted"] = (r["ok"] and r["chars"] == len(r["text_head"])
                       and r["text_head"].strip() == expected)
    return row


def summarize(rows):
    counts = {}
    for first in ("all", "code", "plain"):
        block = [p for p in rows if first == "all" or p["first"] == first]
        tally = dict(both=0, neither=0, code=0, plain=0)
        for p in block:
            yes = [r["style"] for r in p["runs"] if r["accepted"]]
            tally[("both" if len(yes) == 2 else yes[0] if yes else "neither")] += 1
        counts[first] = tally
    a, b = counts["all"]["code"], counts["all"]["plain"]
    n = a + b
    p = min(1, 2 * sum(math.comb(n, i) for i in range(min(a, b)+1)) / 2**n)
    medians = {}
    for style in TEMPLATES:
        times = [r["seconds"] for pair in rows for r in pair["runs"]
                 if r["style"] == style and r["accepted"]]
        medians[style] = statistics.median(times) if times else None
    return dict(by_first=counts, exact_two_sided_p=p, accepted_median_s=medians)


def measure(port, model, seed, pairs, timeout):
    plan = design(seed, pairs)
    rows = []
    result = dict(model=model, port=port, seed=seed, timeout=timeout,
                  system=platform.system(), arch=platform.machine(), python=platform.python_version(),
                  design_sha256=hashlib.sha256(json.dumps([plan, TEMPLATES]).encode()).hexdigest(),
                  pairs=rows)
    result["warmups"] = [trial(port, model, timeout, s, "abc123789def") for s in TEMPLATES]
    cut = result["cut"] = trial(port, model, timeout, "plain", "76b832d4fd17", 1)
    for code, first in plan:
        order = [first, "plain" if first == "code" else "code"]
        rows.append(dict(expected=code, first=first,
                         runs=[trial(port, model, timeout, s, code) for s in order]))
    result["valid"] = (cut.get("tokens") == 1 and cut.get("finish") == "length"
                       and set(cut["failed"]) == {"natural_text_stop", "not_cut_by_max_tokens"}
                       and all(r.get("stream_ok") for r in result["warmups"])
                       and all(r.get("stream_ok") for pair in rows for r in pair["runs"]))
    result["summary"] = summarize(rows) if result["valid"] else None
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--seed", type=int, default=1225)
    parser.add_argument("--pairs", type=int, default=20)
    parser.add_argument("--timeout", type=float, default=60)
    a = parser.parse_args()
    if not (1 <= a.port <= 65535 and 0 < a.timeout <= 3600 and a.model.strip()
            and 2 <= a.pairs <= 200 and not a.pairs % 2):
        parser.error("invalid port, timeout, model or pair count")
    receipt = measure(**vars(a))
    print(json.dumps(receipt, indent=2, allow_nan=False))
    raise SystemExit(0 if receipt["valid"] else 1)
