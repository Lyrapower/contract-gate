#!/usr/bin/env python3
"""python3 -B test_mesh_gate.py —— 期望值都由公式/体素计数独立算出,不读被测程序的输出来定期望。"""
import json, os, struct, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.path.join(HERE, "mesh_gate.py")

def voxel_mesh(cells, s=1.0):
    """体素集合的外表面,每个暴露面两三角形,法向朝外(右手)。"""
    cells = set(cells); tris = []
    dirs = [((1,0,0),[(1,0,0),(1,1,0),(1,1,1),(1,0,1)]), ((-1,0,0),[(0,0,0),(0,0,1),(0,1,1),(0,1,0)]),
            ((0,1,0),[(0,1,0),(0,1,1),(1,1,1),(1,1,0)]), ((0,-1,0),[(0,0,0),(1,0,0),(1,0,1),(0,0,1)]),
            ((0,0,1),[(0,0,1),(1,0,1),(1,1,1),(0,1,1)]), ((0,0,-1),[(0,0,0),(0,1,0),(1,1,0),(1,0,0)])]
    for (x,y,z) in cells:
        for d, q in dirs:
            if (x+d[0], y+d[1], z+d[2]) in cells: continue
            p = [((x+a)*s, (y+b)*s, (z+c)*s) for a,b,c in q]
            tris += [(p[0],p[1],p[2]), (p[0],p[2],p[3])]
    return tris

def tetra():
    o,a,b,c = (0,0,0),(1,0,0),(0,1,0),(0,0,1)
    return [(o,b,a),(o,a,c),(o,c,b),(a,b,c)]

def ascii_stl(tris):
    out = ["solid t"]
    for t in tris:
        out += ["facet normal 0 0 0"," outer loop"] + [f"  vertex {v[0]!r} {v[1]!r} {v[2]!r}" for v in t] + [" endloop","endfacet"]
    return ("\n".join(out + ["endsolid t"]) + "\n").encode()

def binary_stl(tris):
    b = bytearray(b"\0"*80) + struct.pack("<I", len(tris))
    for t in tris:
        b += struct.pack("<3f", 0,0,0) + struct.pack("<9f", *[c for v in t for c in v]) + b"\0\0"
    return bytes(b)

