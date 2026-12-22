"""Run the existing smoke in isolation and enforce its observable outcomes."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def require(condition, message):
    if not condition:
        raise SystemExit("Unexpected evidence: " + message)


def summarize(data):
    require(data["smoke_assertions_met"] is True, "smoke")
    scenarios = data["scenarios"]
    handoff = scenarios["single_use_handoff"]["report"]
    changed = scenarios["post_verify_tamper_rejected"]
    for report in (data["valid_run"]["report"], handoff, changed["before"]):
        require(report["accepted"] is True and report["status"] == "VERIFIED_SCOPED"
                and report["scope"] == "declared-artifacts"
                and report["global_execution_complete"] is False, "scope")
    require(handoff["consumed"] is True and handoff["consumed_bytes"] == {
        "result.txt": {"size": 77, "sha256":
                       "666583ee4fb8c72d47d0bdfbe1147e587c8587ba7cd04f65651b7ede0cef8f1f"}}, "bytes")
    for key, code in (("replay_rejected", "REPLAY"),
                      ("post_verify_tamper_rejected", "CURRENT_TREE_CHANGED")):
        report = scenarios[key]["report"]
        require(report["accepted"] is False and report["status"] == "REJECTED"
                and report["global_execution_complete"] is False
                and code in [i["code"] for i in report["issues"]], code)
    print("First handoff    VERIFIED_SCOPED   result.txt (77 bytes)")
    print("Second handoff   REJECTED          REPLAY")
    print("Changed file     REJECTED          CURRENT_TREE_CHANGED")
    print("global_execution_complete: false")


if __name__ == "__main__":
    demo = Path(__file__).resolve().parent / "trusted-evidence/demo.py"
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "run.json"
        subprocess.run([sys.executable, "-I", "-B", str(demo), "--evidence", str(output)],
                       stdout=subprocess.DEVNULL, check=True, timeout=60)
        summarize(json.loads(output.read_text(encoding="utf-8")))
