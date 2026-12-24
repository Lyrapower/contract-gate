"""Re-run the broker and release controls. Destination must be new."""
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
CHECKS = {
    "demo.json": ["-I", "-B", "mcp-broker/demo.py"],
    "comparison.json": ["-I", "-B", "mcp-broker/evaluate.py"],
    "broker.log": ["-I", "-B", "mcp-broker/test_broker.py"],
    "regression.log": ["-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
    "trusted.log": ["-B", "-m", "unittest", "discover", "-s", "trusted-evidence/tests", "-v"],
    "v1-demo.json": ["-I", "-B", "trusted-evidence/demo.py"],
    "quickstart.log": ["-I", "-B", "quickstart.py"],
}


def run(out):
    out.mkdir(mode=0o700)
    files = [*sorted((ROOT / "mcp-broker").glob("*.py")), ROOT / ".github/workflows/replay.yml"]
    files.extend(ROOT / n for n in ("evidence_collector.py", "evidence_gate.py", "evidence_fs.py",
                                    "contract_gate.py", "contract_gate_adapters.py"))
    record = dict(python=sys.version, platform=platform.platform(), commands=[],
                  inputs={str(f.relative_to(ROOT)): hashlib.sha256(f.read_bytes()).hexdigest() for f in files})
    for name, args in CHECKS.items():
        start = time.monotonic_ns()
        r = subprocess.run([sys.executable, *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=120)
        (out / name).write_bytes(r.stdout if name.endswith(".json") else r.stdout + r.stderr)
        if r.stderr and name.endswith(".json"):
            (out / (name + ".stderr")).write_bytes(r.stderr)
        record["commands"].append(dict(output=name, argv=["python3", *args], returncode=r.returncode,
                                       elapsed_ns=time.monotonic_ns()-start))
        (out / "runtime.json").write_text(json.dumps(record, indent=2)+"\n")
        r.check_returncode()
        if name.endswith(".json"):
            json.loads(r.stdout)
        print(name, r.returncode, flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]).absolute())
