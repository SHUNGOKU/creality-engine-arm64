"""Predefinicoes do usuario no formato do OrcaSlicer (Fase 4 do app).

O app guarda as predefinicoes dele (nome, de qual predefinicao do sistema herda e os valores que mudam,
no formato simples do app). Aqui ficam so as conversoes com o formato de arquivo do Orca:

- exportar: valores do app -> JSON de predefinicao do usuario, igual ao que o Orca de PC grava
  (so as diferencas, com "inherits", "from": "User", "version" e o *_settings_id que diz o tipo);
- importar: JSON do Orca (ou .zip / .orca_filament / .orca_printer com varios JSONs) -> valores do app.

O Orca descobre o tipo pelo *_settings_id (PresetBundle::import_json_presets): printer_settings_id = impressora,
print_settings_id = processo, filament_settings_id = filamento. Aqui fazemos o mesmo.
"""
import io, json, pathlib, re, zipfile

import orca_options

KINDS = ("process", "filament", "machine")
SETTINGS_ID = {"process": "print_settings_id", "filament": "filament_settings_id", "machine": "printer_settings_id"}
ORCA_VERSION = "2.5.1.0"
# chaves de controle do arquivo (nao sao configuracoes)
META = {"name", "inherits", "from", "version", "type", "setting_id", "base_id", "user_id", "filament_id",
        "instantiation", "is_custom_defined", "renamed_from", "description", "updated_time", "url",
        "compatible_printers", "compatible_printers_condition", "compatible_prints", "compatible_prints_condition",
        "print_settings_id", "filament_settings_id", "printer_settings_id", "include"}
MAX_FILES = 200
MAX_JSON = 4 * 2**20
MAX_TOTAL = 40 * 2**20


def preset_keys():
    """Chave -> tipo da predefinicao onde ela fica. Fora: tipo de placa (no Orca fica na placa) e so-leitura."""
    out = {}
    for k, o in orca_options.opcoes().items():
        if o.get("fora_das_abas") or o.get("somente_leitura"):
            continue
        out[k] = o["alvo"]
    return out


def _check_kind(kind):
    if kind not in KINDS:
        raise ValueError(f"tipo de predefinição inválido: {kind}")


def export_preset(engine, kind, name, inherits, values):
    """Valores do app -> JSON de predefinicao do usuario do Orca (so as diferencas para a predefinicao herdada)."""
    _check_kind(kind)
    name = (name or "").strip()
    if not name:
        raise ValueError("a predefinição precisa de um nome")
    parent = engine.parent_for(kind, inherits)
    process = parent if kind == "process" else None
    filament = parent if kind == "filament" else None
    _, _, cfgs = engine.configs(process, filament)
    keys = preset_keys()
    vals = {k: v for k, v in (values or {}).items() if keys.get(k) == kind}
    base = {k: cfgs[kind].get(k, orca_options.opcoes()[k].get("padrao")) for k in vals}
    applied = orca_options.apply(cfgs, vals)
    out = {"version": ORCA_VERSION, "name": name, "from": "User", "inherits": parent, "is_custom_defined": "0"}
    out[SETTINGS_ID[kind]] = [name] if kind == "filament" else name
    for k in sorted(applied):
        opt = orca_options.opcoes()[k]
        if base.get(k) is not None and orca_options.to_app(opt, base[k]) == orca_options.to_app(opt, applied[k]):
            continue  # igual a predefinicao herdada: o Orca nao grava
        out[k] = applied[k]
    safe = re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "predefinicao"
    return {"preset": out, "arquivo": f"{safe}.json", "herda": parent}


