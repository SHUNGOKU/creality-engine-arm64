"""Todas as opcoes da interface do OrcaSlicer (Processo, Filamento, Impressora) para o app.

Usa o orca_schema.json gerado do codigo-fonte do Orca (gen_orca_schema.py):
  - schema(nivel): abas -> paginas -> grupos -> opcoes, filtradas pelo modo Simples/Avancado;
  - state(cfgs, overrides): valor atual de cada opcao e quais ficam escondidas ou cinza (regras do Orca);
  - apply(cfgs, overrides): valida e grava os ajustes no formato que o Orca le.
"""
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
_DATA = None
NIVEIS = {"simples": ("simples",), "avancado": ("simples", "avancado")}


def data():
    global _DATA
    if _DATA is None:
        _DATA = json.loads((HERE / "orca_schema.json").read_text(encoding="utf-8"))
        _DATA["_regras"] = [(r, compile(r["se"], "regra", "eval")) for r in _DATA.get("regras", [])]
    return _DATA


def opcoes():
    return data()["opcoes"]


def schema(nivel="avancado"):
    modos = NIVEIS.get(nivel, NIVEIS["avancado"])
    d = data()
    used, abas = {}, []
    for aba in d["abas"]:
        paginas = []
        for p in aba["paginas"]:
            grupos = []
            for g in p["grupos"]:
                campos = [c for c in g["campos"] if d["opcoes"][c["chave"]]["modo"] in modos]
                if campos:
                    grupos.append({"titulo": g["titulo"], "campos": campos})
                    for c in campos:
                        used[c["chave"]] = d["opcoes"][c["chave"]]
            if grupos:
                paginas.append({"titulo": p["titulo"], "grupos": grupos})
        abas.append({"id": aba["id"], "titulo": aba["titulo"], "paginas": paginas})
    extras = {k: v for k, v in d["opcoes"].items() if v.get("fora_das_abas")}  # ex.: tipo de placa
    return {"nivel": nivel, "abas": abas, "opcoes": used, "extras": extras}


# ---------------------------------------------------------------- leitura de valores
def _first(raw):
    if isinstance(raw, list):
        return raw[0] if raw else None
    return raw


def to_app(opt, raw):
    """Valor do perfil (texto ou lista) -> valor simples para o app (bool, numero, texto ou None)."""
    tipo = opt["tipo"]
    if tipo == "point" or (tipo == "string" and opt.get("vetor") and isinstance(raw, list) and len(raw) > 1):
        return ",".join(raw) if isinstance(raw, list) else raw
    if isinstance(raw, list) and not raw and tipo == "string":
        return ""
    v = _first(raw)
    if v is None:
        return None
    v = str(v)
    if v == "nil":
        return None
    if tipo == "enum":
        allowed = [o["valor"] for o in opt.get("opcoes", [])]
        if v not in allowed and v.lower() in ("0", "1", "false", "true"):  # valor antigo (bool) que o Orca converte
            on = v.lower() in ("1", "true")
            for cand in (("enabled", "all", "auto") if on else ("disabled", "none", "no_brim", "no ironing")):
                if cand in allowed:
                    return cand
        return v
    try:
        if tipo == "bool":
            return v.strip().lower() in ("1", "true")
        if tipo == "int":
            return int(float(v))
        if tipo == "float" and v.endswith("%"):
            return v  # valor antigo em % num campo de mm: mostra como esta, sem converter
        if tipo in ("float", "percent"):
            return float(v.rstrip("%"))
    except ValueError:
        return v
    return v


def merged(cfgs):
    """Valores de maquina + processo + filamento, cada opcao lida do perfil do seu alvo (com padrao do Orca)."""
    d = data()
    out = {}
    for key, opt in d["opcoes"].items():
        cfg = cfgs.get(opt["alvo"], {})
        raw = cfg.get(key, opt.get("padrao"))
        out[key] = to_app(opt, raw) if raw is not None else None
    return out


