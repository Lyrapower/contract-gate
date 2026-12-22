import os, re, shutil, subprocess, sys, tempfile
H = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(H, "mesh_gate.py"), encoding="utf-8").read(); test = os.path.join(H, "test_mesh_gate.py")
muts = {
 "no_degenerate": ('findings["degenerate"].append(fi); continue\n        good', 'pass\n        good'),
 "no_boundary": ('if len(fs) == 1: findings["boundary"]', 'if False: findings["boundary"]'),
 "no_nm_edge": ('elif len(fs) >= 3:', 'elif False:'),
 "no_orientation": ('if k > 1 and len(und', 'if False and len(und'),
 "no_nm_vertex": ('if len({find(f) for f in fs}) > 1:', 'if False:'),
 "no_volume_sign": ('if closed and vol <= 0:', 'if False:'),
 "no_shell_sign": ('elif closed and shells > 1:', 'elif False:'),
 "cavity_flagged": ('if x <= 0 and not any(', 'if x <= 0 or any('),
 "no_spec": ('if spec_fail: findings["spec"] = spec_fail', 'pass'),
 "no_finite": ('if not math.isfinite(x):', 'if False:'),
 "no_binary_len": ('if 84 + 50 * n == len(data):', 'if 84 + 50 * n <= len(data):'),
 "no_spec_validate": ('            validate_spec(spec)\n', ''),
 "no_weld": ('if weld > 0 else', 'if False else'),
 "genus_off": ('genus = (2 * shells - chi) / 2', 'genus = (2 * shells - chi) // 3'),
}
survived = 0
for name, (a, b) in muts.items():
    assert src.count(a) == 1, name
    d = tempfile.mkdtemp()
    open(os.path.join(d, "mesh_gate.py"), "w").write(src.replace(a, b))
    shutil.copy(test, d)
    r = subprocess.run([sys.executable, "-B", os.path.join(d, os.path.basename(test))], capture_output=True, text=True)
    killed = r.returncode != 0
    survived += not killed
    print(f"{name:18s} {'killed' if killed else 'SURVIVED'}")
print("survived", survived, "/", len(muts))
sys.exit(1 if survived else 0)
