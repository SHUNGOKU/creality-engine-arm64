#!/usr/bin/env python3
"""Teste de regressao: o caminho do app (API) gera o MESMO G-code que o Orca chamado direto?

Para cada modelo e conjunto de ajustes:
  A) fatia pela API, como o app faz (perfis achatados + ajustes no formato do app);
  B) fatia chamando o Orca direto, com perfis achatados por flatten_profile.py e os ajustes escritos a mao
     no formato do Orca (caminho independente da conversao do app).
Compara todas as linhas de comando do G-code (movimentos, temperaturas, ventoinha...). Tambem confere
a orientacao: a altura maxima impressa tem que ser a altura do modelo.

Uso: test_regressao.py <token> <AppRun do Orca> <pasta de perfis da Creality> <pasta de trabalho>"""
import hashlib, json, math, pathlib, re, struct, subprocess, sys, urllib.parse, urllib.request

TOK, ORCA, VENDOR, WORK = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3]), pathlib.Path(sys.argv[4])
WORK.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:8765"
MACHINE = "Creality Ender-3 V3 SE 0.4 nozzle"
falhas = 0


def check(name, ok, info=""):
    global falhas
    print(("OK    " if ok else "FALHA ") + name, info)
    falhas += 0 if ok else 1


# ---------------------------------------------------------------- modelos
def box(x0, y0, z0, x1, y1, z1):
    v = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    f = [(0,2,1),(1,2,3),(4,5,6),(5,7,6),(0,1,4),(1,5,4),(2,6,3),(3,6,7),(0,4,2),(2,4,6),(1,3,5),(3,7,5)]
    return [tuple(v[i] for i in t) for t in f]


def write_stl(path, tris):
    with open(path, "wb") as fh:
        fh.write(b"regressao".ljust(80, b"\0")); fh.write(struct.pack("<I", len(tris)))
        for t in tris:
            fh.write(struct.pack("<3f", 0, 0, 0))
            for p in t: fh.write(struct.pack("<3f", *p))
            fh.write(b"\0\0")


def t_shape():
    """"T" em pe, 22 x 10 x 20 mm: haste 6 mm no meio e barra no topo (precisa de suporte embaixo dos bracos)."""
    tris = []
    for tri in box(8, 0, 0, 14, 10, 16) + box(0, 0, 16, 22, 10, 20):
        tris.append(tri)
    return tris  # duas cascas que se encostam: o Orca une (como no Support_test do usuario)


MODELS = {
    "cubo_20mm.stl": (box(0, 0, 0, 20, 20, 20), 20.0),
    "T_22x10x20.stl": (t_shape(), 20.0),
    "torre_fina.stl": (box(0, 0, 0, 8, 8, 40), 40.0),
}
for name, (tris, _) in MODELS.items():
    write_stl(WORK / name, tris)

# ---------------------------------------------------------------- ajustes: formato do app -> formato do Orca (a mao)
CASES = {
    "padrao": ({}, {}, {}),
    "suporte_normal": ({"enable_support": True, "support_type": "normal(auto)"},
                       {"enable_support": "1", "support_type": "normal(auto)"}, {}),
    "suporte_arvore": ({"enable_support": True, "support_type": "tree(auto)"},
                       {"enable_support": "1", "support_type": "tree(auto)"}, {}),
    "predefinicao_usuario": ({"wall_loops": 4, "sparse_infill_density": 33, "top_shell_layers": 6,
                              "nozzle_temperature": 207, "filament_flow_ratio": 0.93},
                             {"wall_loops": "4", "sparse_infill_density": "33%", "top_shell_layers": "6"},
                             {"nozzle_temperature": ["207"], "filament_flow_ratio": ["0.93"]}),
    "camada_028_gyroid": ({"layer_height": 0.28, "sparse_infill_pattern": "gyroid"},
                          {"layer_height": "0.28", "sparse_infill_pattern": "gyroid"}, {}),
}


def req(path, body=None, headers=None):
    r = urllib.request.Request(BASE + path, data=body, method="POST" if body is not None else "GET",
                               headers={"X-Token": TOK, **(headers or {})})
    with urllib.request.urlopen(r, timeout=900) as h:
        return h.read()