def _documents(data, filename):
    """(nome, dict) de cada JSON do arquivo: .json sozinho, ou zip (.zip, .orca_filament, .orca_printer...)."""
    if data[:4] == b"PK\x03\x04":
        docs, total = [], 0
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = [i for i in z.infolist() if i.filename.lower().endswith(".json") and not i.is_dir()
                     and pathlib.PurePosixPath(i.filename).name != "bundle_structure.json"]
            if len(infos) > MAX_FILES:
                raise ValueError(f"arquivo com mais de {MAX_FILES} predefinições")
            for i in infos:
                total += i.file_size
                if i.file_size > MAX_JSON or total > MAX_TOTAL:
                    raise ValueError("arquivo grande demais")
                try:
                    docs.append((i.filename, json.loads(z.read(i).decode("utf-8-sig"))))
                except (ValueError, UnicodeDecodeError) as e:
                    docs.append((i.filename, e))
        if not docs:
            raise ValueError("nenhuma predefinição (.json) dentro do arquivo")
        return docs
    if len(data) > MAX_JSON:
        raise ValueError("arquivo grande demais")
    try:
        d = json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as e:
        raise ValueError(f"o arquivo não é uma predefinição do Orca (.json ou .zip): {e}")
    return [(filename, x) for x in d] if isinstance(d, list) else [(filename, d)]


def _kind_of(doc, keys):
    for kind, sid in SETTINGS_ID.items():
        if sid in doc:
            return kind
    if doc.get("type") in KINDS:
        return doc["type"]
    if doc.get("type") == "print":
        return "process"
    if doc.get("type") == "printer":
        return "machine"
    count = {}
    for k in doc:
        if k in keys:
            count[keys[k]] = count.get(keys[k], 0) + 1
    return max(count, key=count.get) if count else None


def import_presets(engine, data, filename):
    keys = preset_keys()
    opts = orca_options.opcoes()
    out, erros = [], []
    for src, doc in _documents(data, filename):
        label = pathlib.PurePosixPath(src).name
        if isinstance(doc, Exception) or not isinstance(doc, dict):
            erros.append(f"{label}: não é uma predefinição do Orca")
            continue
        kind = _kind_of(doc, keys)
        if kind is None:
            erros.append(f"{label}: não deu para saber se é processo, filamento ou impressora")
            continue
        name = str(doc.get("name") or pathlib.PurePosixPath(src).stem).strip()
        avisos = []
        raw_parent = str(doc.get("inherits") or "")
        full = dict(doc)
        # a predefinicao herdada pode estar entre os perfis da Creality (mesmo de outra impressora): junta os valores dela
        if raw_parent and (kind, raw_parent) in engine.idx:
            full = engine.resolved(kind, raw_parent)
            full.update(doc)
        parent = engine.parent_for(kind, raw_parent, hint=full)
        if kind == "machine":
            if raw_parent and raw_parent != parent:
                avisos.append(f"Feita para outra impressora ({raw_parent}). Confira tamanho da mesa e G-code inicial.")
        elif raw_parent and raw_parent != parent:
            avisos.append(f"A base \"{raw_parent}\" não é da Ender-3 V3 SE com bico 0.4; usei \"{parent}\".")
        elif not raw_parent:
            avisos.append(f"Predefinição completa (sem base); comparada com \"{parent}\".")
        _, _, cfgs = engine.configs(parent if kind == "process" else None, parent if kind == "filament" else None)
        base = cfgs[kind]
        values, ignoradas, invalidas = {}, [], []
        for k, raw in full.items():
            if k in META:
                continue
            if keys.get(k) != kind:
                if k in doc and (k not in opts or opts[k]["alvo"] == kind):
                    ignoradas.append(k)  # opcao do arquivo que a nossa tela nao tem (as de outro tipo sao so ignoradas)
                continue
            opt = opts[k]
            try:
                app = orca_options.to_app(opt, raw)
                cur = base.get(k, opt.get("padrao"))
                if cur is not None and orca_options.to_app(opt, cur) == app:
                    continue
                orca_options.apply({kk: dict(vv) for kk, vv in cfgs.items()}, {k: app})  # valida
            except (ValueError, TypeError, IndexError) as e:
                msg = str(e)
                invalidas.append(msg if msg.startswith(opt["rotulo"]) else f"{opt['rotulo']}: {msg}")
                continue
            values[k] = app
        if invalidas:
            avisos.append("Valores ignorados: " + "; ".join(invalidas[:5]) + (" …" if len(invalidas) > 5 else ""))
        out.append({"tipo": kind, "nome": name, "herda": parent, "herda_original": raw_parent,
                    "valores": values, "avisos": avisos, "ignoradas": sorted(ignoradas)})
    return {"predefinicoes": out, "erros": erros}
