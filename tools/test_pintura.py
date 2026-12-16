#!/usr/bin/env python3
"""Pintura de suporte e costura pelo 3MF (Fase: entrega 2). Fatia pela API, como o app.
Uso: test_pintura.py <token> <pasta de trabalho>"""
import json, pathlib, re, sys, urllib.parse, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import paint3mf

TOK, WORK = sys.argv[1], pathlib.Path(sys.argv[2]); WORK.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:8765"
falhas = 0
def check(name, ok, info=""):
    global falhas
    print(("OK    " if ok else "FALHA ") + name, info); falhas += 0 if ok else 1

def req(path, body=None, headers=None):
    r = urllib.request.Request(BASE + path, data=body, method="POST" if body is not None else "GET", headers={"X-Token": TOK, **(headers or {})})
    with urllib.request.urlopen(r, timeout=900) as h:
        return h.read()

def box(x0, y0, z0, x1, y1, z1, off):
    v = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    f = [(0,2,1),(1,2,3),(4,5,6),(5,7,6),(0,1,4),(1,5,4),(2,6,3),(3,6,7),(0,4,2),(2,4,6),(1,3,5),(3,7,5)]
    return v, [(a + off, b + off, c + off) for a, b, c in f]

def mesh(boxes):
    V, T = [], []
    for b in boxes:
        v, t = box(*b, len(V)); V += v; T += t
    return V, T

def normal(V, t):
    a, b, c = (V[i] for i in t)
    u = [b[k] - a[k] for k in range(3)]; w = [c[k] - a[k] for k in range(3)]
    n = (u[1]*w[2]-u[2]*w[1], u[2]*w[0]-u[0]*w[2], u[0]*w[1]-u[1]*w[0])
    l = sum(x*x for x in n) ** 0.5
    return tuple(x / l for x in n)

def slice3mf(name, ov):
    data = (WORK / name).read_bytes(); ovb = json.dumps(ov).encode()
    q = urllib.parse.urlencode({"filename": name, "arrange": 0})
    r = json.loads(req(f"/slice?{q}", ovb + data, {"X-Overrides-Length": str(len(ovb))}))
    if not r.get("ok"):
        raise RuntimeError(r.get("erro"))
    return req(f"/gcode/{r['job']}").decode("utf-8", "replace")

def support_len(g):
    typ, x, y, tot = None, 0.0, 0.0, 0.0
    for l in g.splitlines():
        if l.startswith(";TYPE:"): typ = l[6:].strip(); continue
        c = l.split(";")[0]
        if not c.startswith(("G1", "G0")): continue
        nx, ny = x, y
        for k, v in re.findall(r"([XY])(-?[\d.]+)", c):
            if k == "X": nx = float(v)
            else: ny = float(v)
        if typ and typ.startswith("Support") and re.search(r"\bE[\d.]", c):
            tot += ((nx - x) ** 2 + (ny - y) ** 2) ** 0.5
        x, y = nx, ny
    return tot

# T em pe (barra 22 x 10 no topo), no centro da mesa
OX, OY = 99, 105
V, T = mesh([(8 + OX, OY, 0, 14 + OX, 10 + OY, 16), (OX, OY, 16, 22 + OX, 10 + OY, 20)])
down_bar = {i for i, t in enumerate(T) if normal(V, t)[2] < -0.99 and min(V[j][2] for j in t) > 15}
paint3mf.write(WORK / "T.3mf", V, T)
paint3mf.write(WORK / "T_bloq.3mf", V, T, supports={i: paint3mf.leaf(2) for i in range(len(T))})
paint3mf.write(WORK / "T_forcar.3mf", V, T, supports={i: paint3mf.leaf(1) for i in down_bar})
# so um quarto (filho 0) de cada triangulo de baixo da barra: testa a divisao de triangulos
paint3mf.write(WORK / "T_forcar_parte.3mf", V, T, supports={i: paint3mf.encode([1, 0, 0, 0]) for i in down_bar})

SUP = {"enable_support": True, "support_type": "normal(auto)"}
s_on = support_len(slice3mf("T.3mf", SUP))
s_blk = support_len(slice3mf("T_bloq.3mf", SUP))
s_off = support_len(slice3mf("T.3mf", {"enable_support": False}))
MAN = {"enable_support": True, "support_type": "normal(manual)"}  # manual: suporte so onde foi pintado
s_man0 = support_len(slice3mf("T.3mf", MAN))
s_enf = support_len(slice3mf("T_forcar.3mf", MAN))
s_part = support_len(slice3mf("T_forcar_parte.3mf", MAN))
s_enf_off = support_len(slice3mf("T_forcar.3mf", {"enable_support": False}))
print(f"suporte (mm de linha): auto={s_on:.0f} bloqueado={s_blk:.0f} desligado={s_off:.0f} manual_sem_pintura={s_man0:.0f} "
      f"manual_forcado={s_enf:.0f} manual_um_quarto={s_part:.0f} forcado_com_suporte_desligado={s_enf_off:.0f}")
check("3MF sem pintura: suporte automático aparece", s_on > 100, f"{s_on:.0f} mm")
check("bloquear em toda a peça: sem suporte", s_blk < 0.05 * s_on, f"{s_blk:.0f} mm")
check("suporte desligado e sem pintura: nada", s_off == 0, f"{s_off:.0f} mm")
check("suporte manual sem pintura: nada", s_man0 == 0, f"{s_man0:.0f} mm")
check("suporte manual + forçar embaixo da barra: suporte aparece", s_enf > 100, f"{s_enf:.0f} mm")
check("forçar só um quarto de cada triângulo: suporte menor (divisão lida certo)", 0 < s_part < 0.8 * s_enf,
      f"{s_part:.0f} mm de {s_enf:.0f}")
