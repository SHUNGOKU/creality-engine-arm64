#!/usr/bin/env python3
"""Gera o G-code do teste de retracao do Orca (Calibracao > Retracao) para a Ender-3 V3 SE, sem modificar o Orca.

Como o Orca de PC faz (Plater::calib_retraction + GCode.cpp, Calib_Retraction_tower):
  - modelo: resources/calib/retraction/retraction_tower.drc, cortado na altura 1,4 + (fim - inicio) / passo;
  - ajustes do objeto: 2 paredes, sem topo, 3 de base, 0% de preenchimento, camada 0,2, costura alinhada...;
  - em cada camada: retracao = inicio + floor(max(0, z - 0,4)) * passo.
Como a linha de comando nao tem esse modo, o Orca fatia a torre uma vez para cada comprimento de retracao
(sem mudar mais nada) e cada camada do G-code final e copiada, inteira, do fatiamento com o comprimento daquela
altura. Todas as linhas saem do proprio Orca.

Uso: gerar_teste_retracao.py <token> <AppRun> <calib_dir> <saida.gcode> [inicio fim passo [temp_bico]]"""
import json, math, pathlib, re, shutil, subprocess, sys, urllib.parse, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import mesh_ops
from slice_api import read_stl_triangles

TOK, ORCA, CAL, OUT = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3]), pathlib.Path(sys.argv[4])
START, END, STEP = (float(x) for x in (sys.argv[5:8] if len(sys.argv) >= 8 else ("0", "2", "0.1")))
TEMP = int(sys.argv[8]) if len(sys.argv) >= 9 and sys.argv[8] else None
BASE = "http://127.0.0.1:8765"
W = pathlib.Path("/tmp/retracao"); shutil.rmtree(W, ignore_errors=True); W.mkdir()

def req(path, body=None, headers=None):
    r = urllib.request.Request(BASE + path, data=body, method="POST" if body is not None else "GET", headers={"X-Token": TOK, **(headers or {})})
    with urllib.request.urlopen(r, timeout=900) as h:
        return h.read()

# 1. modelo do Orca (.drc) -> STL pelo proprio Orca, cortado como o Orca corta
conv = W / "conv"; conv.mkdir()
subprocess.run(["xvfb-run", "-a", ORCA, "--export-stl", "--outputdir", str(conv), str(CAL / "retraction" / "retraction_tower.drc")],
               capture_output=True, text=True, timeout=300)
stl = sorted(conv.rglob("*.stl"))[0]
tris = mesh_ops.drop_to_bed([tuple(t) for t in read_stl_triangles(stl)])
lo, hi = mesh_ops.bbox(tris)
height = 1.0 + 0.4 + (END - START) / STEP - 1e-4
if height < hi[2] - lo[2]:
    tris, _ = mesh_ops.cut(tris, "z", height / (hi[2] - lo[2]), "lower")
tris = mesh_ops.drop_to_bed(tris)
lo, hi = mesh_ops.bbox(tris)
dx, dy = 110 - (lo[0] + hi[0]) / 2, 110 - (lo[1] + hi[1]) / 2
import struct
model = W / "torre_retracao.stl"
with open(model, "wb") as fh:
    fh.write(b"retracao".ljust(80, b"\0")); fh.write(struct.pack("<I", len(tris)))
    for t in tris:
        fh.write(struct.pack("<3f", 0, 0, 0))
        for k in range(3): fh.write(struct.pack("<3f", t[3 * k] + dx, t[3 * k + 1] + dy, t[3 * k + 2]))
        fh.write(b"\0\0")
print(f"torre: {hi[0]-lo[0]:.1f} x {hi[1]-lo[1]:.1f} x {hi[2]-lo[2]:.2f} mm")

# 2. os ajustes que o Orca aplica no teste
prof = json.loads(req("/profiles"))
PROC, FIL = prof["padrao"]["processo"], prof["padrao"]["filamento"]
CALIB = {"enable_wrapping_detection": False, "wipe_inward": False, "resonance_avoidance": False, "use_firmware_retraction": False,
         "wall_loops": 2, "top_shell_layers": 0, "bottom_shell_layers": 3, "sparse_infill_density": 0,
         "initial_layer_print_height": 0.2, "layer_height": 0.2, "alternate_extra_wall": False, "seam_position": "aligned",
         "wall_sequence": "inner wall/outer wall", "overhang_reverse": False, "precise_z_height": False, "seam_slope_type": "none"}
