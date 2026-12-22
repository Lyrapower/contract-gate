#!/usr/bin/env python3
"""mesh_gate v1.1 — 在接收 agent / CAD 内核导出的 STL 之前做确定性几何闸门。

只用标准库。退出码:0 通过,1 几何违规,2 输入坏(读不了、截断、NaN、spec 不合法)。

检查:
  parse        ASCII / binary STL,binary 按文件长度核三角形数,坐标必须有限
  degenerate   零面积三角形
  boundary     只被 1 个三角形用到的边(不水密)
  nonmanifold_edge  被 ≥3 个三角形用到的边
  orientation  同一有向边出现两次(相邻面绕向不一致)
  nonmanifold_vertex 顶点周围的面扇不是单一环(蝴蝶结顶点)
  volume_sign  有符号体积 ≤ 0(法向朝内或整体翻转);某个壳体积 ≤ 0,
               又不在任何正体积壳的包围盒里(不是空腔,是翻反的零件)
  spec         可选:期望体积(相对误差)、包围盒(绝对误差)、壳数、亏格
不检查:自相交(NOT RUN,见 README)。
"""
import json, math, struct, sys
from collections import defaultdict

VERSION = "1.1.0"

class BadInput(Exception):
    pass

def _finite(v):
    for x in v:
        if not math.isfinite(x):
            raise BadInput("non-finite coordinate")
    return v

def parse_stl(data: bytes):
    """返回三角形列表,每个是三个 (x,y,z)。"""
    if len(data) >= 84:
        n = struct.unpack_from("<I", data, 80)[0]
        if 84 + 50 * n == len(data):
            tris = []
            for i in range(n):
                off = 84 + 50 * i + 12  # 跳过法向
                vals = struct.unpack_from("<9f", data, off)
                _finite(vals)
                tris.append((vals[0:3], vals[3:6], vals[6:9]))
            return tris
    head = data[:5].lower()
    if head != b"solid":
        raise BadInput("not ASCII STL and binary length mismatch (truncated?)")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise BadInput("ASCII STL with non-ascii bytes / binary length mismatch")
    tris, cur = [], []
    for ln, line in enumerate(text.splitlines(), 1):
        p = line.split()
        if not p:
            continue
        if p[0] == "vertex":
            if len(p) != 4:
                raise BadInput(f"line {ln}: bad vertex")
            try:
                v = tuple(float(x) for x in p[1:])
            except ValueError:
                raise BadInput(f"line {ln}: bad number")
            cur.append(_finite(v))
        elif p[0] == "endloop":
            if len(cur) != 3:
                raise BadInput(f"line {ln}: facet has {len(cur)} vertices")
            tris.append(tuple(cur)); cur = []
    if cur:
        raise BadInput("dangling vertices at end of file")
    if not tris:
        raise BadInput("no facets")
    return tris

def _sub(a, b): return (a[0]-b[0], a[1]-b[1], a[2]-b[2])
def _cross(a, b): return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])
def _dot(a, b): return a[0]*b[0]+a[1]*b[1]+a[2]*b[2]

def analyze(tris, weld=0.0, area_eps=1e-12):
    # 焊接顶点:weld>0 时按网格量化,否则按精确坐标
    index, verts, faces = {}, [], []
    for t in tris:
        f = []
        for v in t:
            key = tuple(round(c / weld) for c in v) if weld > 0 else tuple(v)
            if key not in index:
                index[key] = len(verts); verts.append(tuple(v))
            f.append(index[key])
        faces.append(tuple(f))
    findings = defaultdict(list)
    lo = [min(v[i] for v in verts) for i in range(3)]
    hi = [max(v[i] for v in verts) for i in range(3)]
    diag2 = sum((hi[i]-lo[i])**2 for i in range(3)) or 1.0

    good = []
    for fi, (a, b, c) in enumerate(faces):
        if len({a, b, c}) < 3:
            findings["degenerate"].append(fi); continue
        n = _cross(_sub(verts[b], verts[a]), _sub(verts[c], verts[a]))
        if math.sqrt(_dot(n, n)) / 2 <= area_eps * diag2:
            findings["degenerate"].append(fi); continue
        good.append(fi)

    und = defaultdict(list)     # 无向边 -> 面
    dirc = defaultdict(int)     # 有向边计数
    for fi in good:
        a, b, c = faces[fi]
        for u, v in ((a, b), (b, c), (c, a)):
            und[(min(u, v), max(u, v))].append(fi)
            dirc[(u, v)] += 1
    for e, fs in und.items():
        if len(fs) == 1: findings["boundary"].append(list(e))
        elif len(fs) >= 3: findings["nonmanifold_edge"].append(list(e))
    for (u, v), k in dirc.items():
        # 只在恰好两面共享的边上判绕向;≥3 面的边已记为 nonmanifold_edge,不重复报
        if k > 1 and len(und[(min(u, v), max(u, v))]) == 2:
            findings["orientation"].append([u, v])

    # 蝴蝶结顶点:顶点周围的面通过共享边连成的连通块数 >1
    vf = defaultdict(list)
    for fi in good:
        for x in faces[fi]: vf[x].append(fi)
    for x, fs in vf.items():
        par = {f: f for f in fs}
        def find(f):
            while par[f] != f:
                par[f] = par[par[f]]; f = par[f]
            return f
        for f in fs:
            others = [y for y in faces[f] if y != x]
            for y in others:
                for g in und[(min(x, y), max(x, y))]:
                    if g in par: par[find(g)] = find(f)
        if len({find(f) for f in fs}) > 1:
            findings["nonmanifold_vertex"].append(x)

    # 壳(连通分量)与欧拉示性数
    par = list(range(len(verts)))
    def fv(i):
        while par[i] != i:
            par[i] = par[par[i]]; i = par[i]
        return i
    for fi in good:
        a, b, c = faces[fi]
        par[fv(b)] = fv(a); par[fv(c)] = fv(a)
    used = {x for fi in good for x in faces[fi]}
    shells = len({fv(x) for x in used})
    V, E, F = len(used), len(und), len(good)
    chi = V - E + F
    vol = 0.0
    for fi in good:
        a, b, c = (verts[i] for i in faces[fi])
        vol += _dot(a, _cross(b, c)) / 6.0
    closed = not findings["boundary"] and not findings["nonmanifold_edge"]
    if closed and vol <= 0:
        findings["volume_sign"].append(vol)
    elif closed and shells > 1:
        sv, sb = defaultdict(float), {}
        for fi in good:
            r = fv(faces[fi][0]); a, b, c = (verts[i] for i in faces[fi])
            sv[r] += _dot(a, _cross(b, c)) / 6.0
            for p in (a, b, c):
                l, h = sb.setdefault(r, (list(p), list(p)))
                for i in range(3):
                    l[i] = min(l[i], p[i]); h[i] = max(h[i], p[i])
        for r, x in sv.items():
            if x <= 0 and not any(sv[q] > 0 and all(sb[q][0][i] < sb[r][0][i] and sb[r][1][i] < sb[q][1][i]
                                                    for i in range(3)) for q in sv):
                findings["volume_sign"].append(x)
    genus = (2 * shells - chi) / 2 if closed else None
    if genus is not None and float(genus).is_integer(): genus = int(genus)
    stats = dict(triangles=len(tris), vertices=V, edges=E, faces=F, shells=shells,
                 euler=chi, genus=genus, volume=vol, bbox=[lo, hi])
    return stats, {k: v for k, v in findings.items() if v}