print("obs: com o suporte desligado, o Orca ignora o forçar:", f"{s_enf_off:.0f} mm")

# costura: cubo 20 mm, costura forcada na face da esquerda (x minimo)
V2, T2 = mesh([(100, 100, 0, 120, 120, 20)])
left = {i for i, t in enumerate(T2) if normal(V2, t)[0] < -0.99}
right = {i for i, t in enumerate(T2) if normal(V2, t)[0] > 0.99}
paint3mf.write(WORK / "cubo.3mf", V2, T2)
paint3mf.write(WORK / "cubo_costura_esq.3mf", V2, T2, seam={i: paint3mf.leaf(1) for i in left})
paint3mf.write(WORK / "cubo_costura_dir.3mf", V2, T2, seam={i: paint3mf.leaf(1) for i in right})

def seam_x(g):
    """X do primeiro ponto extrudado da parede externa em cada camada."""
    xs, typ, x, first = [], None, 0.0, False
    for l in g.splitlines():
        if l.startswith(";TYPE:"):
            typ = l[6:].strip(); first = typ == "Outer wall"; continue
        c = l.split(";")[0]
        if not c.startswith(("G1", "G0")): continue
        m = re.search(r"\bX(-?[\d.]+)", c)
        if first and re.search(r"\bE[\d.]", c):
            xs.append(x); first = False
        if m: x = float(m.group(1))
    return xs

for name, want in (("cubo_costura_esq.3mf", 100.0), ("cubo_costura_dir.3mf", 120.0)):
    xs = seam_x(slice3mf(name, {}))
    near = sum(1 for x in xs if abs(x - want) < 1.0)
    check(f"costura forçada em {name}: começa na face pintada", xs and near / len(xs) > 0.9,
          f"{near}/{len(xs)} camadas com X≈{want:.0f}")
xs0 = seam_x(slice3mf("cubo.3mf", {}))
print("sem pintura, X das costuras:", sorted(set(round(x) for x in xs0))[:6])
# 3MF sem pintura = STL (o caminho do 3MF nao muda o G-code) e o 3MF no formato que o app grava
# (vertices repetidos juntados, numeros como o Kotlin escreve: "99.0", "1.0E-5")
import struct
def java_float(v):
    f = struct.unpack("f", struct.pack("f", v))[0]
    for d in range(1, 10):
        t = "%.*g" % (d, f)
        if struct.unpack("f", struct.pack("f", float(t)))[0] == f:
            break
    x = float(t)
    if x == 0: return "0.0"
    if 1e-3 <= abs(x) < 1e7:
        r = repr(x); return r if "." in r or "e" in r else r + ".0"
    m, e = ("%.*e" % (d - 1, x)).split("e")
    if "." not in m: m += ".0"
    return f"{m}E{int(e)}"
import zipfile
def write_like_app(path, V, T, supports):
    idx, verts, tris = {}, [], []
    for t in T:
        tri = []
        for i in t:
            key = tuple(struct.pack("f", c) for c in V[i])
            if key not in idx: idx[key] = len(verts); verts.append(V[i])
            tri.append(idx[key])
        tris.append(tri)
    body = ['<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources><object id="1" type="model"><mesh><vertices>']
    body += ['<vertex x="%s" y="%s" z="%s"/>' % tuple(java_float(c) for c in v) for v in verts]
    body.append("</vertices><triangles>")
    for i, t in enumerate(tris):
        body.append('<triangle v1="%d" v2="%d" v3="%d"%s/>' % (*t, (' paint_supports="%s"' % supports[i]) if i in supports else ""))
    body.append('</triangles></mesh></object></resources><build><item objectid="1"/></build></model>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", paint3mf.CT); z.writestr("_rels/.rels", paint3mf.RELS); z.writestr("3D/3dmodel.model", "".join(body))

def commands(g):
    return [l.split(";", 1)[0].strip() for l in g.splitlines() if l.split(";", 1)[0].strip()]

import struct as _s
stl = WORK / "T.stl"
with open(stl, "wb") as fh:
    fh.write(b"T".ljust(80, b"\0")); fh.write(_s.pack("<I", len(T)))
    for t in T:
        fh.write(_s.pack("<3f", 0, 0, 0))
        for i in t: fh.write(_s.pack("<3f", *V[i]))
        fh.write(b"\0\0")
def slice_file(path, ov):
    ovb = json.dumps(ov).encode()
    q = urllib.parse.urlencode({"filename": path.name, "arrange": 0})
    r = json.loads(req(f"/slice?{q}", ovb + path.read_bytes(), {"X-Overrides-Length": str(len(ovb))}))
    return req(f"/gcode/{r['job']}").decode("utf-8", "replace") if r.get("ok") else ""
c_stl = commands(slice_file(stl, SUP)); c_3mf = commands(slice3mf("T.3mf", SUP))
check("3MF sem pintura dá o mesmo G-code que o STL", c_stl == c_3mf and len(c_stl) > 1000, f"{len(c_stl)} x {len(c_3mf)} comandos")
write_like_app(WORK / "T_app.3mf", V, T, {i: paint3mf.leaf(1) for i in down_bar})
s_app = support_len(slice3mf("T_app.3mf", MAN))
check("3MF no formato do app (vértices juntados, números do Kotlin): pintura vale igual", abs(s_app - s_enf) < 1, f"{s_app:.0f} mm (esperado {s_enf:.0f})")

print("FALHAS:", falhas); sys.exit(1 if falhas else 0)
