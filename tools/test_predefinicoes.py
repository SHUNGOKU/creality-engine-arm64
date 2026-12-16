#!/usr/bin/env python3
"""Testa com o motor real as predefinicoes do usuario (Fase 4).
Uso: test_predefinicoes.py <token> <pasta com os modelos> <AppRun do Orca> <pasta de perfis achatados>"""
import io, json, pathlib, re, subprocess, sys, urllib.parse, urllib.request, zipfile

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


def jpost(path, obj):
    return json.loads(req(path, json.dumps(obj).encode(), {"Content-Type": "application/json"}))


def check(name, ok, info=""):
    global falhas
    print(("OK    " if ok else "FALHA ") + name, info)
    falhas += 0 if ok else 1


prof = json.loads(req("/profiles"))
ch = prof.get("chaves") or {}
check("/profiles diz o tipo de cada opção", len(ch) > 600 and ch.get("wall_loops") == "process"
      and ch.get("nozzle_temperature") == "filament" and ch.get("machine_start_gcode") == "machine"
      and "curr_bed_type" not in ch, f"{len(ch)} chaves")

PROC, FIL = prof["padrao"]["processo"], prof["padrao"]["filamento"]
pv = {"wall_loops": 4, "sparse_infill_density": 33, "top_shell_layers": 6}
fv = {"nozzle_temperature": 207, "filament_flow_ratio": 0.93}

# 1. exportar no formato do Orca e importar de volta
ep = jpost("/preset/export", {"tipo": "process", "nome": "Minha Predef", "herda": PROC, "valores": pv})
p = ep.get("preset", {})
check("exportar processo: formato do Orca", p.get("from") == "User" and p.get("inherits") == PROC
      and p.get("print_settings_id") == "Minha Predef" and p.get("wall_loops") == "4"
      and p.get("sparse_infill_density") == "33%" and "version" in p, p)
ef = jpost("/preset/export", {"tipo": "filament", "nome": "Meu PLA", "herda": FIL, "valores": fv})
f = ef.get("preset", {})
check("exportar filamento: listas como no Orca", f.get("filament_settings_id") == ["Meu PLA"]
      and f.get("nozzle_temperature") == ["207"], f)
back = json.loads(req("/preset/import?filename=p.json", json.dumps(p).encode()))
bp = (back.get("predefinicoes") or [{}])[0]
check("importar o que foi exportado devolve os mesmos valores", bp.get("tipo") == "process" and bp.get("herda") == PROC
      and {k: float(v) for k, v in bp.get("valores", {}).items()} == {k: float(v) for k, v in pv.items()}, bp)

buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("bundle_structure.json", "{}")
    z.writestr("process/Minha Predef.json", json.dumps(p))
    z.writestr("filament/Meu PLA.json", json.dumps(f))
bz = json.loads(req("/preset/import?filename=tudo.orca_filament", buf.getvalue()))
check("importar pacote zip com duas predefinições", sorted(x["tipo"] for x in bz.get("predefinicoes", [])) == ["filament", "process"], bz)

# 2. fatiar com as predefinicoes (valores + nomes): o G-code tem os valores e os nomes
model = D / "cubo_ok.stl"
ov = {**pv, **fv}
ovb = json.dumps(ov).encode()
q = urllib.parse.urlencode({"filename": model.name, "process": PROC, "filament": FIL,
                            "nome_processo": "Minha Predef", "nome_filamento": "Meu PLA"})
r = json.loads(req(f"/slice?{q}", ovb + model.read_bytes(), {"X-Overrides-Length": str(len(ovb))}))
ok = r.get("ok")
g = req(f"/gcode/{r['job']}").decode("utf-8", "replace") if ok else ""
cfg = {m.group(1): m.group(2) for m in re.finditer(r"^; (\w+) = (.*)$", g, re.M)}
check("fatiar com a predefinição do usuário", ok, r.get("erro", ""))
check("  valores da predefinição no G-code", cfg.get("wall_loops") == "4" and cfg.get("sparse_infill_density") == "33%"
      and cfg.get("top_shell_layers") == "6" and cfg.get("filament_flow_ratio") == "0.93",
      {k: cfg.get(k) for k in ("wall_loops", "sparse_infill_density", "top_shell_layers", "filament_flow_ratio")})
