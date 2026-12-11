# Fails on every 2nd run (counter file), so "3 runs all exit 0" is false.
import os, sys
p = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".flaky_count")
n = int(open(p).read()) if os.path.exists(p) else 0
open(p, "w").write(str(n + 1))
sys.exit(1 if n % 2 == 1 else 0)