if TEMP:
    if not 170 <= TEMP <= 300: sys.exit("temperatura fora de 170-300")
    CALIB.update(nozzle_temperature=TEMP, nozzle_temperature_initial_layer=TEMP)
lengths = [round(START + i * STEP, 4) for i in range(int(round((END - START) / STEP)) + 1)]

def layers_of(g):
    parts = re.split(r"(?m)^(?=;LAYER_CHANGE\s*$)", g)
    return parts[0], parts[1:]

slices = {}
for L in lengths:
    ov = dict(CALIB, retraction_length=L, filament_retraction_length=L)
    ovb = json.dumps(ov).encode()
    q = urllib.parse.urlencode({"filename": model.name, "process": PROC, "filament": FIL, "arrange": 0, "salvar": 0})
    r = json.loads(req(f"/slice?{q}", ovb + model.read_bytes(), {"X-Overrides-Length": str(len(ovb))}))
    if not r.get("ok"):
        sys.exit(f"Orca nao fatiou com retracao {L}: {r.get('erro')}")
    slices[L] = req(f"/gcode/{r['job']}").decode("utf-8", "replace")
print("fatias:", len(slices), "filamento:", FIL, "processo:", PROC)

# 3. junta: cada camada vem do fatiamento com a retracao daquela altura
head, base_layers = layers_of(slices[lengths[0]])
assert re.search(r"(?m)^M83\b", head), "o G-code precisa de extrusao relativa (M83) para juntar camadas"
zs = []
for lay in base_layers:
    m = re.search(r"(?m)^;Z:([\d.]+)", lay)
    zs.append(float(m.group(1)) if m else None)
per = {L: layers_of(g)[1] for L, g in slices.items()}
for L, ls in per.items():
    assert len(ls) == len(base_layers), f"numero de camadas diferente com retracao {L}"
out, used = [head], []
for i, z in enumerate(zs):
    L = START + math.floor(max(0.0, z - 0.4) + 1e-9) * STEP
    L = min(lengths, key=lambda x: abs(x - L))
    used.append((z, L))
    lay = per[L][i]
    lay = lay.replace(";LAYER_CHANGE\n", f";LAYER_CHANGE\n; Calib_Retraction_tower: Z_HEIGHT: {z:g}, length:{L:g}\n", 1)
    out.append(lay)
OUT.write_text("".join(out))

# 4. confere: cada retracao da camada tem o tamanho daquela altura
bad, checked = 0, 0
for z, L in used:
    pass
z, L, cur, events = 0.0, None, 0.0, []
for line in OUT.read_text().splitlines():
    m = re.match(r"; Calib_Retraction_tower: Z_HEIGHT: ([\d.]+), length:([\d.]+)", line)
    if m: z, L = float(m.group(1)), float(m.group(2)); continue
    c = line.split(";")[0]
    if not c.startswith("G1"): continue
    e = re.search(r"\bE(-?[\d.]+)", c)
    if not e: continue
    ev = float(e.group(1))
    if ev < 0: cur += -ev
    elif cur > 0:
        if L is not None: events.append((z, L, round(cur, 4)))
        cur = 0.0
for z_, L_, amt in events:
    checked += 1
    if abs(amt - L_) > 0.011: bad += 1
print(f"retracoes conferidas: {checked}, fora do esperado: {bad}")
summary = {}
for z_, L_, amt in events:
    summary.setdefault(L_, []).append(amt)
print("comprimento: retracoes medidas (min-max, quantidade)")
for L_ in sorted(summary):
    v = summary[L_]; print(f"  {L_:.1f} mm: {min(v):.3f}-{max(v):.3f} ({len(v)})")
temps = sorted(set(re.findall(r"(?m)^M10[49] S(\d+)", OUT.read_text())) - {"0"})
print("temperaturas do bico no arquivo:", temps)
if TEMP and temps != [str(TEMP)]: bad += 1
print("altura total:", max(z for z in zs if z), "mm; camadas:", len(zs))
sys.exit(1 if bad else 0)