prof = json.loads(req("/profiles"))
PROC, FIL = prof["padrao"]["processo"], prof["padrao"]["filamento"]
for kind, name, out in (("machine", MACHINE, "machine.json"), ("process", PROC, "process.json"), ("filament", FIL, "filament.json")):
    subprocess.run([sys.executable, str(pathlib.Path(__file__).parent / "flatten_profile.py"), str(VENDOR), kind, name,
                    str(WORK / out)], check=True, capture_output=True)


def commands(gcode):
    """Linhas de comando (sem comentarios). O que a impressora executa."""
    out = []
    for line in gcode.splitlines():
        c = line.split(";", 1)[0].strip()
        if c:
            out.append(c)
    return out


def max_z_printed(cmds):
    z, e_on, top = 0.0, False, 0.0
    for c in cmds:
        if c.startswith(("G0", "G1", "G2", "G3")):
            m = re.search(r"\bZ(-?[\d.]+)", c)
            if m: z = float(m.group(1))
            if re.search(r"\bE[\d.]", c) and re.search(r"\b[XY]-?[\d.]", c):
                top = max(top, z)
    return top


def direct(model, pov, fov, tag):
    d = WORK / f"direto_{tag}"; (d / "out").mkdir(parents=True, exist_ok=True)
    for src, extra in (("process.json", pov), ("filament.json", fov)):
        cfg = json.loads((WORK / src).read_text())
        cfg.update(extra)
        (d / src).write_text(json.dumps(cfg))
    cmd = [ORCA, "--slice", "0", "--arrange", "1", "--align-to-y-axis=0", "--orient", "0", "--ensure-on-bed",
           "--load-settings", f"{WORK/'machine.json'};{d/'process.json'}", "--load-filaments", str(d / "filament.json"),
           "--outputdir", str(d / "out"), str(model)]
    p = subprocess.run(["xvfb-run", "-a"] + cmd, capture_output=True, text=True, timeout=900)
    g = list((d / "out").glob("*.gcode"))
    if not g:
        raise RuntimeError((p.stdout + p.stderr)[-800:])
    return g[0].read_text(errors="replace")


def via_api(model, ov):
    ovb = json.dumps(ov).encode()
    q = urllib.parse.urlencode({"filename": model.name, "process": PROC, "filament": FIL})
    r = json.loads(req(f"/slice?{q}", ovb + model.read_bytes(), {"X-Overrides-Length": str(len(ovb))}))
    if not r.get("ok"):
        raise RuntimeError(r.get("erro"))
    return req(f"/gcode/{r['job']}").decode("utf-8", "replace")


resumo = []
for mname, (_, height) in MODELS.items():
    model = WORK / mname
    for case, (app_ov, pov, fov) in CASES.items():
        tag = f"{model.stem}_{case}"
        try:
            ga, gd = via_api(model, app_ov), direct(model, pov, fov, tag)
        except Exception as e:
            check(f"{tag}: fatiar", False, str(e)[:500]); continue
        ca, cd = commands(ga), commands(gd)
        same = ca == cd
        diff = ""
        if not same:
            for i, (x, y) in enumerate(zip(ca, cd)):
                if x != y:
                    diff = f"1a diferença na linha de comando {i}: app={x!r} direto={y!r}"; break
            else:
                diff = f"tamanhos diferentes: app={len(ca)} direto={len(cd)}"
        zt = max_z_printed(ca)
        h = hashlib.sha256("\n".join(ca).encode()).hexdigest()[:12]
        check(f"{tag}: G-code do app = Orca direto", same, f"{len(ca)} comandos, sha {h}" if same else diff)
        check(f"{tag}: orientação mantida (altura impressa {zt:.2f} mm)", abs(zt - height) < 0.31, f"modelo {height} mm")
        resumo.append((tag, len(ca), h))

