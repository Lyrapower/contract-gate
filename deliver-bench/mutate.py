#!/usr/bin/env python3
"""Each mutant changes one thing in deliver_bench.py; the tests must fail on every one."""
import os, shutil, subprocess, sys, tempfile
H = os.path.dirname(os.path.abspath(__file__))
S = open(os.path.join(H, "deliver_bench.py"), encoding="utf-8").read()
M = [
    ("done ignored", '"stream_done": done', '"stream_done": True'),
    ("finish ignored", '"finish_reason_present": finish is not None', '"finish_reason_present": True'),
    ("cut ignored", 'finish != "length"', 'True'),
    ("non-stop ignored", '"natural_text_stop": finish == "stop"', '"natural_text_stop": True'),
    ("error ignored", '"no_stream_error": not stream_error', '"no_stream_error": True'),
    ("nontext ignored", '"no_nontext_delta": not nontext_delta', '"no_nontext_delta": True'),
    ("terminal sequence ignored", '"terminal_sequence_valid": not sequence_error', '"terminal_sequence_valid": True'),
    ("empty ignored", '"content_nonempty": len(out.strip()) > 0', '"content_nonempty": True'),
    ("bad lines ignored", '"no_bad_lines": bad_lines == 0', '"no_bad_lines": True'),
    ("usage ignored", 'checks["usage_plausible"] = ct > 0 and 0.2 <= len(out) / ct <= 12', 'pass'),
    ("needle ignored", 'checks["needle_found"] = must_contain in out', 'pass'),
    ("non-object crashes", 'if not isinstance(obj, dict):', 'if False:'),
    ("ok uses any", 'all(checks.values())', 'any(checks.values())'),
    ("exit 0 always", 'return 0 if r["ok"] else 1', 'return 0'),
    ("net error exit 1", 'file=sys.stderr); return 2', 'file=sys.stderr); return 1'),
    ("ttft from last chunk", 'content_times[0] - t0', 'content_times[-1] - t0'),
    ("itl off", '/ (n - 1)\n', '/ (10 * n)\n'),
]
alive = 0
for name, a, b in M:
    if S.count(a) != 1:
        print("SETUP ERROR", name, S.count(a)); sys.exit(2)
    d = tempfile.mkdtemp()
    open(os.path.join(d, "deliver_bench.py"), "w", encoding="utf-8").write(S.replace(a, b))
    shutil.copy(os.path.join(H, "test_deliver_bench.py"), d)
    try:
        k = subprocess.run([sys.executable, "-B", "test_deliver_bench.py"], cwd=d, capture_output=True, timeout=30).returncode != 0
        how = "killed  " if k else "SURVIVED"
    except subprocess.TimeoutExpired:
        k, how = True, "timeout "
    shutil.rmtree(d); alive += not k
    print(how, name, flush=True)
print("%d/%d killed" % (len(M) - alive, len(M)))
sys.exit(1 if alive else 0)
