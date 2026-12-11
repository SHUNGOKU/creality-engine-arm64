#!/usr/bin/env python3
"""Peca de teste da previa (geometria original, CC0): base, dois pilares com ponte por cima,
um balanco que pede suporte e uma torre de 24 lados (paredes curvas). Cada parte e uma malha
fechada; o fatiador une as partes que se tocam.
Uso: make_preview_model.py saida.stl"""
import math, struct, sys

tris = []

def box(x0, y0, z0, x1, y1, z1):
    v = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    for a, b, c in [(0,2,1),(1,2,3),(4,5,6),(5,7,6),(0,1,4),(1,5,4),(2,6,3),(3,6,7),(0,4,2),(2,4,6),(1,3,5),(3,7,5)]:
        tris.append((v[a], v[b], v[c]))

def prism(cx, cy, r, z0, z1, n=24):
    pts = [(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
    for k in range(n):
        (x0, y0), (x1, y1) = pts[k], pts[(k + 1) % n]
        tris.append(((x0, y0, z0), (x1, y1, z0), (x1, y1, z1)))
        tris.append(((x0, y0, z0), (x1, y1, z1), (x0, y0, z1)))
        tris.append(((cx, cy, z0), (x1, y1, z0), (x0, y0, z0)))
        tris.append(((cx, cy, z1), (x0, y0, z1), (x1, y1, z1)))

box(0, 0, 0, 50, 30, 3)          # base
box(2, 11, 3, 10, 19, 16)        # pilar esquerdo
box(30, 11, 3, 38, 19, 16)       # pilar direito
box(2, 11, 16, 38, 19, 19)       # ponte sobre o vao de 20 mm
box(38, 2, 10, 58, 9, 13)        # balanco para fora da base (pede suporte)
prism(44, 22, 5, 3, 24)          # torre redonda

with open(sys.argv[1], "wb") as fh:
    fh.write(b"peca de teste da previa".ljust(80, b"\0")); fh.write(struct.pack("<I", len(tris)))
    for t in tris:
        fh.write(struct.pack("<3f", 0, 0, 0))
        for p in t: fh.write(struct.pack("<3f", *p))
        fh.write(b"\0\0")
print(len(tris), "triangulos")
