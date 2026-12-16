#!/usr/bin/env python3
"""T em pe 22 x 10 x 20 mm (barra ao longo de X), igual ao Support_test do usuario. Uso: make_t_model.py <saida.stl>"""
import struct, sys
def box(x0, y0, z0, x1, y1, z1):
    v = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    f = [(0,2,1),(1,2,3),(4,5,6),(5,7,6),(0,1,4),(1,5,4),(2,6,3),(3,6,7),(0,4,2),(2,4,6),(1,3,5),(3,7,5)]
    return [tuple(v[i] for i in t) for t in f]
tris = box(8, 0, 0, 14, 10, 16) + box(0, 0, 16, 22, 10, 20)
with open(sys.argv[1], "wb") as fh:
    fh.write(b"T".ljust(80, b"\0")); fh.write(struct.pack("<I", len(tris)))
    for t in tris:
        fh.write(struct.pack("<3f", 0, 0, 0))
        for p in t: fh.write(struct.pack("<3f", *p))
        fh.write(b"\0\0")
