#!/usr/bin/env python3
"""Teste das opcoes da tela do Orca com o motor real.

1. Reenvia TODAS as opcoes com o valor atual (como o app faria) e fatia: o bloco de configuracao do
   G-code tem que sair igual ao fatiamento sem ajustes (prova que a conversao de cada opcao esta certa).
2. Fatia com ajustes de verdade em cada aba (processo, filamento, impressora) e confere no G-code.
Uso: test_overrides.py <token> <modelo.stl>   (a API precisa estar rodando em 127.0.0.1:8765)
"""
import json
import sys
import urllib.parse
import urllib.request
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import orca_options  # noqa: E402
from gen_orca_schema import read_config_block  # noqa: E402

TOK, MODEL = sys.argv[1], pathlib.Path(sys.argv[2])
BASE = "http://127.0.0.1:8765"


def call(method, path, body=None, ctype="application/json"):
    req = urllib.request.Request(BASE + path, data=body, method=method, headers={"X-Token": TOK, "Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        return e.read()


def slice_with(name, overrides):
    q = urllib.parse.urlencode({"filename": MODEL.name})
    ov = json.dumps(overrides).encode()
    req = urllib.request.Request(BASE + f"/slice?{q}", data=ov + MODEL.read_bytes(), method="POST",
                                 headers={"X-Token": TOK, "X-Overrides-Length": str(len(ov))})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            res = json.loads(r.read())
    except urllib.error.HTTPError as e:
        res = json.loads(e.read())
    if not res.get("ok"):
        print(f"[{name}] FALHOU:", res.get("erro"), (res.get("log") or "")[-1500:])
        return None
    g = call("GET", res["gcode_url"])
    out = pathlib.Path(f"/tmp/teste_{name}.gcode")
    out.write_bytes(g)
    return read_config_block(out)


falhas = 0
st = json.loads(call("POST", "/state", b"{}"))
opts = orca_options.opcoes()
nivel = json.loads(call("GET", "/schema?level=avancado"))["opcoes"]
todos = {k: st["valores"][k] for k in nivel if not opts[k].get("somente_leitura") and st["valores"].get(k) is not None}
print("opcoes reenviadas:", len(todos))
ref = slice_with("ref", {})
mesmo = slice_with("todas", todos)
if ref is None or mesmo is None:
    sys.exit(1)
diff = {k: (ref.get(k), mesmo.get(k)) for k in todos if ref.get(k) != mesmo.get(k)}
print("diferencas ao reenviar tudo igual:", len(diff))
for k, (a, b) in list(diff.items())[:40]:
    print(f"  {k}: {a!r:.80} -> {b!r:.80}")
falhas += len(diff)

casos = {
    "processo": {"seam_slope_type": "all", "ironing_type": "top", "wall_generator": "arachne", "fuzzy_skin": "external",
                 "fuzzy_skin_thickness": 0.2, "top_surface_pattern": "concentric", "sparse_infill_pattern": "gyroid",
                 "infill_anchor_max": "15", "outer_wall_line_width": "110%", "slow_down_layers": 2,
                 "enable_overhang_speed": False, "skirt_loops": 2, "brim_type": "outer_only", "brim_width": 4},
    "filamento": {"filament_retraction_length": 0.6, "filament_flow_ratio": 0.95, "pressure_advance": 0.04,
                  "enable_pressure_advance": True, "fan_min_speed": 40, "nozzle_temperature_range_high": 240},
    "impressora": {"retraction_length": 0.9, "z_hop": 0.3, "machine_max_speed_x": 400,
                   "machine_start_gcode": "; INICIO DO FATIADOR DE BOLSO\nG28\nG1 Z5 F3000"},
}
for name, ov in casos.items():
    blk = slice_with(name, ov)
    if blk is None:
        falhas += 1
        continue
    for k, v in ov.items():
        got = blk.get(k)
        want = orca_options.to_profile(k, v, None)
        want = want[0] if isinstance(want, list) else want
        okv = got is not None and (got.split(",")[0] == str(want) or got.replace("\\n", "\n") == str(want) or
                                   (isinstance(v, (int, float)) and not isinstance(v, bool) and abs(float(got.split(",")[0].rstrip("%")) - v) < 1e-6))
        print(f"[{name}] {k} = {got!r:.60} {'OK' if okv else 'ERRADO (esperado ' + repr(want) + ')'}")
        falhas += 0 if okv else 1
print("FALHAS:", falhas)
sys.exit(1 if falhas else 0)
