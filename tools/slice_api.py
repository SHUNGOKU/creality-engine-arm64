#!/usr/bin/env python3
"""API local de fatiamento (Orca/Creality --cli) para rodar no Termux + Ubuntu.

So usa a biblioteca padrao do Python. Escuta apenas em 127.0.0.1 (so o proprio celular acessa)
e exige um token em todas as rotas de dados.

Iniciar:
    python3 slice_api.py --engine ~/squashfs-root/AppRun --resources ~/orca-res

Rotas:
    GET  /                 pagina simples para fatiar pelo navegador do celular
    GET  /health           status (sem token)
    GET  /profiles         perfis de processo e filamento da Ender-3 V3 SE
    POST /slice?filename=peca.stl&process=...&filament=...&arrange=1&orient=0
                           corpo = bytes do arquivo (STL, 3MF, OBJ, STEP)
    GET  /gcode/<job>      baixa o G-code gerado
Token: cabecalho "X-Token: <token>" ou parametro ?token=<token>.
"""
import argparse, html, json, os, pathlib, re, secrets, shutil, subprocess, sys, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from flatten_profile import index, resolve  # noqa: E402
import settings_schema as schema  # noqa: E402

API_VERSION = 3

# Operacoes de preparo testadas no Orca 2.5.1 CLI (ARM64). Aplicadas na ordem pedida.
PREP_OPS = {
    "rotate_x": ("--rotate-x", float), "rotate_y": ("--rotate-y", float), "rotate_z": ("--rotate", float),
    "scale": ("--scale", float), "lay_flat": ("--ground-largest-face", None),
    "orient": ("--orient", None), "repair": ("--repair", None),
}


def read_stl_triangles(path):
    """Triangulos (9 floats) de um STL binario ou ASCII."""
    import struct
    data = pathlib.Path(path).read_bytes()
    if data[:5] == b"solid" and b"facet" in data[:1000]:
        vs = [tuple(map(float, l.split()[1:4])) for l in data.decode(errors="ignore").splitlines()
              if l.strip().startswith("vertex")]
        return [vs[i] + vs[i + 1] + vs[i + 2] for i in range(0, len(vs) - 2, 3)]
    n = struct.unpack("<I", data[80:84])[0]
    return [struct.unpack("<9f", data[84 + i * 50 + 12:84 + i * 50 + 48]) for i in range(n)]


def write_stl(tris, path):
    import struct
    with open(path, "wb") as fh:
        fh.write(b"Fatiador".ljust(80, b"\0"))
        fh.write(struct.pack("<I", len(tris)))
        for t in tris:
            fh.write(struct.pack("<3f", 0, 0, 0)); fh.write(struct.pack("<9f", *t)); fh.write(b"\0\0")
    xs, ys, zs = [t[0::3] for t in tris], [t[1::3] for t in tris], [t[2::3] for t in tris]
    flat = lambda a: [v for row in a for v in row]
    fx, fy, fz = flat(xs), flat(ys), flat(zs)
    return [round(max(fx) - min(fx), 2), round(max(fy) - min(fy), 2), round(max(fz) - min(fz), 2)] if tris else [0, 0, 0]

MACHINE = "Creality Ender-3 V3 SE 0.4 nozzle"
ALLOWED_EXT = {".stl", ".3mf", ".obj", ".step", ".stp"}
MAX_UPLOAD = 300 * 1024 * 1024
KEEP_JOBS = 20
STAT_KEYS = {
    "total layer number": "camadas",
    "estimated printing time (normal mode)": "tempo_impressao",
    "filament used [g]": "filamento_g",
    "filament used [mm]": "filamento_mm",
}