# C) caminho 100% do Orca: predefinicoes do usuario na pasta do Orca, herdando pelo nome (o proprio Orca resolve
# a heranca, sem o nosso achatamento). Precisa da pasta de dados com system/ (argumento 5).
if len(sys.argv) > 5:
    od = pathlib.Path(sys.argv[5])
    def user_preset(kind, folder, name, parent, extra):
        sid = {"process": "print_settings_id", "filament": "filament_settings_id", "machine": "printer_settings_id"}[kind]
        d = {"version": "2.5.1.0", "name": name, "from": "User", "inherits": parent, "is_custom_defined": "0",
             sid: [name] if kind == "filament" else name, **extra}
        f = od / "user" / "default" / folder / f"{name}.json"
        f.parent.mkdir(parents=True, exist_ok=True); f.write_text(json.dumps(d, indent=4)); return f
    for mname in ("cubo_20mm.stl", "T_22x10x20.stl"):
        for case in ("padrao", "predefinicao_usuario"):
            app_ov, pov, fov = CASES[case]
            tag = f"{pathlib.Path(mname).stem}_{case}"
            fm = user_preset("machine", "machine", f"M_{tag}", MACHINE, {})
            fp = user_preset("process", "process", f"P_{tag}", PROC, pov)
            ff = user_preset("filament", "filament", f"F_{tag}", FIL, fov)
            d = WORK / f"orca_{tag}"; (d / "out").mkdir(parents=True, exist_ok=True)
            cmd = ["xvfb-run", "-a", ORCA, "--datadir", str(od), "--slice", "0", "--arrange", "1", "--align-to-y-axis=0", "--orient", "0",
                   "--ensure-on-bed", "--load-settings", f"{fm};{fp}", "--load-filaments", str(ff),
                   "--outputdir", str(d / "out"), str(WORK / mname)]
            pr = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
            g = list((d / "out").glob("*.gcode"))
            if not g:
                check(f"{tag}: Orca pelas predefinições", False, (pr.stdout + pr.stderr)[-600:]); continue
            co = commands(g[0].read_text(errors="replace"))
            ca = commands(via_api(WORK / mname, app_ov))
            diff = next((f"linha {i}: app={x!r} orca={y!r}" for i, (x, y) in enumerate(zip(ca, co)) if x != y),
                        "" if len(ca) == len(co) else f"tamanhos: app={len(ca)} orca={len(co)}")
            check(f"{tag}: G-code do app = Orca resolvendo as predefinições sozinho", not diff, diff or f"{len(ca)} comandos")

def wall_extents(gcode, zmin, zmax):
    """Extensao X/Y da parede externa entre duas alturas (onde a peca esta de fato na mesa)."""
    z = x = y = 0.0; typ = None; e = [1e9, -1e9, 1e9, -1e9]
    for l in gcode.splitlines():
        if l.startswith(";TYPE:"): typ = l[6:].strip(); continue
        c = l.split(";")[0]
        if not c.startswith(("G0", "G1")): continue
        for k, v in re.findall(r"([XYZ])(-?[\d.]+)", c):
            if k == "X": x = float(v)
            elif k == "Y": y = float(v)
            else: z = float(v)
        if typ == "Outer wall" and re.search(r"\bE[\d.]", c) and zmin <= z <= zmax:
            e = [min(e[0], x), max(e[1], x), min(e[2], y), max(e[3], y)]
    return e

# orientacao na mesa: a barra do T (22 mm) tem que continuar no eixo X, como o app mostra
for case in ("padrao", "suporte_normal"):
    g = via_api(WORK / "T_22x10x20.stl", CASES[case][0])
    e = wall_extents(g, 16.1, 20.0)
    w, d = e[1] - e[0], e[3] - e[2]
    check(f"T {case}: barra continua no eixo X (não girou na mesa)", abs(w - 22) < 1.0 and abs(d - 10) < 1.0,
          f"parede externa da barra: X {w:.1f} mm × Y {d:.1f} mm (esperado 22 × 10)")