def state(cfgs):
    """Valores atuais + o que o Orca esconderia (linha) ou deixaria cinza (campo)."""
    vals = merged(cfgs)

    def v(k):
        return vals.get(k)

    ocultos, bloqueados = set(), {}
    for r, code in data()["_regras"]:
        try:
            ok = bool(eval(code, {"__builtins__": {"str": str, "float": float}}, {"v": v}))
        except Exception:
            ok = True  # sem dado suficiente: deixa visivel e editavel
        if ok:
            continue
        for k in r["chaves"]:
            if r["tipo"] == "linha":
                ocultos.add(k)
            else:
                bloqueados.setdefault(k, r.get("motivo") or "Indisponível com os ajustes atuais.")
    return {"valores": vals, "ocultos": sorted(ocultos), "bloqueados": bloqueados}


# ---------------------------------------------------------------- escrita
def _num(opt, value, label, limits=True):
    try:
        num = float(str(value).strip().rstrip("%").replace(",", "."))
    except (TypeError, ValueError):
        raise ValueError(f"{label}: valor inválido '{value}'")
    lo, hi = (opt.get("min"), opt.get("max")) if limits else (None, None)
    if lo is not None and num < lo:
        raise ValueError(f"{label}: o mínimo é {lo:g}")
    if hi is not None and num > hi:
        raise ValueError(f"{label}: o máximo é {hi:g}")
    return num


def to_profile(key, value, current):
    """Valida o valor do app e devolve no formato do perfil do Orca (texto ou lista, como ja estava)."""
    opt = opcoes().get(key)
    if opt is None:
        raise ValueError(f"opção desconhecida: {key}")
    if opt.get("somente_leitura"):
        raise ValueError(f"{opt['rotulo']}: opção só de leitura")
    label, tipo = opt["rotulo"], opt["tipo"]
    is_list = isinstance(current, list) or (current is None and opt.get("vetor"))
    if value is None:
        if not opt.get("anulavel"):
            raise ValueError(f"{label}: precisa de um valor")
        out = "nil"
    elif tipo == "bool":
        out = "1" if (value is True or str(value).lower() in ("1", "true")) else "0"
    elif tipo == "enum":
        allowed = [o["valor"] for o in opt.get("opcoes", [])]
        if str(value) not in allowed and str(value) != str(_first(current)):
            raise ValueError(f"{label}: opção inválida '{value}'")
        out = str(value)
    elif tipo == "int":
        out = str(int(round(_num(opt, value, label))))
    elif tipo == "float":
        out = f"{_num(opt, value, label):g}"
    elif tipo == "percent":
        out = f"{_num(opt, value, label):g}%"
    elif tipo == "float_or_percent":
        s = str(value).strip().replace(",", ".")
        pct = s.endswith("%")
        n = _num(opt, s, label, limits=not pct)  # os limites do Orca sao em mm; em % nao valem
        out = f"{n:g}%" if pct else f"{n:g}"
    elif tipo == "point":
        pts = [p.strip() for p in str(value).split(",") if p.strip()]
        for p in pts:
            xy = p.lower().split("x")
            if len(xy) != 2:
                raise ValueError(f"{label}: use pontos no formato 0x0,220x0,…")
            [float(c) for c in xy]
        return pts if is_list else ",".join(pts)
    else:
        out = str(value)
        if out == "" and isinstance(current, list):
            return []
        if len(out) > 60000:
            raise ValueError(f"{label}: texto grande demais")
    if not is_list:
        return out
    if isinstance(current, list) and len(current) > 1:
        return [out] + list(current[1:])  # so muda o 1o valor (ex.: aceleracao normal; o modo silencioso fica)
    return [out]


def apply(cfgs, overrides):
    """Aplica os ajustes nos perfis (dict alvo -> perfil achatado). Devolve {chave: valor gravado}."""
    applied = {}
    for key, value in (overrides or {}).items():
        opt = opcoes().get(key)
        if opt is None:
            raise ValueError(f"parâmetro não permitido: {key}")
        target = cfgs[opt["alvo"]]
        current = target.get(key, opt.get("padrao"))
        if current is not None and to_app(opt, current) == value:
            if key in target:
                target[key] = current  # mesmo valor do perfil: grava como esta (sem reformatar)
        else:
            target[key] = to_profile(key, value, current)
        if key in target:
            applied[key] = target[key]
    return applied