class Engine:
    def __init__(self, exe, resources, workdir, export_dir):
        self.exe = pathlib.Path(exe).expanduser().resolve()
        self.vendor = self._find_vendor(pathlib.Path(resources).expanduser().resolve())
        self.idx = index(self.vendor)
        self.workdir = pathlib.Path(workdir).expanduser()
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.export_dir = pathlib.Path(export_dir).expanduser() if export_dir else None
        self.lock = threading.Lock()
        self.processes = self._compatible("process")
        self.filaments = self._compatible("filament")
        if not self.exe.exists():
            raise SystemExit(f"motor nao encontrado: {self.exe}")
        if ("machine", MACHINE) not in self.idx:
            raise SystemExit(f"perfil de maquina nao encontrado: {MACHINE}")

    @staticmethod
    def _find_vendor(res):
        for cand in [res / "profiles" / "Creality", res / "Creality", *sorted(res.rglob("Creality"))]:
            if (cand / "machine").is_dir() and (cand / "process").is_dir():
                return cand
        raise SystemExit(f"pasta de perfis Creality nao encontrada em {res}")

    def _compatible(self, kind):
        out = []
        for (k, name), data in self.idx.items():
            if k != kind or str(data.get("instantiation", "true")).lower() != "true":
                continue
            compat = resolve(self.idx, kind, name).get("compatible_printers") or []
            if MACHINE in compat:  # so perfis feitos para o bico 0.4 da V3 SE
                out.append(name)
        return sorted(out)

    def default(self, kind):
        prefs = {"process": [["0.20mm", "Standard"], ["0.20mm"]],
                 "filament": [["CR-PLA"], ["Generic PLA @"], ["PLA"]]}[kind]
        names = self.processes if kind == "process" else self.filaments
        for words in prefs:
            for n in names:
                if all(w.lower() in n.lower() for w in words):
                    return n
        return names[0] if names else None

    def _flat(self, kind, name):
        d = resolve(self.idx, kind, name)
        d.update({"inherits": "", "from": "User", "name": name})
        d.pop("instantiation", None)
        return d

    @staticmethod
    def _write(d, out):
        out.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")

    def settings(self, process=None, filament=None, level="basico"):
        process = process if process in self.processes else self.default("process")
        filament = filament if filament in self.filaments else self.default("filament")
        d = schema.describe(self._flat("process", process), self._flat("filament", filament), level)
        d.update(processo=process, filamento=filament)
        return d

    def _cleanup(self):
        jobs = sorted((p for p in self.workdir.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
        for p in jobs[:-KEEP_JOBS]:
            shutil.rmtree(p, ignore_errors=True)

    def slice(self, data, filename, process=None, filament=None, arrange=None, orient=0, overrides=None):
        ext = pathlib.Path(filename).suffix.lower()
        if ext not in ALLOWED_EXT:
            raise ValueError(f"formato nao suportado: {ext or '(sem extensao)'}; use {', '.join(sorted(ALLOWED_EXT))}")
        process = process or self.default("process")
        filament = filament or self.default("filament")
        if process not in self.processes:
            raise ValueError(f"perfil de processo desconhecido: {process}")
        if filament not in self.filaments:
            raise ValueError(f"perfil de filamento desconhecido: {filament}")
        if arrange is None:
            arrange = 0 if ext == ".3mf" else 1  # 3MF mantem a posicao das pecas; STL vai para o centro

        job = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        jd = self.workdir / job
        (jd / "cfg").mkdir(parents=True)
        safe = re.sub(r"[^\w.\- ]", "_", pathlib.Path(filename).name)[:100] or f"modelo{ext}"
        model = jd / safe
        model.write_bytes(data)
        proc_cfg, fil_cfg = self._flat("process", process), self._flat("filament", filament)
        applied = {}
        for key, value in (overrides or {}).items():
            field = schema.BY_KEY.get(key)
            if field is None:
                raise ValueError(f"parâmetro não permitido: {key}")
            target = fil_cfg if field["target"] == "filament" else proc_cfg
            target[key] = schema.to_profile_value(field, value, target.get(key))
            applied[key] = target[key]
        self._write(self._flat("machine", MACHINE), jd / "cfg" / "machine.json")
        self._write(proc_cfg, jd / "cfg" / "process.json")
        self._write(fil_cfg, jd / "cfg" / "filament.json")
        out = jd / "out"
        out.mkdir()
        cmd = [str(self.exe), "--slice", "0", "--arrange", str(int(arrange)), "--orient", str(int(orient)),
               "--ensure-on-bed",
               "--load-settings", f"{jd/'cfg'/'machine.json'};{jd/'cfg'/'process.json'}",
               "--load-filaments", str(jd / "cfg" / "filament.json"),
               "--outputdir", str(out), str(model)]
        if shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a"] + cmd

        with self.lock:  # um fatiamento por vez
            t0 = time.time()
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
                rc, log = r.returncode, r.stdout + r.stderr
            except subprocess.TimeoutExpired as e:
                rc, log = -1, f"tempo esgotado (15 min)\n{e.stdout or ''}{e.stderr or ''}"
            secs = round(time.time() - t0, 1)
        (jd / "log.txt").write_text(log)

        result = {"ok": False, "job": job, "segundos": secs, "codigo_saida": rc,
                  "maquina": MACHINE, "processo": process, "filamento": filament, "ajustes": applied}
        rj = out / "result.json"
        if rj.exists():
            try:
                result["resultado_motor"] = json.loads(rj.read_text())
            except Exception:
                pass
        gcodes = sorted(out.glob("*.gcode"))
        if not gcodes:
            result["erro"] = "o motor nao gerou G-code"
            result["log"] = "\n".join(log.splitlines()[-30:])
            self._cleanup()
            return result

        gname = pathlib.Path(safe).stem + ".gcode"
        final = jd / gname
        if len(gcodes) == 1:
            gcodes[0].rename(final)
        else:  # varias placas: mantem todas, devolve a primeira
            for i, g in enumerate(gcodes, 1):
                g.rename(jd / f"{pathlib.Path(safe).stem}_placa{i}.gcode")
            final = jd / f"{pathlib.Path(safe).stem}_placa1.gcode"
        stats = {}
        with final.open(errors="ignore") as fh:
            for line in fh:
                if line.startswith(";"):
                    for key, label in STAT_KEYS.items():
                        if key in line and label not in stats:
                            stats[label] = line.split("=", 1)[-1].split(":", 1)[-1].strip()
        result.update(ok=True, estatisticas=stats, arquivo=final.name,
                      tamanho_kb=final.stat().st_size // 1024, gcode_url=f"/gcode/{job}")
        if self.export_dir and self.export_dir.parent.exists():
            try:
                self.export_dir.mkdir(parents=True, exist_ok=True)
                dest = self.export_dir / final.name
                shutil.copyfile(final, dest)
                result["salvo_em"] = str(dest)
            except OSError as e:
                result["aviso_exportacao"] = str(e)
        self._cleanup()
        return result

    def prepare(self, data, filename, ops):
        """Aplica giros/escala/deitar/orientar/reparar no motor e devolve um STL unico (posicao da mesa)."""
        ext = pathlib.Path(filename).suffix.lower()
        if ext not in ALLOWED_EXT:
            raise ValueError(f"formato nao suportado: {ext or '(sem extensao)'}")
        if not isinstance(ops, list) or len(ops) > 20:
            raise ValueError("ops deve ser uma lista (no maximo 20 operacoes)")
        args = []
        for op in ops:
            name = op.get("op") if isinstance(op, dict) else None
            if name not in PREP_OPS:
                raise ValueError(f"operacao desconhecida: {name}")
            flag, kind = PREP_OPS[name]
            if name == "orient":
                args += [flag, "1"]
            elif kind is None:
                args.append(flag)
            else:
                v = float(op.get("value"))
                if name == "scale" and not 0.01 <= v <= 100:
                    raise ValueError("escala deve ficar entre 1% e 10000%")
                if name != "scale" and not -360 <= v <= 360:
                    raise ValueError("angulo deve ficar entre -360 e 360")
                args += [flag, f"{v:g}"]
        job = "prep-" + time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        jd = self.workdir / job
        jd.mkdir(parents=True)
        safe = re.sub(r"[^\w.\- ]", "_", pathlib.Path(filename).name)[:100] or f"modelo{ext}"
        model = jd / safe
        model.write_bytes(data)
        out = jd / "out"
        out.mkdir()
        cmd = [str(self.exe)] + args + ["--ensure-on-bed", "--export-stl", "--outputdir", str(out), str(model)]
        if shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a"] + cmd
        with self.lock:
            t0 = time.time()
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
                rc, log = r.returncode, r.stdout + r.stderr
            except subprocess.TimeoutExpired:
                rc, log = -1, "tempo esgotado (3 min)"
            secs = round(time.time() - t0, 1)
        stls = sorted((out / "stl").glob("*.stl")) if (out / "stl").is_dir() else []
        if rc != 0 or not stls:
            self._cleanup()
            raise RuntimeError("o motor nao conseguiu preparar o modelo\n" + "\n".join(log.splitlines()[-20:]))
        tris = [t for f in stls for t in read_stl_triangles(f)]
        result = jd / (pathlib.Path(safe).stem + ".stl")
        size = write_stl(tris, result)
        self._cleanup()
        return {"job": job, "arquivo": result.name, "tamanho_mm": size, "triangulos": len(tris),
                "objetos": len(stls), "segundos": secs}

    def prepared_path(self, job):
        if not re.fullmatch(r"prep-[\w\-]+", job):
            return None
        files = sorted((self.workdir / job).glob("*.stl"))
        files = [f for f in files if f.parent == self.workdir / job]
        return files[0] if files else None

    def gcode_path(self, job):
        if not re.fullmatch(r"[\w\-]+", job):
            return None
        jd = self.workdir / job
        files = sorted(jd.glob("*.gcode")) if jd.is_dir() else []
        return files[0] if files else None


PAGE = """<!doctype html><html lang="pt-br"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Fatiador local</title>
<style>body{font-family:sans-serif;max-width:560px;margin:16px auto;padding:0 12px;background:#111;color:#eee}
label{display:block;margin-top:12px;font-size:14px;color:#aaa}select,input,button{width:100%;padding:10px;margin-top:4px;
font-size:16px;border-radius:8px;border:1px solid #444;background:#1d1d1d;color:#eee}button{background:#2d6cdf;border:0;margin-top:18px}
pre{white-space:pre-wrap;background:#1d1d1d;padding:10px;border-radius:8px;font-size:13px}a{color:#7fb0ff}</style>
<h2>Fatiador local &middot; Ender-3 V3 SE</h2>
<label>Token<input id="tok" type="password" placeholder="cole o token mostrado no Termux"></label>
<label>Modelo (STL, 3MF, OBJ, STEP)<input id="file" type="file" accept=".stl,.3mf,.obj,.step,.stp"></label>
<label>Qualidade<select id="proc">__PROC__</select></label>
<label>Filamento<select id="fil">__FIL__</select></label>
<button id="go">Fatiar</button><pre id="out">Pronto.</pre>
<script>
const $=id=>document.getElementById(id);
try{$("tok").value=localStorage.getItem("tok")||""}catch(e){}
$("go").onclick=async()=>{
 const f=$("file").files[0]; if(!f){$("out").textContent="Escolha um arquivo primeiro.";return}
 const tok=$("tok").value.trim(); if(!tok){$("out").textContent="Cole o token primeiro.";return}
 try{localStorage.setItem("tok",tok)}catch(e){}
 $("out").textContent="Fatiando "+f.name+"...";
 const q=new URLSearchParams({filename:f.name,process:$("proc").value,filament:$("fil").value});
 try{
  const r=await fetch("/slice?"+q,{method:"POST",headers:{"X-Token":tok},body:f});
  const j=await r.json();
  if(!j.ok){$("out").textContent="Erro: "+(j.erro||r.status)+"\\n"+(j.log||"");return}
  const s=j.estatisticas||{};
  $("out").innerHTML="Pronto em "+j.segundos+" s<br>Camadas: "+(s.camadas||"?")+"<br>Tempo de impressao: "+(s.tempo_impressao||"?")
   +"<br>Filamento: "+(s.filamento_g||"?")+" g<br>"+(j.salvo_em?"Salvo em: "+j.salvo_em+"<br>":"")
   +'<a href="'+j.gcode_url+"?token="+encodeURIComponent(tok)+'" download>Baixar G-code</a>';
 }catch(e){$("out").textContent="Falha: "+e}
};
</script></html>"""


def make_handler(engine, token):
    class H(BaseHTTPRequestHandler):
        server_version = "FatiadorLocal/1.0"

        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

        def _json(self, code, obj):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authed(self, q):
            given = self.headers.get("X-Token") or (q.get("token") or [""])[0]
            return secrets.compare_digest(given, token)

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/health":
                return self._json(200, {"ok": True, "motor": str(engine.exe), "maquina": MACHINE, "versao_api": API_VERSION})
            if u.path == "/":
                def opts(names, sel):
                    return "".join(f'<option{" selected" if n == sel else ""}>{html.escape(n)}</option>' for n in names)
                page = PAGE.replace("__PROC__", opts(engine.processes, engine.default("process")))
                page = page.replace("__FIL__", opts(engine.filaments, engine.default("filament"))).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                return self.wfile.write(page)
            if not self._authed(q):
                return self._json(401, {"ok": False, "erro": "token invalido"})
            if u.path == "/profiles":
                return self._json(200, {"maquina": MACHINE, "processos": engine.processes,
                                        "filamentos": engine.filaments,
                                        "padrao": {"processo": engine.default("process"),
                                                   "filamento": engine.default("filament")}})
            if u.path == "/settings":
                g = lambda k: (q.get(k) or [None])[0]
                return self._json(200, engine.settings(g("process"), g("filament"), g("level") or "basico"))
            m = re.fullmatch(r"/prepared/([\w\-]+)", u.path)
            if m:
                p = engine.prepared_path(m.group(1))
                if not p:
                    return self._json(404, {"ok": False, "erro": "modelo preparado nao encontrado"})
                self.send_response(200)
                self.send_header("Content-Type", "model/stl")
                self.send_header("Content-Length", str(p.stat().st_size))
                self.end_headers()
                with p.open("rb") as fh:
                    shutil.copyfileobj(fh, self.wfile)
                return
            m = re.fullmatch(r"/gcode/([\w\-]+)", u.path)
            if m:
                p = engine.gcode_path(m.group(1))
                if not p:
                    return self._json(404, {"ok": False, "erro": "job nao encontrado"})
                self.send_response(200)
                self.send_header("Content-Type", "text/x-gcode")
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(p.name)}")
                self.send_header("Content-Length", str(p.stat().st_size))
                self.end_headers()
                with p.open("rb") as fh:
                    shutil.copyfileobj(fh, self.wfile)
                return
            return self._json(404, {"ok": False, "erro": "rota desconhecida"})

        def do_POST(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if not self._authed(q):
                return self._json(401, {"ok": False, "erro": "token invalido"})
            if u.path not in ("/slice", "/prepare"):
                return self._json(404, {"ok": False, "erro": "rota desconhecida"})
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = 0
            if n <= 0 or n > MAX_UPLOAD:
                return self._json(400, {"ok": False, "erro": f"arquivo vazio ou maior que {MAX_UPLOAD // 2**20} MB"})
            data = self.rfile.read(n)
            g = lambda k: (q.get(k) or [None])[0]
            if u.path == "/prepare":
                try:
                    ops = json.loads(g("ops") or "[]")
                    res = engine.prepare(data, g("filename") or "modelo.stl", ops)
                except json.JSONDecodeError:
                    return self._json(400, {"ok": False, "erro": "ops com JSON invalido"})
                except ValueError as e:
                    return self._json(400, {"ok": False, "erro": str(e)})
                except RuntimeError as e:
                    msg = str(e).split("\n", 1)
                    return self._json(500, {"ok": False, "erro": msg[0], "log": msg[1] if len(msg) > 1 else ""})
                res.update(ok=True, url=f"/prepared/{res['job']}")
                return self._json(200, res)
            try:
                ov = json.loads(g("overrides")) if g("overrides") else {}
                if not isinstance(ov, dict):
                    raise ValueError("overrides deve ser um objeto JSON")
                res = engine.slice(data, g("filename") or "modelo.stl", g("process"), g("filament"),
                                   None if g("arrange") is None else int(g("arrange")), int(g("orient") or 0), ov)
            except json.JSONDecodeError:
                return self._json(400, {"ok": False, "erro": "overrides com JSON inválido"})
            except ValueError as e:
                return self._json(400, {"ok": False, "erro": str(e)})
            return self._json(200 if res["ok"] else 500, res)

    return H


def load_token(path):
    path = pathlib.Path(path).expanduser()
    if path.exists():
        return path.read_text().strip()
    tok = secrets.token_urlsafe(18)
    path.write_text(tok)
    path.chmod(0o600)
    return tok


def main():
    ap = argparse.ArgumentParser(description="API local de fatiamento")
    ap.add_argument("--engine", default="~/squashfs-root/AppRun")
    ap.add_argument("--resources", default="~/orca-res")
    ap.add_argument("--workdir", default="~/fatiador-jobs")
    ap.add_argument("--export-dir", default="/root/Download/Fatiador",
                    help="copia cada G-code para ca (pasta Downloads do celular, se montada)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token-file", default="~/.fatiador_token")
    a = ap.parse_args()
    engine = Engine(a.engine, a.resources, a.workdir, a.export_dir)
    token = load_token(a.token_file)
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(engine, token))
    print(f"Fatiador local no ar: http://{a.host}:{a.port}")
    print(f"Token: {token}")
    print(f"Perfis: {len(engine.processes)} processos, {len(engine.filaments)} filamentos ({engine.vendor})")
    print("Ctrl+C para parar.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
