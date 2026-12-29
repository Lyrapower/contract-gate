"""Recompute verdicts and describe per-stream failures even for invalid runs."""
from collections import Counter
import json
import sys
from pathlib import Path

import fence_study as f


def audit(path):
    raw = path.read_bytes()
    receipt = json.loads(raw, object_pairs_hook=f.db._unique)
    meta, records = receipt["meta"], receipt["records"]
    analysis = f.evaluate(meta, records)
    if f.canonical(analysis) != f.canonical(receipt["analysis"]):
        raise ValueError("changed analysis")
    counts = {a: Counter(attempts=0, framed=0, natural=0, stream_ok=0) for a in f.PROMPTS}
    for record in records[3:]:
        row = counts[record["trial"]["arm"]]
        row["attempts"] += 1
        if "error" in record:
            row["unavailable"] += 1
            continue
        report = record["report"]
        checks = report["checks"]
        row["framed"] += all(checks[k] for k in (
            "stream_done", "finish_reason_present", "terminal_sequence_valid",
            "no_stream_error", "no_bad_lines", "reported_model_matches"))
        row["natural"] += checks["natural_text_stop"]
        row["stream_ok"] += report["ok"]
        for k, ok in checks.items():
            if not ok:
                row["failed_"+k] += 1
    return dict(sha256=f.digest(raw), plan=meta["design_sha256"], requests=len(records),
                transport=counts, valid=analysis["valid"], summary=analysis["summary"])


if __name__ == "__main__":
    print(json.dumps({Path(p).name: audit(Path(p)) for p in sys.argv[1:]}, indent=2))
