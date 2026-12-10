#!/usr/bin/env python3
"""Mostra tamanho (bounding box) de STLs binarios ou ASCII: stl_info.py arq1.stl [arq2.stl ...]"""
import struct, sys

def verts(path):
    data = open(path, "rb").read()
    if data[:5] == b"solid" and b"facet" in data[:400]:
        for line in data.decode(errors="ignore").splitlines():
            p = line.split()
            if p and p[0] == "vertex":
                yield tuple(map(float, p[1:4]))
        return
    n = struct.unpack("<I", data[80:84])[0]
    for i in range(n):
        o = 84 + i * 50 + 12
        for k in range(3):
            yield struct.unpack("<3f", data[o + 12 * k:o + 12 * k + 12])

for path in sys.argv[1:]:
    vs = list(verts(path))
    mn = [min(v[i] for v in vs) for i in range(3)]; mx = [max(v[i] for v in vs) for i in range(3)]
    size = [round(mx[i] - mn[i], 2) for i in range(3)]
    print(f"{path}: tris={len(vs)//3} tamanho XYZ={size} min={[round(x,2) for x in mn]} max={[round(x,2) for x in mx]}")
