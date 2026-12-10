#!/usr/bin/env python3
"""Gera modelos de teste: placa 40x20x5 inclinada 35 graus (para 'deitar na maior face')."""
import math, sys, struct

def box(sx, sy, sz):
    v = [(x, y, z) for z in (0, sz) for y in (0, sy) for x in (0, sx)]
    f = [(0,2,1),(1,2,3),(4,5,6),(5,7,6),(0,1,4),(1,5,4),(2,6,3),(3,6,7),(0,4,2),(2,4,6),(1,3,5),(3,7,5)]
    return v, f

def rot_x(v, deg):
    a = math.radians(deg); c, s = math.cos(a), math.sin(a)
    return [(x, y * c - z * s, y * s + z * c) for x, y, z in v]

def write(path, v, f):
    with open(path, "wb") as fh:
        fh.write(b"\0" * 80); fh.write(struct.pack("<I", len(f)))
        for a, b, c in f:
            fh.write(struct.pack("<3f", 0, 0, 0))
            for i in (a, b, c):
                fh.write(struct.pack("<3f", *v[i]))
            fh.write(b"\0\0")

out = sys.argv[1] if len(sys.argv) > 1 else "."
v, f = box(40, 20, 5)
write(f"{out}/inclinada.stl", rot_x(v, 35), f)
write(f"{out}/placa.stl", v, f)
