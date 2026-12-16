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
    POST /inspect?filename  corpo = modelo -> erros da malha, contados pelo proprio Orca (--info)
    GET  /schema?level=simples|avancado   todas as opcoes da tela do Orca (abas, paginas, grupos)
    POST /state?process&filament  corpo = {"overrides": {...}}  valores atuais + escondidas/cinza
    POST /calib/temp  corpo = {"inicio":230,"fim":190,"process","filament","overrides"} -> job (torre de temperatura)
    POST /export3mf?filename=x.stl&process=&filament=  (como /slice) -> projeto 3MF do Orca; GET /project/<job>
    POST /preset/export    corpo = {"tipo","nome","herda","valores"} -> JSON de predefinicao do usuario do Orca
    POST /preset/import?filename=x.json  corpo = .json/.zip/.orca_filament -> valores para o app
    salvar=0 em /slice e /jobs/slice (ou "salvar": false em /calib/temp): nao copia o G-code para a pasta de exportacao.
    Ajustes no fatiamento: ?overrides=<json> ou, sem limite de tamanho, cabecalho X-Overrides-Length: N
    e os N primeiros bytes do corpo com o JSON (o modelo vem logo depois).
Token: cabecalho "X-Token: <token>" ou parametro ?token=<token>.
"""
import argparse, html, json, os, pathlib, re, secrets, select, shutil, signal, subprocess, sys, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from flatten_profile import index, resolve  # noqa: E402
import settings_schema as schema  # noqa: E402
import mesh_ops  # noqa: E402
import orca_options  # noqa: E402
import presets  # noqa: E402
import calib  # noqa: E402

API_VERSION = 13

# Operacoes de preparo testadas no Orca 2.5.1 CLI (ARM64). Aplicadas na ordem pedida.
PREP_OPS = {
    "rotate_x": ("--rotate-x", float), "rotate_y": ("--rotate-y", float), "rotate_z": ("--rotate", float),
    "scale": ("--scale", float), "lay_flat": ("--ground-largest-face", None),
    "orient": ("--orient", None), "repair": ("--repair", None),
}
# Feitas aqui, direto nos triangulos (a linha de comando do Orca so tem escala uniforme e nao espelha):
# scale_xyz = [sx, sy, sz] (a tela do Orca faz isso com o cadeado aberto); mirror = "x" | "y" | "z".
PY_OPS = {"scale_xyz", "mirror", "cut", "split"}
MAX_PARTS = 60


def transform_tris(tris, ops):
    """Compatibilidade: agora em mesh_ops.transform."""
    return mesh_ops.transform(tris, ops)


# temperatura da mesa de cada tipo de placa (campos do perfil de filamento do Orca)
BED_TEMP_KEY = {"Cool Plate": "cool_plate_temp", "Engineering Plate": "eng_plate_temp", "High Temp Plate": "hot_plate_temp",
                "Textured PEI Plate": "textured_plate_temp", "Textured Cool Plate": "textured_cool_plate_temp",
                "Supertack Plate": "supertack_plate_temp"}


def bed_temp(proc_cfg, fil_cfg):
    bed = proc_cfg.get("curr_bed_type") or orca_options.opcoes().get("curr_bed_type", {}).get("padrao", "Cool Plate")
    key = BED_TEMP_KEY.get(bed, "hot_plate_temp")
    v = fil_cfg.get(key, fil_cfg.get("hot_plate_temp"))
    v = v[0] if isinstance(v, list) else v
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- mensagens do motor em portugues
_MSGS, _MSG_PATTERNS = None, None


def translate(text):
    """Traduz um aviso do Orca (que sai em ingles na linha de comando) com a traducao pt_BR oficial dele.
    Linha por linha; mensagens com %1%, %2% sao casadas por padrao e os valores sao recolocados."""
    global _MSGS, _MSG_PATTERNS
    if _MSGS is None:
        f = pathlib.Path(__file__).resolve().parent / "orca_msgs.json"
        _MSGS = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        _MSG_PATTERNS = []
        for en, pt in _MSGS.items():
            if re.search(r"%\d%|%s|%d", en):
                pat = re.escape(en)
                for ph in re.findall(r"%\d%|%s|%d", en):
                    pat = pat.replace(re.escape(ph), "(.+?)", 1)
                _MSG_PATTERNS.append((re.compile("^" + pat + "$"), en, pt))
    out = []
    for line in text.split("\n"):
        s = line.strip()
        if not s:
            continue
        if s in _MSGS:
            out.append(_MSGS[s]); continue
        for rx, en, pt in _MSG_PATTERNS:
            m = rx.match(s)
            if m:
                phs = re.findall(r"%\d%|%s|%d", en)
                vals = dict(zip(phs, m.groups()))
                res = pt
                for ph, v in vals.items():
                    res = res.replace(ph, v)
                for k, v in enumerate(m.groups(), 1):  # %1% na traducao mesmo se o ingles usava %s
                    res = res.replace(f"%{k}%", v)
                out.append(res); break
        else:
            out.append(s)
    return "\n".join(out)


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


def write_size(tris):
    if not tris:
        return [0, 0, 0]
    (x0, y0, z0), (x1, y1, z1) = mesh_ops.bbox(tris)
    return [round(x1 - x0, 2), round(y1 - y0, 2), round(z1 - z0, 2)]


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
        self.resources = pathlib.Path(resources).expanduser().resolve()
        self.vendor = self._find_vendor(pathlib.Path(resources).expanduser().resolve())
        self.idx = index(self.vendor)
        self.workdir = pathlib.Path(workdir).expanduser()
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.export_dir = pathlib.Path(export_dir).expanduser() if export_dir else None
        self.lock = threading.Lock()
        self.jobs = {}
        self.jobs_lock = threading.Lock()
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

    def resolved(self, kind, name):
        return dict(resolve(self.idx, kind, name))

    def parent_for(self, kind, inherits, hint=None):
        """Predefinicao do sistema (da V3 SE 0.4) que serve de base para uma predefinicao do usuario."""
        if kind == "machine":
            return MACHINE
        names = self.processes if kind == "process" else self.filaments
        if inherits in names:
            return inherits
        hint = hint or {}
        first = lambda v: (v[0] if isinstance(v, list) and v else v)
        if kind == "process":
            try:
                lh = float(first(hint.get("layer_height")))
                return min(names, key=lambda n: abs(float(first(self.resolved("process", n).get("layer_height", 0.2)) or 0.2) - lh))
            except (TypeError, ValueError):
                return self.default("process")
        ftype = str(first(hint.get("filament_type")) or "").strip().upper()
        if ftype:
            same = [n for n in names if str(first(self.resolved("filament", n).get("filament_type")) or "").upper() == ftype]
            if same:
                gen = [n for n in same if n.lower().startswith("generic ")]
                return sorted(gen or same, key=len)[0]
        return self.default("filament")

    @staticmethod
    def _write(d, out):
        out.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")

    def settings(self, process=None, filament=None, level="basico"):
        process = process if process in self.processes else self.default("process")
        filament = filament if filament in self.filaments else self.default("filament")
        d = schema.describe(self._flat("process", process), self._flat("filament", filament), level)
        d.update(processo=process, filamento=filament)
        return d

    def configs(self, process=None, filament=None):
        process = process if process in self.processes else self.default("process")
        filament = filament if filament in self.filaments else self.default("filament")
        return process, filament, {"machine": self._flat("machine", MACHINE),
                                   "process": self._flat("process", process),
                                   "filament": self._flat("filament", filament)}

    def state(self, process=None, filament=None, overrides=None):
        process, filament, cfgs = self.configs(process, filament)
        perfil = orca_options.merged(cfgs)
        erros = {}
        for key, value in (overrides or {}).items():
            try:
                orca_options.apply(cfgs, {key: value})
            except ValueError as e:
                erros[key] = str(e)
        st = orca_options.state(cfgs)
        st.update(processo=process, filamento=filament, perfil=perfil, erros=erros)
        return st

    def _cleanup(self):
        jobs = sorted((p for p in self.workdir.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
        for p in jobs[:-KEEP_JOBS]:
            shutil.rmtree(p, ignore_errors=True)

    def slice(self, data, filename, process=None, filament=None, arrange=None, orient=0, overrides=None, names=None):
        """Fatiamento sincrono (rota /slice, mantida por compatibilidade)."""
        meta = self._setup_slice(data, filename, process, filament, arrange, orient, overrides, names)
        with self.lock:  # um fatiamento por vez
            t0 = time.time()
            try:
                r = subprocess.run(meta["cmd"], capture_output=True, text=True, timeout=900)
                rc, log = r.returncode, r.stdout + r.stderr
            except subprocess.TimeoutExpired as e:
                rc, log = -1, f"tempo esgotado (15 min)\n{e.stdout or ''}{e.stderr or ''}"
            secs = round(time.time() - t0, 1)
        return self._finish_slice(meta, rc, log, secs)

    def export_project(self, data, filename, process=None, filament=None, overrides=None, names=None):
        """Projeto 3MF do Orca (modelo + predefinicoes), sem fatiar: abre no Orca de PC com as mesmas configuracoes.
        O proprio Orca grava o arquivo (--export-3mf). A cena do app ja vem posicionada: arrange 0."""
        meta = self._setup_slice(data, filename, process, filament, 0, 0, overrides, names)
        cmd = list(meta["cmd"])
        i = cmd.index("--slice"); del cmd[i:i + 2]
        cmd[-1:-1] = ["--export-3mf", "projeto.3mf"]
        with self.lock:
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
                rc, log = r.returncode, r.stdout + r.stderr
            except subprocess.TimeoutExpired as e:
                rc, log = -1, f"tempo esgotado\n{e.stdout or ''}{e.stderr or ''}"
        out = meta["out"] / "projeto.3mf"
        (meta["jd"] / "log.txt").write_text(log)
        if not out.exists():
            raise RuntimeError(f"o motor nao gerou o 3MF (saida {rc})\n{log[-3000:]}")
        return {"job": meta["job"], "tamanho_kb": out.stat().st_size // 1024, "ajustes": meta["applied"]}

    def project_path(self, job):
        p = self.workdir / job / "out" / "projeto.3mf"
        return p if re.fullmatch(r"[\w\-]+", job) and p.exists() else None

    # ---------------- fatiamento em segundo plano, com progresso real do Orca (--pipe) ----------------
    def start_job(self, data, filename, process=None, filament=None, arrange=None, orient=0, overrides=None, names=None):
        meta = self._setup_slice(data, filename, process, filament, arrange, orient, overrides, names)
        job = meta["job"]
        st = {"estado": "na_fila", "progresso": 0, "mensagem": "Na fila", "proc": None, "cancelado": False, "resultado": None}
        with self.jobs_lock:
            self.jobs[job] = st
            # guarda so os ultimos 20 estados
            for old in list(self.jobs)[:-20]:
                if self.jobs[old]["estado"] in ("pronto", "erro", "cancelado"):
                    del self.jobs[old]
        threading.Thread(target=self._run_job, args=(meta, st), daemon=True).start()
        return job

    def _run_job(self, meta, st):
        jd = meta["jd"]
        fifo = jd / "progresso.pipe"
        fd = None
        try:
            os.mkfifo(fifo)
            fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)  # RDWR: nunca da EOF enquanto o Orca abre e fecha
        except OSError:
            fd = None
        cmd = list(meta["cmd"])
        if fd is not None:
            cmd[-1:-1] = ["--pipe", str(fifo)]
        with self.lock:
            if st["cancelado"]:
                st.update(estado="cancelado", mensagem="Cancelado")
                return
            st.update(estado="fatiando", mensagem="Iniciando o motor")
            t0 = time.time()
            logf = open(jd / "log.txt", "w")
            try:
                proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
            except OSError as e:
                logf.close()
                st.update(estado="erro", mensagem=f"nao consegui iniciar o motor: {e}")
                return
            st["proc"] = proc
            buf = b""
            while proc.poll() is None:
                if time.time() - t0 > 900:
                    self._kill(proc)
                    break
                if fd is not None:
                    r, _, _ = select.select([fd], [], [], 0.25)
                    if r:
                        try:
                            buf += os.read(fd, 65536)
                        except BlockingIOError:
                            pass
                        *lines, buf = buf.split(b"\n")
                        for line in lines:
                            self._progress(st, line)
                else:
                    time.sleep(0.25)
            rc = proc.returncode if proc.returncode is not None else -1
            secs = round(time.time() - t0, 1)
            logf.close()
        if fd is not None:
            os.close(fd)
        log = (jd / "log.txt").read_text(errors="ignore")
        if st["cancelado"]:
            st.update(estado="cancelado", mensagem="Cancelado", proc=None)
            return
        res = self._finish_slice(meta, rc, log, secs)
        st.update(estado="pronto" if res["ok"] else "erro", progresso=100 if res["ok"] else st["progresso"],
                  mensagem="Pronto" if res["ok"] else res.get("erro", "falha"), resultado=res, proc=None)

    @staticmethod
    def _progress(st, line):
        try:
            j = json.loads(line.decode(errors="ignore"))
        except ValueError:
            return
        pct = j.get("total_percent", j.get("plate_percent"))
        if isinstance(pct, (int, float)) and pct >= 0:
            st["progresso"] = max(st["progresso"], min(int(pct), 99))
        msg = j.get("message") or j.get("warning")
        if msg:
            st["mensagem"] = str(msg)[:120]

    @staticmethod
    def _kill(proc):
        try:
            os.killpg(proc.pid, signal.SIGTERM)  # mata o xvfb-run e o Orca juntos
        except (ProcessLookupError, PermissionError):
            pass

    def job_status(self, job):
        st = self.jobs.get(job)
        if st is None:
            return None
        out = {k: v for k, v in st.items() if k not in ("proc", "resultado", "cancelado")}
        out["job"] = job
        if st["resultado"] is not None:
            out["resultado"] = st["resultado"]
        return out

    def cancel_job(self, job):
        st = self.jobs.get(job)
        if st is None:
            return False
        st["cancelado"] = True
        if st.get("proc") is not None:
            self._kill(st["proc"])
        return True

    def _setup_slice(self, data, filename, process, filament, arrange, orient, overrides, names=None):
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
        mach_cfg = self._flat("machine", MACHINE)
        cfgs = {"process": proc_cfg, "filament": fil_cfg, "machine": mach_cfg}
        applied = {}
        for key, value in (overrides or {}).items():
            if key in orca_options.opcoes():  # qualquer opcao da tela do Orca (Basico, Simples, Avancado)
                applied.update(orca_options.apply(cfgs, {key: value}))
            else:
                field = schema.BY_KEY.get(key)
                if field is None:
                    raise ValueError(f"parâmetro não permitido: {key}")
                target = fil_cfg if field["target"] == "filament" else proc_cfg
                target[key] = schema.to_profile_value(field, value, target.get(key))
                applied[key] = target[key]
        # nome da predefinicao do usuario no G-code (o Orca grava print_settings_id / filament_settings_id)
        for cfg, key, nm in ((proc_cfg, "print_settings_id", (names or {}).get("process")),
                             (fil_cfg, "filament_settings_id", (names or {}).get("filament"))):
            nm = (nm or "").strip()[:120]
            if nm:
                cfg["name"] = nm
                cfg[key] = [nm] if key == "filament_settings_id" else nm
        self._write(mach_cfg, jd / "cfg" / "machine.json")
        self._write(proc_cfg, jd / "cfg" / "process.json")
        self._write(fil_cfg, jd / "cfg" / "filament.json")
        out = jd / "out"
        out.mkdir()
        # --align-to-y-axis=0: sem isso, o "organizar" do Orca gira a peca 90 graus em impressoras i3 (como a V3 SE)
        # para o lado comprido ficar no eixo Y. O Orca de PC so faz isso quando se aperta Organizar; ao abrir um
        # arquivo, a peca fica como esta. Aqui o app mostra a peca como esta, entao o G-code tem que seguir igual.
        cmd = [str(self.exe), "--slice", "0", "--arrange", str(int(arrange)), "--align-to-y-axis=0", "--orient", str(int(orient)),
               "--ensure-on-bed",
               "--load-settings", f"{jd/'cfg'/'machine.json'};{jd/'cfg'/'process.json'}",
               "--load-filaments", str(jd / "cfg" / "filament.json"),
               "--outputdir", str(out), str(model)]
        if shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a"] + cmd
        return {"job": job, "jd": jd, "out": out, "cmd": cmd, "safe": safe, "process": process, "filament": filament,
                "save": (names or {}).get("salvar", True),
                "applied": applied, "temps": {"bico": schema.read_value(schema.BY_KEY["nozzle_temperature"], fil_cfg),
                                              "mesa": bed_temp(proc_cfg, fil_cfg)}}

    def _finish_slice(self, meta, rc, log, secs):
        job, jd, out, safe = meta["job"], meta["jd"], meta["out"], meta["safe"]
        process, filament, applied = meta["process"], meta["filament"], meta["applied"]
        (jd / "log.txt").write_text(log)

        result = {"ok": False, "job": job, "segundos": secs, "codigo_saida": rc, "temperaturas": meta["temps"],
                  "slicer": "OrcaSlicer 2.5.1",
                  "maquina": MACHINE, "processo": process, "filamento": filament, "ajustes": applied}
        rj = out / "result.json"
        if rj.exists():
            try:
                result["resultado_motor"] = json.loads(rj.read_text())
            except Exception:
                pass
        # avisos do fatiamento (os mesmos que a tela do Orca mostra), traduzidos para o portugues do Orca
        avisos, vistos = [], set()
        rm = result.get("resultado_motor") or {}
        textos = [w.get("text", "") for w in rm.get("warnings", []) if isinstance(w, dict) and w.get("class", "").startswith("slicing_warning")]
        textos += [p.get("warning_message", "") for p in rm.get("sliced_plates", []) if isinstance(p, dict)]
        for t in textos:
            if t and t not in vistos:
                vistos.add(t)
                avisos.append({"texto": translate(t), "original": t})
        result["avisos"] = avisos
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
        # copia automatica para Downloads: so se o app pedir (salvar=0 = o usuario salva pelo botao Salvar)
        if meta.get("save", True) and self.export_dir and self.export_dir.parent.exists():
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
        args, py_ops = [], []
        for op in ops:
            name = op.get("op") if isinstance(op, dict) else None
            if name in PY_OPS:
                if name == "scale_xyz":
                    v = op.get("value")
                    if not (isinstance(v, list) and len(v) == 3 and all(isinstance(x, (int, float)) and 0.01 <= x <= 100 for x in v)):
                        raise ValueError("escala por eixo: informe 3 fatores entre 0,01 e 100 (1% a 10000%)")
                    py_ops.append({"op": name, "value": [float(x) for x in v]})
                elif name == "cut":
                    ax, fr, keep = op.get("axis"), op.get("frac"), op.get("keep", "both")
                    if ax not in ("x", "y", "z") or not isinstance(fr, (int, float)) or not 0.001 <= fr <= 0.999 \
                            or keep not in ("both", "lower", "upper"):
                        raise ValueError("corte: informe eixo (x, y ou z), posição entre 0,1% e 99,9% e o que manter")
                    py_ops.append({"op": name, "axis": ax, "frac": float(fr), "keep": keep, "face_down": bool(op.get("face_down"))})
                elif name == "split":
                    py_ops.append({"op": name})
                else:
                    if op.get("value") not in ("x", "y", "z"):
                        raise ValueError("espelhar: eixo deve ser x, y ou z")
                    py_ops.append({"op": name, "value": op["value"]})
                continue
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
        repairing = "--repair" in args
        # no reparo, o log em nivel "info" traz o que o Orca consertou (soldou, fechou furos...)
        logfile = jd / "orca.log"
        cmd = [str(self.exe)] + args + (["--debug", "3", "--logfile", str(logfile)] if repairing else []) + \
            ["--ensure-on-bed", "--export-stl", "--outputdir", str(out), str(model)]
        if shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a"] + cmd
        with self.lock:
            before = self._info(model) if repairing else []
            t0 = time.time()
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
                rc, log = r.returncode, r.stdout + r.stderr
            except subprocess.TimeoutExpired:
                rc, log = -1, "tempo esgotado (3 min)"
            secs = round(time.time() - t0, 1)
        if repairing and logfile.exists():
            log = logfile.read_text(errors="replace") + "\n" + log
        stls = sorted((out / "stl").glob("*.stl")) if (out / "stl").is_dir() else []
        if repairing and (rc != 0 or not stls):
            # o reparo falhou: devolve o motivo do Orca em vez de um erro generico
            rep = parse_repair(log)
            fail = next((x for x in rep if x.get("falhou")), None)
            if fail:
                self._cleanup()
                raise RuntimeError(f"Falha ao reparar o seguinte objeto modelo: {fail['erro']}\n" + "\n".join(log.splitlines()[-20:]))
        if rc != 0 or not stls:
            self._cleanup()
            if "Loading of a model file failed" in log:
                raise RuntimeError("Falha ao carregar um arquivo de modelo.\n" + "\n".join(log.splitlines()[-20:]))
            raise RuntimeError("o motor nao conseguiu preparar o modelo\n" + "\n".join(log.splitlines()[-20:]))
        # cada objeto exportado pelo Orca vira uma parte; corte e divisao podem criar mais partes
        parts = [read_stl_triangles(f) for f in stls]
        try:
            for op in py_ops:
                if op["op"] in ("scale_xyz", "mirror"):
                    parts = [mesh_ops.transform(pt, [op]) for pt in parts]
                elif op["op"] == "cut":
                    new = []
                    for pt in parts:
                        lo, up = mesh_ops.cut(pt, op["axis"], op["frac"], op["keep"])
                        for half, side in ((lo, "lower"), (up, "upper")):
                            if half:
                                new.append(mesh_ops.place_cut_face_down(half, op["axis"], side) if op["face_down"]
                                           else mesh_ops.drop_to_bed(half))
                    parts = new
                elif op["op"] == "split":
                    parts = [mesh_ops.drop_to_bed(c) for pt in parts for c in mesh_ops.split(pt)]
                if len(parts) > MAX_PARTS:
                    raise mesh_ops.MeshError(f"o modelo ficaria com {len(parts)} partes (máximo {MAX_PARTS})")
        except mesh_ops.MeshError as e:
            self._cleanup()
            raise ValueError(str(e))
        tris = [t for pt in parts for t in pt]
        result = jd / (pathlib.Path(safe).stem + ".stl")
        size = write_stl(tris, result)
        part_files = []
        for i, pt in enumerate(parts, 1):
            f = jd / f"parte_{i:02d}.stl"
            write_stl(pt, f)
            part_files.append(f)
        with self.lock:
            infos = self._info(part_files if (py_ops or len(stls) > 1) else stls)
        by_name = {o.get("nome"): o for o in infos}
        malha = [by_name.get(f.name) or by_name.get(stls[0].name) or {} for f in part_files] if infos else []
        self._cleanup()
        partes = [{"indice": i, "url": f"/prepared/{job}/{i}", "tamanho_mm": write_size(pt), "triangulos": len(pt),
                   **({"malha": malha[i - 1]} if malha and malha[i - 1] else {})} for i, pt in enumerate(parts, 1)]
        res = {"job": job, "arquivo": result.name, "tamanho_mm": size, "triangulos": len(tris),
               "objetos": len(stls), "segundos": secs, "malha": [m for m in malha if m], "partes": partes}
        if repairing:
            rep = parse_repair(log)
            ab = sum(o.get("open_edges", 0) for o in before)
            de = sum(o.get("open_edges", 0) for o in malha)
            fb = sum(o.get("number_of_facets", 0) for o in before)
            if not rep:  # sem as linhas de log: resume pela comparacao antes/depois
                rep = [{"modificado": ab != de or fb != len(tris), "nome": safe}]
            for x in rep:
                x.update(arestas_abertas_antes=ab, arestas_abertas_depois=de)
            res["reparo"] = rep
        return res

    def _info(self, model):
        models = model if isinstance(model, list) else [model]
        cmd = [str(self.exe), "--info"] + [str(m) for m in models]
        if shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a"] + cmd
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return []
        self.last_info_error = None
        objs = parse_info(r.stdout)
        if not objs and "Loading of a model file failed" in (r.stdout + r.stderr):
            self.last_info_error = "Falha ao carregar um arquivo de modelo."  # texto da traducao pt_BR do Orca
        return objs

    def inspect(self, data, filename):
        """Conta os erros da malha com o proprio Orca (o mesmo numero do aviso da lista de objetos dele)."""
        ext = pathlib.Path(filename).suffix.lower()
        if ext not in ALLOWED_EXT:
            raise ValueError(f"formato nao suportado: {ext or '(sem extensao)'}")
        job = "insp-" + time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        jd = self.workdir / job
        jd.mkdir(parents=True)
        safe = re.sub(r"[^\w.\- ]", "_", pathlib.Path(filename).name)[:100] or f"modelo{ext}"
        (jd / safe).write_bytes(data)
        try:
            with self.lock:
                objs = self._info(jd / safe)
                err = getattr(self, "last_info_error", None)
        finally:
            shutil.rmtree(jd, ignore_errors=True)
        return {"objetos": objs, **({"erro_carregar": err} if err else {})}

    def prepared_path(self, job, part=None):
        if not re.fullmatch(r"prep-[\w\-]+", job):
            return None
        jd = self.workdir / job
        if part is not None:
            f = jd / f"parte_{int(part):02d}.stl"
            return f if f.exists() else None
        files = sorted(f for f in jd.glob("*.stl") if not f.name.startswith("parte_"))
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


# ---------------------------------------------------------------- malha: verificacao e reparo
REPAIR_RE = re.compile(r"repair_mesh: welded (\d+) vertices, removed (\d+) triangles, filled (\d+) holes, "
                       r"reversed (\d+) and removed (\d+) shells, fixed (\d+) self-intersections")
REPAIRED_RE = re.compile(r"\brepaired (.+?) / (.+)$")
FAILED_RE = re.compile(r"repair of (.+?) / (.+?) failed: (.*)$")
FAIL_PT = {"The mesh does not enclose any volume.": "A malha não envolve nenhum volume."}


def parse_info(text):
    """Saida de 'orca --info' (ModelObject::print_info) -> lista de objetos com os erros da malha."""
    objs, cur = [], None
    for line in text.splitlines():
        line = line.strip()
        m = re.fullmatch(r"\[(.+)\]", line)
        if m:
            cur = {"nome": m.group(1)}; objs.append(cur); continue
        if cur is None or "=" not in line:
            continue
        k, v = [x.strip() for x in line.split("=", 1)]
        if k == "manifold":
            cur["fechada"] = v == "yes"
        elif k in ("open_edges", "number_of_parts", "number_of_facets", "degenerate_facets", "edges_fixed",
                   "facets_removed", "facets_reversed", "backwards_edges"):
            try:
                cur[k] = int(float(v))
            except ValueError:
                pass
        elif k == "volume":
            try:
                cur["volume_mm3"] = round(float(v), 1)
            except ValueError:
                pass
    for o in objs:
        o.setdefault("open_edges", 0)
        o["erros_reparados"] = sum(o.get(k, 0) for k in ("degenerate_facets", "edges_fixed", "facets_removed",
                                                          "facets_reversed", "backwards_edges"))
    return objs


def parse_repair(log):
    """Linhas de log do reparo do Orca (MeshRepair.cpp / OrcaSlicer.cpp) -> resumo por volume."""
    out = []
    for line in log.splitlines():
        m = REPAIR_RE.search(line)
        if m:
            n = list(map(int, m.groups()))
            out.append({"soldados": n[0], "triangulos_removidos": n[1], "furos_fechados": n[2], "cascas_invertidas": n[3],
                        "cascas_removidas": n[4], "auto_intersecoes": n[5], "modificado": False})
            continue
        m = FAILED_RE.search(line)
        if m:
            err = m.group(3).strip()
            out.append({"falhou": True, "erro": FAIL_PT.get(err, err), "nome": m.group(1)})
            continue
        m = REPAIRED_RE.search(line)
        if m and out and not out[-1].get("falhou"):
            out[-1]["modificado"] = True; out[-1]["nome"] = m.group(1)
    return out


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
                                                   "filamento": engine.default("filament")},
                                        "chaves": presets.preset_keys()})
            m = re.fullmatch(r"/jobs/([\w\-]+)", u.path)
            if m:
                st = engine.job_status(m.group(1))
                return self._json(200, st) if st else self._json(404, {"ok": False, "erro": "job desconhecido"})
            if u.path == "/schema":
                lvl = (q.get("level") or ["avancado"])[0]
                return self._json(200, orca_options.schema(lvl))
            if u.path == "/settings":
                g = lambda k: (q.get(k) or [None])[0]
                return self._json(200, engine.settings(g("process"), g("filament"), g("level") or "basico"))
            m = re.fullmatch(r"/prepared/([\w\-]+)(?:/(\d{1,3}))?", u.path)
            if m:
                p = engine.prepared_path(m.group(1), m.group(2))
                if not p:
                    return self._json(404, {"ok": False, "erro": "modelo preparado nao encontrado"})
                self.send_response(200)
                self.send_header("Content-Type", "model/stl")
                self.send_header("Content-Length", str(p.stat().st_size))
                self.end_headers()
                with p.open("rb") as fh:
                    shutil.copyfileobj(fh, self.wfile)
                return
            m = re.fullmatch(r"/project/([\w\-]+)", u.path)
            if m:
                p = engine.project_path(m.group(1))
                if not p:
                    return self._json(404, {"ok": False, "erro": "projeto nao encontrado"})
                self.send_response(200)
                self.send_header("Content-Type", "model/3mf")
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
            m = re.fullmatch(r"/jobs/([\w\-]+)/cancel", u.path)
            if m:
                return self._json(200, {"ok": engine.cancel_job(m.group(1))})
            g = lambda k: (q.get(k) or [None])[0]
            if u.path == "/state":
                try:
                    n = int(self.headers.get("Content-Length", "0") or 0)
                    body = json.loads(self.rfile.read(n) or b"{}") if 0 < n < 4 * 2**20 else {}
                    ov = body.get("overrides") or {}
                    if not isinstance(ov, dict):
                        raise ValueError("overrides deve ser um objeto JSON")
                except (ValueError, json.JSONDecodeError) as e:
                    return self._json(400, {"ok": False, "erro": f"corpo inválido: {e}"})
                return self._json(200, engine.state(g("process"), g("filament"), ov))
            if u.path == "/calib/temp":
                # torre de temperatura do Orca (modelo e ajustes dele; trocas por altura no 3MF)
                try:
                    n = int(self.headers.get("Content-Length", "0") or 0)
                    body = json.loads(self.rfile.read(n) or b"{}") if 0 < n < 4 * 2**20 else {}
                    cdir = calib.find_calib_dir(engine.resources, engine.exe)
                    if cdir is None:
                        raise ValueError("não achei os modelos de calibração do Orca (resources/calib)")
                    tris, changes, cov, h = calib.temp_tower(calib.tower_stl(engine, cdir), body.get("inicio", 230), body.get("fim", 190))
                    jd = engine.workdir / "calib"; jd.mkdir(parents=True, exist_ok=True)
                    f = jd / "torre_temperatura.3mf"
                    calib.write_3mf(f, tris, [(z_, f"M104 S{t}") for z_, t in changes])
                    ov = dict(body.get("overrides") or {}); ov.update(cov)
                    job = engine.start_job(f.read_bytes(), f.name, body.get("process"), body.get("filament"), 0, 0, ov,
                                           {"process": body.get("nome_processo"), "filament": body.get("nome_filamento"),
                                            "salvar": bool(body.get("salvar", True))})
                except (ValueError, json.JSONDecodeError, mesh_ops.MeshError) as e:
                    return self._json(400, {"ok": False, "erro": str(e)})
                return self._json(200, {"ok": True, "job": job, "altura_mm": round(h, 2),
                                        "trocas": [{"z": z_, "temperatura": t} for z_, t in changes]})
            if u.path == "/preset/export":
                try:
                    n = int(self.headers.get("Content-Length", "0") or 0)
                    body = json.loads(self.rfile.read(n) or b"{}") if 0 < n < 4 * 2**20 else {}
                    vals = body.get("valores") or {}
                    if not isinstance(vals, dict):
                        raise ValueError("valores deve ser um objeto JSON")
                    res = presets.export_preset(engine, body.get("tipo"), body.get("nome"), body.get("herda"), vals)
                except (ValueError, json.JSONDecodeError) as e:
                    return self._json(400, {"ok": False, "erro": str(e)})
                res.update(ok=True)
                return self._json(200, res)
            if u.path == "/preset/import":
                try:
                    n = int(self.headers.get("Content-Length", "0") or 0)
                    if n <= 0 or n > 64 * 2**20:
                        raise ValueError("arquivo vazio ou maior que 64 MB")
                    res = presets.import_presets(engine, self.rfile.read(n), g("filename") or "predefinicao.json")
                except ValueError as e:
                    return self._json(400, {"ok": False, "erro": str(e)})
                except Exception as e:
                    return self._json(400, {"ok": False, "erro": f"não consegui ler o arquivo: {e}"})
                res.update(ok=True)
                return self._json(200, res)
            if u.path not in ("/slice", "/prepare", "/jobs/slice", "/inspect", "/export3mf"):
                return self._json(404, {"ok": False, "erro": "rota desconhecida"})
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = 0
            if n <= 0 or n > MAX_UPLOAD:
                return self._json(400, {"ok": False, "erro": f"arquivo vazio ou maior que {MAX_UPLOAD // 2**20} MB"})
            data = self.rfile.read(n)
            g = lambda k: (q.get(k) or [None])[0]
            body_ov = None
            try:  # ajustes no comeco do corpo (sem limite de tamanho da URL): X-Overrides-Length bytes de JSON
                ovn = int(self.headers.get("X-Overrides-Length") or 0)
            except ValueError:
                ovn = 0
            if 0 < ovn < len(data):
                body_ov, data = data[:ovn].decode("utf-8"), data[ovn:]
            if u.path == "/inspect":
                try:
                    res = engine.inspect(data, g("filename") or "modelo.stl")
                except ValueError as e:
                    return self._json(400, {"ok": False, "erro": str(e)})
                res.update(ok=True)
                return self._json(200, res)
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
                raw_ov = body_ov if body_ov is not None else g("overrides")
                ov = json.loads(raw_ov) if raw_ov else {}
                if not isinstance(ov, dict):
                    raise ValueError("overrides deve ser um objeto JSON")
                args = (data, g("filename") or "modelo.stl", g("process"), g("filament"),
                        None if g("arrange") is None else int(g("arrange")), int(g("orient") or 0), ov,
                        {"process": g("nome_processo"), "filament": g("nome_filamento"), "salvar": g("salvar") != "0"})
                if u.path == "/jobs/slice":
                    return self._json(200, {"ok": True, "job": engine.start_job(*args)})
                if u.path == "/export3mf":
                    try:
                        res = engine.export_project(args[0], args[1], args[2], args[3], ov, args[7])
                    except RuntimeError as e:
                        msg = str(e).split("\n", 1)
                        return self._json(500, {"ok": False, "erro": msg[0], "log": msg[1] if len(msg) > 1 else ""})
                    res.update(ok=True, url=f"/project/{res['job']}")
                    return self._json(200, res)
                res = engine.slice(*args)
            except json.JSONDecodeError:
                return self._json(400, {"ok": False, "erro": "overrides com JSON inválido"})
            except ValueError as e:
                return self._json(400, {"ok": False, "erro": str(e)})
            except Exception as e:  # erro inesperado: responde com o motivo em vez de derrubar a conexao
                import traceback
                return self._json(500, {"ok": False, "erro": f"erro interno: {e}", "log": traceback.format_exc()[-3000:]})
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
