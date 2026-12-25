"""Sequential delivery trials against one already-running loopback server."""
import argparse
import json
import math
import platform
import secrets
import statistics

from deliver_bench import run


def measure(port, model, repeats, timeout, context, style="plain"):
    rows = []

    def trial(case, limit=128):
        expected = secrets.token_hex(6)
        prompt = f"Repeat the following string verbatim. No markdown, no backticks, no other words.\n{expected}"
        if style == "code":
            prompt = f"Copy this code exactly. Output only the code, without punctuation or explanation. Code: {expected}"
        row = {"case": case, "accepted": False, "max_tokens": limit}
        rows.append(row)
        if case != "needle":
            row["expected"] = expected
        try:
            result = run(f"http://127.0.0.1:{port}", model, prompt, limit,
                         context if case == "needle" else 0, timeout, local_check=True)
        except (OSError, ValueError, TypeError, OverflowError) as exc:
            row["error"] = type(exc).__name__
            return
        row["report"] = result
        if case == "cut":
            allowed = {"not_cut_by_max_tokens", "natural_text_stop"}
            failed = {k for k, ok in result["checks"].items() if not ok}
            row["control_observed"] = (result["finish_reason"] == "length"
                                       and failed == allowed and result["output_tokens"] == 1)
            return
        exact = (result["chars"] == len(result["text_head"])
                 and result["text_head"].strip() == expected)
        row["accepted"] = result["ok"] and (case == "needle" or exact)
        if not row["accepted"]:
            result["metrics_scope"] = "unaccepted_observed_text"

    trial("warmup")
    trial("cut", 1)
    for _ in range(repeats):
        trial("copy")
        trial("needle")
    summary = {}
    for case in ("copy", "needle"):
        valid = [r["report"] for r in rows if r["case"] == case and r["accepted"]]
        stats = {"attempts": repeats, "accepted": len(valid)}
        for key in ("ttft_s", "total_s", "tok_per_s_user"):
            samples = sorted(r[key] for r in valid if r[key] is not None)
            if samples:
                stats[key] = {"n": len(samples), "median": statistics.median(samples),
                              "p95": samples[math.ceil(.95 * len(samples)) - 1]}
        summary[case] = stats
    return {"style": style, "system": platform.system(), "release": platform.release(),
            "arch": platform.machine(), "python": platform.python_version(),
            "model": model, "port": port, "needle_chars": context, "timeout_s": timeout,
            "ok": all(r.get("control_observed", r["accepted"]) for r in rows),
            "summary": summary, "trials": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--context", type=int, default=512)
    parser.add_argument("--style", choices=("plain", "code"), default="plain")
    a = parser.parse_args()
    if not (1 <= a.port <= 65535 and 1 <= a.repeats <= 100 and 1 <= a.context <= 100000
            and 0 < a.timeout <= 3600 and a.model.strip()):
        parser.error("check port, model, repeats (1–100), context (1–100000), timeout (0–3600]")
    receipt = measure(a.port, a.model, a.repeats, a.timeout, a.context, a.style)
    print(json.dumps(receipt, indent=2, allow_nan=False))
    raise SystemExit(0 if receipt["ok"] else 1)
