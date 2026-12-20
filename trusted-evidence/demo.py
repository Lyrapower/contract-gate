#!/usr/bin/env python3
"""Run real subprocess, verifier CLI, single-use consumption, and tamper smoke tests.

Run: python3 -I -B trusted-evidence/demo.py --evidence smoke.json
Only key-free evidence is exported. Temporary role keys are destroyed on exit.
"""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import types


def load_reference():
    path = Path(__file__).absolute().parents[1] / "evidence_collector.py"
    module = types.ModuleType("_demo_collector")
    module.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    return module


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args(argv)
    collector = load_reference()
    with tempfile.TemporaryDirectory(prefix="contract-gate-real-smoke-") as directory:
        base = Path(directory)
        demo = collector.run_demo(base / "valid")
        result = {"valid_run": collector.public_evidence(demo), "scenarios": {}}
        consumed = collector.run_gate_cli(demo, "consume")
        consumed_report = collector.gate.loads(consumed["stdout"])
        replayed = collector.run_gate_cli(demo, "consume")
        replay_report = collector.gate.loads(replayed["stdout"])
        result["scenarios"]["single_use_handoff"] = {"runtime": consumed, "report": consumed_report,
            "expected": "VERIFIED_SCOPED with consumed=true"}
        result["scenarios"]["replay_rejected"] = {"runtime": replayed, "report": replay_report, "expected_issue": "REPLAY"}
        tamper_demo = collector.run_demo(base / "tamper")
        before = tamper_demo["report"]
        (tamper_demo["root"] / collector.SAMPLE_PATH).write_bytes(b"tampered after verification\n")
        tampered = collector.run_gate_cli(tamper_demo, "consume")
        tamper_report = collector.gate.loads(tampered["stdout"])
        result["scenarios"]["post_verify_tamper_rejected"] = {"before": before, "runtime": tampered, "report": tamper_report,
            "expected": "consume rejects changed bytes/identity after an earlier successful verification"}
        result["checks"] = {
            "real_writer_and_independent_verifier": demo["runtime"]["writer"]["returncode"] == 0 and demo["runtime"]["independent_verifier"]["returncode"] == 0,
            "cli_verified": demo["runtime"]["gate_cli_verify"]["returncode"] == 0,
            "cli_consumed_once": consumed["returncode"] == 0 and consumed_report.get("consumed") is True,
            "cli_replay_rejected": replayed["returncode"] == 1 and any(x["code"] == "REPLAY" for x in replay_report["issues"]),
            "cli_post_verify_tamper_rejected": tampered["returncode"] == 1 and not tamper_report["accepted"],
        }
        result["smoke_assertions_met"] = all(result["checks"].values())
        encoded = json.dumps(result, indent=2, sort_keys=True)
        # An export must not accidentally include a live secret under another key.
        for key in list(demo["keys"].values()) + list(tamper_demo["keys"].values()):
            if key.hex() in encoded:
                raise RuntimeError("secret key detected in public export")
        if args.evidence:
            args.evidence.parent.mkdir(parents=True, exist_ok=True)
            args.evidence.write_text(encoded + "\n", encoding="utf-8")
        print(json.dumps({"smoke_assertions_met": result["smoke_assertions_met"], "checks": result["checks"],
                          "scope": "declared-artifacts", "global_execution_complete": False,
                          "key_material_included": False}, indent=2, sort_keys=True))
        return 0 if result["smoke_assertions_met"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
