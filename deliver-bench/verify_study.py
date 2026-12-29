"""Check the pinned historical record, schedules, controls and all five captures."""
import json
from pathlib import Path

import audit_runs
import fence_study as f


def check(ok, what):
    if not ok:
        raise ValueError(what)


def main():
    root = Path(__file__).resolve().parent / "evidence"
    check(json.loads((root/"history.json").read_bytes()) == f.historical(), "history")
    audit = json.loads((root/"audit.json").read_bytes())
    cases = {"linux.json": (0,6), "linux-1228.json": (1,7),
             "lmstudio.json": (16,19), "chatml.json": (1,5), "ollama.json": None}
    check(set(audit) == set(cases), "missing run")
    for name, expected in cases.items():
        result = audit_runs.audit(root/name)
        check(result == audit[name] and result["requests"] == 43, name)
        check((result["plan"] == audit["linux.json"]["plan"]) == (name != "linux-1228.json"),
              "design alignment")
        if expected is None:
            check(not result["valid"] and result["summary"] is None, "invalid run promoted")
            check(sum(a["failed_not_cut_by_max_tokens"] for a in result["transport"].values()) == 26,
                  "wrong cutoff count")
        else:
            check(result["valid"] and tuple(result["summary"][a]["accepted"]
                  for a in f.PROMPTS) == expected, "strict count")
        print(name, "replayed", result["requests"], "requests, valid =", result["valid"])
    print("Historical sample and 215 requests audited. One expected invalid experiment.")


if __name__ == "__main__":
    main()
