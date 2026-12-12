#!/usr/bin/env python3
"""Testa com o motor real: escala por eixo, espelhar, avisos do fatiamento traduzidos e tipo de placa.
Uso: test_ferramentas.py <token> <pasta com os modelos> <AppRun do Orca>"""
import json, pathlib, subprocess, sys, urllib.parse, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from slice_api import parse_info

TOK, D, ORCA = sys.argv[1], pathlib.Path(sys.argv[2]), sys.argv[3]
BASE = "http://127.0.0.1:8765"
falhas = 0


def req(path, body=None, headers=None):
    r = urllib.request.Request(BASE + path, data=body, method="POST" if body is not None else "GET",
                               headers={"X-Token": TOK, **(headers or {})})
    try:
        with urllib.request.urlopen(r, timeout=600) as h:
            return h.read()
    except urllib.error.HTTPError as e:
        return e.read()


def check(name, ok, info=""):
    global falhas
    print(("OK    " if ok else "FALHA ") + name, info)
    falhas += 0 if ok else 1


def prepare(model, ops):
    q = urllib.parse.urlencode({"filename": model.name, "ops": json.dumps(ops)})
    return json.loads(req(f"/prepare?{q}", model.read_bytes()))


def info_of(res, name):
    stl = pathlib.Path(f"/tmp/{name}.stl"); stl.write_bytes(req(res["url"]))
    out = subprocess.run(["xvfb-run", "-a", ORCA, "--info", str(stl)], capture_output=True, text=True, timeout=120).stdout
    return parse_info(out)[0]


# 1. escala por eixo: cubo 20 -> 40 x 20 x 15 (volume 8000 x 2 x 1 x 0,75 = 12000)
r = prepare(D / "cubo_ok.stl", [{"op": "scale_xyz", "value": [2, 1, 0.75]}])
check("escala por eixo 200%/100%/75%", r.get("tamanho_mm") == [40.0, 20.0, 15.0], r.get("tamanho_mm") or r)
i = info_of(r, "escala")
check("  malha continua fechada e com volume certo (12000 mm3)", i.get("fechada") and abs(i.get("volume_mm3", 0) - 12000) < 1, i)

# 2. espelhar em X a peca de teste: mesmo tamanho, malha fechada, volume positivo (normais para fora)
orig = prepare(D / "previa.stl", [])
for ax in "xyz":
    r = prepare(D / "previa.stl", [{"op": "mirror", "value": ax}])
    i = info_of(r, "espelho_" + ax)
    vo = info_of(orig, "orig")["volume_mm3"]
    check(f"espelhar {ax.upper()}", r.get("tamanho_mm") == orig.get("tamanho_mm") and i.get("fechada") and abs(i["volume_mm3"] - vo) < 1,
          f'{r.get("tamanho_mm")} vol {i.get("volume_mm3")} (original {vo})')

# 3. aviso do fatiamento: peca com balanco e sem suporte
def slice_(model, ov):
    ovb = json.dumps(ov).encode()
    q = urllib.parse.urlencode({"filename": model.name})
    return json.loads(req(f"/slice?{q}", ovb + model.read_bytes(), {"X-Overrides-Length": str(len(ovb))}))

r = slice_(D / "previa.stl", {"enable_support": False})
av = r.get("avisos") or []
print("   avisos:", json.dumps(av, ensure_ascii=False))
check("aviso de balanco/regiao flutuante em portugues", r.get("ok") and any("objeto" in a["texto"] and "suporte" in a["texto"] for a in av))
r2 = slice_(D / "previa.stl", {"enable_support": True})
check("com suporte ligado o aviso some", r2.get("ok") and not r2.get("avisos"), r2.get("avisos"))

# 4. tipo de placa: Placa de Engenharia usa eng_plate_temp (45 no CR-PLA) em vez de 50
r = slice_(D / "cubo_ok.stl", {"curr_bed_type": "Engineering Plate"})
g = req(r["gcode_url"]).decode(errors="ignore") if r.get("ok") else ""
bt = [l for l in g.splitlines() if l.startswith("; curr_bed_type")]
m190 = [l for l in g.splitlines() if l.startswith(("M190", "M140"))][:3]
check("tipo de placa gravado no G-code", bt == ["; curr_bed_type = Engineering Plate"], bt)
check("mesa a 45 °C na Placa de Engenharia", any("S45" in l for l in m190) and r["temperaturas"]["mesa"] == 45, (m190, r.get("temperaturas")))
r = slice_(D / "cubo_ok.stl", {})
g = req(r["gcode_url"]).decode(errors="ignore")
check("sem escolher: placa padrao do Orca a 50 °C", any("S50" in l for l in g.splitlines() if l.startswith(("M190", "M140"))),
      [l for l in g.splitlines() if l.startswith("; curr_bed_type")])
s = json.loads(req("/schema?level=simples"))
check("/schema traz o tipo de placa", "curr_bed_type" in s.get("extras", {}), list(s.get("extras", {})))
print("FALHAS:", falhas)
sys.exit(1 if falhas else 0)