# cena montada no app (arrange=0): cada peca fica onde o usuario pos
tris = box(50, 140, 0, 70, 160, 10)  # cubo 20 x 20 x 10 centrado em (60, 150)
write_stl(WORK / "cena_fora_do_centro.stl", tris)
ovb = b"{}"
q = urllib.parse.urlencode({"filename": "cena_fora_do_centro.stl", "process": PROC, "filament": FIL, "arrange": 0})
r = json.loads(req(f"/slice?{q}", ovb + (WORK / "cena_fora_do_centro.stl").read_bytes(), {"X-Overrides-Length": "2"}))
g = req(f"/gcode/{r['job']}").decode("utf-8", "replace") if r.get("ok") else ""
e = wall_extents(g, 0.1, 10.0)
cx, cy = (e[0] + e[1]) / 2, (e[2] + e[3]) / 2
check("cena montada (arrange=0): peça fica na posição do app", r.get("ok") and abs(cx - 60) < 0.5 and abs(cy - 150) < 0.5,
      f"centro no G-code ({cx:.1f}, {cy:.1f}), esperado (60, 150)" if r.get("ok") else r.get("erro"))

# projeto 3MF (salvar projeto): o 3MF que o Orca grava, aberto de novo no Orca sem nenhuma configuracao extra,
# tem que dar o mesmo G-code que o app fatiando a mesma cena
for case in ("padrao", "predefinicao_usuario", "suporte_normal"):
    app_ov = CASES[case][0]
    write_stl(WORK / "cena_T.stl", [tuple((x + 50, y + 140, z) for (x, y, z) in t) for t in t_shape()])
    ovb = json.dumps(app_ov).encode()
    q = urllib.parse.urlencode({"filename": "cena_T.stl", "process": PROC, "filament": FIL, "arrange": 0,
                                "nome_processo": "Minha Predef", "nome_filamento": "Meu PLA"})
    r = json.loads(req(f"/export3mf?{q}", ovb + (WORK / "cena_T.stl").read_bytes(), {"X-Overrides-Length": str(len(ovb))}))
    if not r.get("ok"):
        check(f"projeto 3MF {case}: gerar", False, r); continue
    proj = WORK / f"projeto_{case}.3mf"; proj.write_bytes(req(r["url"]))
    d = WORK / f"proj_{case}"; (d / "out").mkdir(parents=True, exist_ok=True)
    pr = subprocess.run(["xvfb-run", "-a", ORCA, "--slice", "0", "--outputdir", str(d / "out"), str(proj)],
                        capture_output=True, text=True, timeout=900)
    g = list((d / "out").glob("*.gcode"))
    if not g:
        check(f"projeto 3MF {case}: o Orca fatia o projeto salvo", False, (pr.stdout + pr.stderr)[-600:]); continue
    co = commands(g[0].read_text(errors="replace"))
    q2 = urllib.parse.urlencode({"filename": "cena_T.stl", "process": PROC, "filament": FIL, "arrange": 0})
    r2 = json.loads(req(f"/slice?{q2}", ovb + (WORK / "cena_T.stl").read_bytes(), {"X-Overrides-Length": str(len(ovb))}))
    ca = commands(req(f"/gcode/{r2['job']}").decode("utf-8", "replace"))
    diff = next((f"linha {i}: app={x!r} projeto={y!r}" for i, (x, y) in enumerate(zip(ca, co)) if x != y),
                "" if len(ca) == len(co) else f"tamanhos: app={len(ca)} projeto={len(co)}")
    check(f"projeto 3MF {case}: Orca fatiando o projeto salvo = app", not diff, diff or f"{len(ca)} comandos, {proj.stat().st_size // 1024} KB")

# o "T" com suporte: suporte existe (linhas de suporte) e a peca nao foi deitada
g = via_api(WORK / "T_22x10x20.stl", {"enable_support": True, "support_type": "normal(auto)"})
check("T com suporte: G-code tem linhas de suporte", ";TYPE:Support" in g or "; FEATURE: Support" in g,
      sorted(set(re.findall(r"^;\s*(?:TYPE|FEATURE):\s*(.+)$", g, re.M))))

print("\nresumo:")
for t, n, h in resumo:
    print(f"  {t:40s} {n:7d} comandos  sha {h}")
print("FALHAS:", falhas)
sys.exit(1 if falhas else 0)
