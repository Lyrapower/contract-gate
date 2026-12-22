# mesh-gate v1.1

A zero-dependency gate (Python 3 standard library) that checks an STL before you accept it from an agent or a CAD kernel.

```
python3 -B mesh_gate.py MESH.stl [SPEC.json]
python3 -B test_mesh_gate.py
python3 -B mutate.py
```

Exit codes: `0` pass, `1` geometry violation, `2` bad input (unreadable, truncated, NaN, invalid spec).

It checks degenerate triangles, open boundaries, non-manifold edges and vertices, winding, and signed volume. An optional spec fixes the expected volume, bounding box, shell count and genus: `{"volume": 8, "genus": 1, "shells": 1}`. `weld` merges vertices on a grid.

v1.1: a separate part that is inside out now fails (`volume_sign`). In v1.0 a larger correct part next to it kept the total volume positive, so it passed. Internal cavities still pass.

Tests: 24, with expected values from formulas and voxel counts. Mutants: 14.

NOT RUN: self-intersection is not checked; no real CAD exports tested. A flipped shell that lies inside another shell's bounding box is treated as a cavity.

MIT licence.
