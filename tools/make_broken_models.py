#!/usr/bin/env python3
"""Malhas com defeito para testar o aviso e o reparo (geometria original, CC0).
Uso: make_broken_models.py <pasta>"""
import struct, sys

def cube(x0, y0, z0, s):
    v = [(x0 + x * s, y0 + y * s, z0 + z * s) for z in (0, 1) for y in (0, 1) for x in (0, 1)]
    f = [(0,2,1),(1,2,3),(4,5,6),(5,7,6),(0,1,4),(1,5,4),(2,6,3),(3,6,7),(0,4,2),(2,4,6),(1,3,5),(3,7,5)]
    return [tuple(v[i] for i in t) for t in f]

def write(path, tris):
    with open(path, "wb") as fh:
        fh.write(b"teste de malha".ljust(80, b"\0")); fh.write(struct.pack("<I", len(tris)))
        for t in tris:
            fh.write(struct.pack("<3f", 0, 0, 0))
            for p in t: fh.write(struct.pack("<3f", *p))
            fh.write(b"\0\0")

out = sys.argv[1]
c = cube(0, 0, 0, 20)
write(f"{out}/cubo_ok.stl", c)
write(f"{out}/cubo_furado.stl", c[:-1])                                   # falta 1 triangulo: furo
inv = list(c); a, b, d = inv[4]; inv[4] = (a, d, b)
write(f"{out}/cubo_invertido.stl", inv)                                   # 1 triangulo virado ao contrario
write(f"{out}/cubos_aresta.stl", cube(0, 0, 0, 20) + cube(20, 20, 0, 20))  # dois cubos encostados so por uma aresta
write(f"{out}/placa_aberta.stl", [((0,0,0),(20,0,0),(20,20,0)), ((0,0,0),(20,20,0),(0,20,0))])  # so uma superficie
big = cube(0, 0, 0, 20); big = big[:5] + big[7:]                          # dois triangulos faltando
write(f"{out}/cubo_dois_furos.stl", big)
print("ok")