class T(unittest.TestCase):
    def gate(self, data, spec=None):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "m.stl")
        with open(p, "wb") as fh: fh.write(data)
        args = [sys.executable, "-B", GATE, p]
        if spec is not None:
            sp = os.path.join(d, "s.json")
            with open(sp, "w") as fh: fh.write(json.dumps(spec))
            args.append(sp)
        r = subprocess.run(args, capture_output=True, text=True)
        return r.returncode, json.loads(r.stdout) if r.stdout.strip() else {}

    # ---- 正面 ----
    def test_cube_ascii_and_spec(self):
        s = 2.5  # 体积 s^3,包围盒 [0,s]^3
        code, r = self.gate(ascii_stl(voxel_mesh([(0,0,0)], s)),
                            {"volume": s**3, "bbox": [[0,0,0],[s,s,s]], "shells": 1, "genus": 0})
        self.assertEqual(code, 0, r); self.assertEqual(r["stats"]["euler"], 2)
    def test_tetra_binary(self):
        code, r = self.gate(binary_stl(tetra()), {"volume": 1/6, "volume_rel_tol": 1e-6})
        self.assertEqual(code, 0, r)
    def test_ascii_binary_same(self):
        m = voxel_mesh([(0,0,0),(1,0,0),(1,1,0)])
        a = self.gate(ascii_stl(m)); b = self.gate(binary_stl(m))
        self.assertEqual(a[0], 0); self.assertEqual(a[1]["stats"], b[1]["stats"])
    def test_ring_genus1(self):
        ring = [(x,y,0) for x in range(3) for y in range(3) if (x,y) != (1,1)]
        code, r = self.gate(ascii_stl(voxel_mesh(ring)), {"volume": 8, "genus": 1, "shells": 1})
        self.assertEqual(code, 0, r); self.assertEqual(r["stats"]["euler"], 0)
    def test_two_shells(self):
        code, r = self.gate(ascii_stl(voxel_mesh([(0,0,0),(3,0,0)])), {"volume": 2, "shells": 2})
        self.assertEqual(code, 0, r)

    def test_weld_jitter(self):  # 一个三角形里的顶点挪 1e-7:不焊接是破洞,weld=1e-5 后通过
        m = voxel_mesh([(0,0,0)]); a,b,c = m[0]; m[0] = ((a[0]+1e-7, a[1], a[2]), b, c)
        self.assertEqual(self.gate(ascii_stl(m))[0], 1)
        code, r = self.gate(ascii_stl(m), {"weld": 1e-5, "volume": 1, "volume_rel_tol": 1e-5})
        self.assertEqual(code, 0, r)

    # ---- 反面:几何违规 exit 1 ----
    def bad(self, data, key, spec=None):
        code, r = self.gate(data, spec)
        self.assertEqual(code, 1, r); self.assertIn(key, r["findings"], r); return r
    def test_hole(self):
        self.bad(ascii_stl(voxel_mesh([(0,0,0)])[:-1]), "boundary")
    def test_one_flipped(self):
        m = voxel_mesh([(0,0,0)]); a,b,c = m[3]; m[3] = (a,c,b)
        self.bad(ascii_stl(m), "orientation")
    def test_all_flipped(self):
        m = [(a,c,b) for a,b,c in voxel_mesh([(0,0,0)])]
        self.bad(ascii_stl(m), "volume_sign")
    def test_flipped_separate_shell(self):  # v1.1:旁边翻反的小零件,总体积仍为正
        big = voxel_mesh([(x,y,z) for x in range(3) for y in range(3) for z in range(3)])
        flip = [(a, c, b) for a, b, c in voxel_mesh([(9,0,0)])]
        code, r = self.gate(ascii_stl(big + flip))
        self.assertEqual(code, 1); self.assertEqual(r["findings"], {"volume_sign": [-1.0]})
    def test_cavity_is_not_a_flipped_shell(self):  # 空腔的内壳体积本来就是负的
        cells = [(x,y,z) for x in range(3) for y in range(3) for z in range(3) if (x,y,z) != (1,1,1)]
        code, r = self.gate(ascii_stl(voxel_mesh(cells)), {"volume": 26, "shells": 2})
        self.assertEqual(code, 0, r)
    def test_duplicate_face(self):
        m = voxel_mesh([(0,0,0)]); m.append(m[0])
        self.bad(ascii_stl(m), "nonmanifold_edge")
    def test_edge_touching_cubes(self):  # 两个体素只共享一条棱
        self.bad(ascii_stl(voxel_mesh([(0,0,0),(1,1,0)])), "nonmanifold_edge")
    def test_bowtie_vertex(self):  # 两个四面体只共享一个顶点
        t2 = [tuple(tuple(-c for c in v) for v in (a,c,b)) for a,b,c in tetra()]  # 中心反演+换序保持朝外
        self.bad(ascii_stl(tetra() + t2), "nonmanifold_vertex")
    def test_degenerate(self):
        m = voxel_mesh([(0,0,0)]); m.append(((0,0,0),(0.5,0,0),(1,0,0)))
        self.bad(ascii_stl(m), "degenerate")
    def test_spec_scaled(self):  # 放大 1.1 倍,体积变 1.331
        self.bad(ascii_stl(voxel_mesh([(0,0,0)], 1.1)), "spec", {"volume": 1.0, "volume_rel_tol": 0.01})
    def test_spec_bbox(self):
        self.bad(ascii_stl(voxel_mesh([(0,0,0)])), "spec", {"bbox": [[0,0,0],[1,1,2]]})

    # ---- 反面:输入坏 exit 2 ----
    def test_nan(self):
        m = voxel_mesh([(0,0,0)]); m[0] = ((float("nan"),0,0),) + m[0][1:]
        self.assertEqual(self.gate(binary_stl(m))[0], 2)
    def test_truncated_binary(self):
        self.assertEqual(self.gate(binary_stl(voxel_mesh([(0,0,0)]))[:-7])[0], 2)
    def test_binary_extra_record(self):  # 头里说 12 个三角形,实际多藏一条:长度不符一律拒
        self.assertEqual(self.gate(binary_stl(voxel_mesh([(0,0,0)])) + b"\0" * 50)[0], 2)
    def test_bad_vertex_count(self):
        self.assertEqual(self.gate(b"solid x\nfacet\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nendloop\nendfacet\nendsolid\n")[0], 2)
    def test_unknown_spec_key(self):
        self.assertEqual(self.gate(ascii_stl(tetra()), {"volum": 1})[0], 2)
    def test_spec_not_object(self):
        self.assertEqual(self.gate(ascii_stl(tetra()), [1, 2])[0], 2)
    def test_spec_wrong_type(self):  # 每个字段类型各一条
        for bad in ({"volume": "abc"}, {"volume": True}, {"volume": 0}, {"volume_rel_tol": -1},
                    {"bbox": [[0,0,0]]}, {"bbox": [[0,0,"x"],[1,1,1]]}, {"bbox_tol": None},
                    {"shells": 1.5}, {"genus": -1}, {"genus": True}, {"weld": "0.1"}):
            with self.subTest(bad=bad):
                code, r = self.gate(ascii_stl(tetra()), bad)
                self.assertEqual(code, 2, (bad, r))

if __name__ == "__main__":
    unittest.main(verbosity=2)