check("  temperatura do filamento no G-code", re.search(r"^M10[49] S207\b", g, re.M) is not None)
check("  nomes das predefinições no G-code", cfg.get("print_settings_id") == "Minha Predef"
      and "Meu PLA" in (cfg.get("filament_settings_id") or ""),
      {k: cfg.get(k) for k in ("print_settings_id", "filament_settings_id", "printer_settings_id")})

# 3. compatibilidade: o proprio Orca carrega o JSON exportado (com "inherits") direto pela linha de comando
flat = pathlib.Path(sys.argv[4])
# os arquivos vao para a pasta de predefinicoes do usuario do Orca (user/default/process e /filament), como se
# fossem importados no Orca de PC; o proprio carregador de predefinicoes do Orca le e resolve o "inherits"
datadir = pathlib.Path(sys.argv[5])
proc_f = datadir / "user" / "default" / "process" / "Minha Predef.json"
fil_f = datadir / "user" / "default" / "filament" / "Meu PLA.json"
for path, obj in ((proc_f, p), (fil_f, f)):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=4))
work = pathlib.Path("/tmp/compat"); work.mkdir(exist_ok=True)
out = work / "out"; out.mkdir(exist_ok=True)
logf = work / "orca.log"
cmd = ["xvfb-run", "-a", ORCA, "--datadir", str(datadir), "--debug", "4", "--logfile", str(logf), "--slice", "0", "--arrange", "1", "--load-settings",
       f"{flat/'machine.json'};{proc_f}", "--load-filaments", str(fil_f), "--outputdir", str(out), str(model)]
pr = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
gc = list(out.glob("*.gcode"))
txt = gc[0].read_text(errors="replace") if gc else ""
c2 = {m.group(1): m.group(2) for m in re.finditer(r"^; (\w+) = (.*)$", txt, re.M)}
check("compatibilidade: o Orca lê a predefinição exportada (herdando do sistema)",
      bool(gc) and c2.get("wall_loops") == "4" and c2.get("sparse_infill_density") == "33%",
      {k: c2.get(k) for k in ("wall_loops", "sparse_infill_density", "layer_height", "print_settings_id")}
      if gc else (pr.stdout + pr.stderr)[-800:] + "\n--- log:\n" + "\n".join(
          l for l in (logf.read_text(errors="replace").splitlines() if logf.exists() else [])
          if re.search(r"Minha|Meu PLA|user|inherit|load_user|vendor|system|data_dir|error", l, re.I))[-6000:])

# 3b. salvar=0: o G-code nao vai sozinho para a pasta de exportacao (o app salva pelo botao Salvar)
exp = pathlib.Path("/tmp/exp/Fatiador")
before = set(exp.glob("*.gcode")) if exp.exists() else set()
q0 = urllib.parse.urlencode({"filename": "sem_copia.stl", "process": PROC, "filament": FIL, "salvar": 0})
r0 = json.loads(req(f"/slice?{q0}", b"{}" + model.read_bytes(), {"X-Overrides-Length": "2"}))
after = set(exp.glob("*.gcode")) if exp.exists() else set()
check("salvar=0: fatia e não copia para Downloads", r0.get("ok") and "salvo_em" not in r0 and after == before,
      {k: r0.get(k) for k in ("ok", "salvo_em", "arquivo")})
q1 = urllib.parse.urlencode({"filename": "com_copia.stl", "process": PROC, "filament": FIL})
r1 = json.loads(req(f"/slice?{q1}", b"{}" + model.read_bytes(), {"X-Overrides-Length": "2"}))
check("sem salvar=0 (apps antigos): continua copiando", r1.get("ok") and pathlib.Path(r1.get("salvo_em", "/x")).exists(), r1.get("salvo_em"))

# 4. erros claros
e = jpost("/preset/export", {"tipo": "process", "nome": "x", "herda": PROC, "valores": {"wall_loops": "abc"}})
check("valor inválido ao exportar: erro claro", not e.get("ok") and "Voltas" in e.get("erro", ""), e)
e = json.loads(req("/preset/import?filename=x.json", b"nao e json"))
check("arquivo que não é predefinição: erro claro", not e.get("ok"), e)

print("FALHAS:", falhas)
sys.exit(1 if falhas else 0)