def check_spec(stats, spec):
    out = []
    if "volume" in spec:
        exp = float(spec["volume"]); tol = float(spec.get("volume_rel_tol", 1e-6))
        if abs(stats["volume"] - exp) > tol * abs(exp):
            out.append(f"volume {stats['volume']:.9g} != {exp:.9g} (rel tol {tol})")
    if "bbox" in spec:
        tol = float(spec.get("bbox_tol", 1e-6))
        for k in range(2):
            for i in range(3):
                if abs(stats["bbox"][k][i] - float(spec["bbox"][k][i])) > tol:
                    out.append(f"bbox[{k}][{i}] {stats['bbox'][k][i]:.9g} != {spec['bbox'][k][i]}")
    for key in ("shells", "genus"):
        if key in spec and stats[key] != spec[key]:
            out.append(f"{key} {stats[key]} != {spec[key]}")
    return out

KNOWN_SPEC = {"volume", "volume_rel_tol", "bbox", "bbox_tol", "shells", "genus", "weld"}

def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)

def validate_spec(spec):
    """spec 每个字段的类型都先核过,坏 spec 一律 exit 2,不能混进几何违规的 exit 1。"""
    if not isinstance(spec, dict) or set(spec) - KNOWN_SPEC:
        raise BadInput(f"spec must be object with keys in {sorted(KNOWN_SPEC)}")
    for k in ("volume", "volume_rel_tol", "bbox_tol", "weld"):
        if k in spec and not _num(spec[k]):
            raise BadInput(f"spec.{k} must be a finite number")
    for k in ("volume_rel_tol", "bbox_tol", "weld"):
        if k in spec and spec[k] < 0:
            raise BadInput(f"spec.{k} must be >= 0")
    if "volume" in spec and spec["volume"] <= 0:
        raise BadInput("spec.volume must be > 0")
    if "bbox" in spec:
        b = spec["bbox"]
        if not (isinstance(b, list) and len(b) == 2 and all(isinstance(r, list) and len(r) == 3 and all(_num(x) for x in r) for r in b)):
            raise BadInput("spec.bbox must be [[x,y,z],[x,y,z]]")
    for k in ("shells", "genus"):
        if k in spec and not (isinstance(spec[k], int) and not isinstance(spec[k], bool) and spec[k] >= 0):
            raise BadInput(f"spec.{k} must be a non-negative integer")

def run(path, spec_path=None):
    try:
        with open(path, "rb") as fh:
            data = fh.read()
        spec = {}
        if spec_path:
            with open(spec_path) as fh:
                spec = json.load(fh)
            validate_spec(spec)
        tris = parse_stl(data)
        stats, findings = analyze(tris, weld=float(spec.get("weld", 0.0)))
    except (BadInput, OSError, ValueError, TypeError) as e:
        return 2, {"ok": False, "error": str(e)}
    spec_fail = check_spec(stats, spec)
    if spec_fail: findings["spec"] = spec_fail
    ok = not findings
    rep = {"ok": ok, "version": VERSION, "stats": stats,
           "findings": {k: (v if len(v) <= 10 else v[:10] + [f"... {len(v)} total"]) for k, v in findings.items()}}
    return (0 if ok else 1), rep

def main(argv):
    if len(argv) not in (2, 3) or argv[1] in ("-h", "--help"):
        print("usage: python3 -B mesh_gate.py MESH.stl [SPEC.json]", file=sys.stderr)
        return 2
    code, rep = run(argv[1], argv[2] if len(argv) == 3 else None)
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return code

if __name__ == "__main__":
    sys.exit(main(sys.argv))
