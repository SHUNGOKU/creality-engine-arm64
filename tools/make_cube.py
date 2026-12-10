#!/usr/bin/env python3
"""Write a 20 mm calibration cube as ASCII STL: make_cube.py out.stl [size_mm]"""
import sys
out = sys.argv[1]; s = float(sys.argv[2]) if len(sys.argv) > 2 else 20.0
v = [(x, y, z) for z in (0, s) for y in (0, s) for x in (0, s)]
faces = [(0,2,1),(1,2,3),(4,5,6),(5,7,6),(0,1,4),(1,5,4),(2,6,3),(3,6,7),(0,4,2),(2,4,6),(1,3,5),(3,7,5)]
with open(out, "w") as f:
    f.write("solid cube\n")
    for a, b, c in faces:
        f.write("facet normal 0 0 0\n outer loop\n")
        for i in (a, b, c):
            f.write("  vertex %g %g %g\n" % v[i])
        f.write(" endloop\nendfacet\n")
    f.write("endsolid cube\n")
