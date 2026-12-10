#!/usr/bin/env python3
"""Fatia um modelo com os perfis oficiais da Ender-3 V3 SE usando o modo --cli (Orca/Creality).

Uso: quickslice.py <executavel> <pasta resources> <modelo.stl> [pasta_saida]
Ex.: python3 quickslice.py ~/squashfs-root/AppRun ~/squashfs-root/resources cubo.stl saida
"""
import json, pathlib, shutil, subprocess, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from flatten_profile import index, resolve  # noqa: E402

MACHINE = "Creality Ender-3 V3 SE 0.4 nozzle"

def pick(idx, kind, want):
    names = [n for (k, n), d in idx.items() if k == kind and str(d.get("instantiation", "true")).lower() == "true"]
    compat = [n for n in names if MACHINE in (idx[(kind, n)].get("compatible_printers") or []) or "V3 SE" in n or "V3SE" in n]
    for words in want:
        for n in compat:
            if all(w.lower() in n.lower() for w in words):
                return n
    raise SystemExit(f"nenhum perfil {kind} encontrado para {MACHINE}; candidatos: {compat[:15]}")

def find_vendor(res):
    for cand in [res / "profiles" / "Creality", *sorted(res.parent.rglob("Creality"))]:
        if (cand / "machine").is_dir() and (cand / "process").is_dir():
            return cand
    raise SystemExit(f"pasta de perfis Creality nao encontrada dentro de {res.parent}")

def flat(idx, kind, name, out):
    d = resolve(idx, kind, name)
    d.update({"inherits": "", "from": "User", "name": name})
    d.pop("instantiation", None)
    out.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")

def main():
    exe, res, stl = map(lambda p: pathlib.Path(p).expanduser().resolve(), sys.argv[1:4])
    out = pathlib.Path(sys.argv[4] if len(sys.argv) > 4 else "saida").resolve()
    out.mkdir(parents=True, exist_ok=True)
    vendor = find_vendor(res)
    print(f"perfis  : {vendor}")
    idx = index(vendor)
    proc = pick(idx, "process", [["0.20mm", "Standard"], ["0.20mm"]])
    fil = pick(idx, "filament", [["CR-PLA"], ["Generic PLA @"], ["PLA"]])
    print(f"maquina : {MACHINE}\nprocesso: {proc}\nfilamento: {fil}")
    cfg = out / "cfg"; cfg.mkdir(exist_ok=True)
    flat(idx, "machine", MACHINE, cfg / "machine.json")
    flat(idx, "process", proc, cfg / "process.json")
    flat(idx, "filament", fil, cfg / "filament.json")
    cmd = [str(exe), "--debug", "2", "--slice", "0",
           "--load-settings", f"{cfg/'machine.json'};{cfg/'process.json'}",
           "--load-filaments", str(cfg / "filament.json"),
           "--outputdir", str(out), str(stl)]
    if shutil.which("xvfb-run"):
        cmd = ["xvfb-run", "-a"] + cmd
    print("rodando:", " ".join(cmd[:4]), "...")
    t = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True)
    (out / "log.txt").write_text(r.stdout + r.stderr)
    print(f"codigo de saida: {r.returncode}  tempo: {time.time()-t:.1f}s")
    gc = sorted(out.glob("*.gcode"))
    if not gc:
        print("SEM G-code. Ultimas linhas do log:")
        print("\n".join((r.stdout + r.stderr).splitlines()[-25:]))
        sys.exit(1)
    g = gc[0]; text = g.read_text(errors="ignore").splitlines()
    print(f"G-code: {g} ({g.stat().st_size//1024} KB, {len(text)} linhas)")
    for line in text:
        if any(k in line for k in ("estimated printing time", "filament used [g]", "total layer number", "filament used [mm]")):
            print("  " + line.strip())

if __name__ == "__main__":
    main()
