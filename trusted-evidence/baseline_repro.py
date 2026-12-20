#!/usr/bin/env python3
"""Run legacy evidence-gap probes against a supplied, unmodified source file.

This is defensive validation of application-level provenance. No cryptographic
primitive is attacked. All actions use disposable local files only.
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


def main():
    source = Path(sys.argv[1]).resolve()
    output = Path(sys.argv[2]).resolve()
    contracts = {"tools": {
        "write": {"side_effect": "local_write", "idempotent": True,
                  "input_schema": {"type": "object"}, "verify_with": ["verify"]},
        "verify": {"side_effect": "none", "idempotent": True,
                   "input_schema": {"type": "object"}, "verify_target_field": "path"},
        "external": {"side_effect": "external_write", "idempotent": True,
                     "requires_confirmation": True, "input_schema": {"type": "object"}},
    }}
    results = []
    with tempfile.TemporaryDirectory(prefix="contract-gate-baseline-") as temp:
        root = Path(temp)
        cp, tp = root / "contracts.json", root / "trace.jsonl"
        cp.write_text(json.dumps(contracts), encoding="utf-8")
        artifact = root / "artifact.txt"
        def run(name, records, observation):
            tp.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
            proc = subprocess.run([sys.executable, "-B", str(source), str(cp), str(tp), "--json"],
                                  capture_output=True, text=True, timeout=10)
            results.append({"case": name, "returncode": proc.returncode,
                            "stdout": proc.stdout, "stderr": proc.stderr,
                            "observation": observation,
                            "expected_legacy_acceptance": proc.returncode == 0})
            if proc.returncode != 0:
                raise RuntimeError((name, proc.stdout, proc.stderr))
        def fake_pair():
            return [{"call_id": "w1", "tool": "write", "args": {"path": str(artifact)},
                     "result": {"status": "ok", "output": {"path": str(artifact)}}},
                    {"call_id": "v1", "tool": "verify", "args": {"path": str(artifact)},
                     "result": {"status": "ok"}}]
        run("empty_trace", [], "No actions or checks exist, but legacy CLI reports no violations.")
        shadow = root / "shadow-effect.txt"
        shadow.write_text("unrecorded write", encoding="utf-8")
        run("omitted_shadow_effect", [], "Actual local write happened outside the supplied trace; checker cannot observe it.")
        run("forged_authority_label", [{"call_id": "e1", "tool": "external", "args": {},
                                        "confirmed_by": "invented-admin", "result": {"status": "ok"}}],
            "Nonblank actor label accepted; no external effect executed in this test.")
        if artifact.exists():
            raise RuntimeError("baseline missing-artifact setup was not empty")
        run("false_completion_missing_artifact", fake_pair(),
            "Recorded write and check both say ok although artifact has never existed.")
        artifact.write_text("verified content", encoding="utf-8")
        identity_before = {"dev": artifact.stat().st_dev, "ino": artifact.stat().st_ino}
        replacement = root / "replacement.txt"
        replacement.write_text("different file", encoding="utf-8")
        os.replace(replacement, artifact)
        identity_after = {"dev": artifact.stat().st_dev, "ino": artifact.stat().st_ino}
        if identity_before == identity_after:
            raise RuntimeError("replacement did not change the actual file identity")
        run("file_identity_replacement", fake_pair(),
            {"before": identity_before, "after": identity_after,
             "detail": "Same path now names a different real file; trace validator does not read it."})
        artifact.write_text("verified content", encoding="utf-8")
        run("pre_tamper_validation", fake_pair(), "Baseline check before the content change.")
        artifact.write_text("changed after verification", encoding="utf-8")
        run("post_verification_tamper", fake_pair(), "Baseline check after same file bytes changed.")
    report = {"baseline": str(source), "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "python": sys.version, "platform": platform.platform(),
              "purpose": "Known limitations of legacy trace-only validation, not an authenticated evidence test",
              "cases": results, "total": len(results)}
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), "cases": len(results), "all_observed": True}))


if __name__ == "__main__":
    main()
