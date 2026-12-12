#!/usr/bin/env python3
"""Gera orca_schema.json a partir do codigo-fonte do OrcaSlicer.

Le tres coisas do fonte (nada e escrito a mao):
  - src/slic3r/GUI/Tab.cpp: abas, paginas, grupos e a ordem das opcoes, igual a tela do Orca;
  - src/libslic3r/PrintConfig.cpp: tipo, rotulo, explicacao, unidade, limites, opcoes de lista e modo
    (Simples/Avancado/Desenvolvedor) de cada opcao;
  - localization/i18n/pt_BR/OrcaSlicer_pt_BR.po: a traducao oficial em portugues.

Uso: gen_orca_schema.py <pasta do fonte do Orca> <saida.json> [--defaults <gcode do Orca>]
  --defaults: G-code fatiado pelo proprio Orca; o bloco de configuracao no fim dele da o valor
  padrao de cada opcao que os perfis da Creality nao definem.
"""
import json
import re
import sys
import pathlib

STR = re.compile(r'"((?:[^"\\]|\\.)*)"')


def unescape(s):
    s = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), s)
    return (s.replace('\\n', '\n').replace('\\t', '\t').replace('\\"', '"').replace("\\'", "'")
             .replace('\\\\', '\\'))


def literals(expr):
    """Junta literais C adjacentes ("a" "b") de uma expressao; devolve o texto cru (com escapes)."""
    return "".join(STR.findall(expr))


def strip_comments(src):
    """Remove comentarios // e /* */ e blocos #if 0, respeitando strings."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == '\\' else 1
            out.append(src[i:j + 1]); i = j + 1
        elif src.startswith('//', i):
            j = src.find('\n', i); i = n if j < 0 else j
        elif src.startswith('/*', i):
            j = src.find('*/', i + 2); i = n if j < 0 else j + 2
        elif c == "'" and i + 2 < n:
            j = i + 1
            while j < n and src[j] != "'":
                j += 2 if src[j] == '\\' else 1
            out.append(src[i:j + 1]); i = j + 1
        else:
            out.append(c); i += 1
    text = "".join(out)
    # tira blocos #if 0 ... #endif (sem aninhamento dentro deles no Tab.cpp)
    return re.sub(r'#if 0\b.*?#endif', '', text, flags=re.S)


def statements(block):
    """Quebra um bloco em comandos C++ separados por ';' fora de strings e parenteses."""
    out, cur, depth, i, n = [], [], 0, 0, len(block)
    while i < n:
        c = block[i]
        if c == '"':
            j = i + 1
            while j < n and block[j] != '"':
                j += 2 if block[j] == '\\' else 1
            cur.append(block[i:j + 1]); i = j + 1; continue
        if c in '({':
            depth += 1
        elif c in ')}':
            depth -= 1
        if c == ';' and depth <= 0:
            out.append("".join(cur).strip()); cur = []
        else:
            cur.append(c)
        i += 1
    if "".join(cur).strip():
        out.append("".join(cur).strip())
    return out


# ---------------------------------------------------------------- PrintConfig.cpp
TYPES = {
    "coFloat": ("float", False), "coFloats": ("float", True),
    "coInt": ("int", False), "coInts": ("int", True),
    "coBool": ("bool", False), "coBools": ("bool", True),
    "coPercent": ("percent", False), "coPercents": ("percent", True),
    "coFloatOrPercent": ("float_or_percent", False), "coFloatsOrPercents": ("float_or_percent", True),
    "coString": ("string", False), "coStrings": ("string", True),
    "coEnum": ("enum", False), "coEnums": ("enum", True),
    "coPoint": ("point", False), "coPoints": ("point", True), "coPoint3": ("point", False),
}
MODES = {"comSimple": "simples", "comAdvanced": "avancado", "comExpert": "avancado", "comDevelop": "dev"}


def num(expr):
    e = expr.strip().rstrip('fF').replace('.f', '.0')
    try:
        return float(eval(e, {"__builtins__": {}}, {}))  # so numeros simples tipo -1, 0.5, 1e3, 100*1000
    except Exception:
        return None


def parse_defs(src):
    src = strip_comments(src)
    defs = {}
    # todo "def = this->add(" fecha o bloco anterior, mesmo os montados em laco ("machine_max_speed_" + eixo)
    bounds = [m.start() for m in re.finditer(r'def\s*=\s*this->add(?:_nullable)?\(', src)] + [len(src)]
    starts = [m for m in re.finditer(r'def\s*=\s*this->add(?:_nullable)?\(\s*"([^"]+)"\s*,\s*(co\w+)\s*\)', src)]
    for idx, m in enumerate(starts):
        end = next(b for b in bounds if b > m.start())
        block = src[m.end():end]
        # para no fim da funcao (linha que comeca com '}' na coluna 0)
        cut = re.search(r'\n}\s*\n', block)
        if cut:
            block = block[:cut.start()]
        key, cotype = m.group(1), m.group(2)
        tipo, vetor = TYPES.get(cotype, ("string", False))
        d = {"tipo": tipo, "vetor": vetor, "nullable": "add_nullable" in src[m.start():m.end()],
             "modo": "simples", "enum_values": [], "enum_labels": []}
        for st in statements(block):
            a = re.match(r'def->(\w+)\s*=\s*(.*)$', st, re.S)
            if a:
                field, val = a.group(1), a.group(2)
                if field in ("label", "full_label", "tooltip", "sidetext", "category"):
                    lit = literals(val)
                    if lit or val.strip().startswith(('L(', '"', '_L(')):
                        d[field] = lit
                elif field in ("min", "max"):
                    v = num(val)
                    if v is not None:
                        d[field] = v
                elif field == "mode":
                    d["modo"] = MODES.get(val.strip(), "simples")
                elif field == "gui_type":
                    d["gui"] = val.strip().split("::")[-1]
                elif field in ("multiline", "full_width", "readonly", "is_code"):
                    d[field] = val.strip() == "true"
                elif field == "enum_values":
                    d["enum_values"] = [s for s in STR.findall(val)]
                elif field == "enum_labels":
                    d["enum_labels"] = [s for s in STR.findall(val)]
                continue
            b = re.match(r'def->enum_values\.(?:push|emplace)_back\((.*)\)$', st, re.S)
            if b:
                d["enum_values"].append(literals(b.group(1))); continue
            b = re.match(r'def->enum_labels\.(?:push|emplace)_back\((.*)\)$', st, re.S)
            if b:
                d["enum_labels"].append(literals(b.group(1))); continue
            b = re.match(r'def->set_default_value\(\s*new\s+ConfigOption(\w+?)(?:<[^>]*>)?\s*\((.*)\)\s*\)$', st, re.S)
            if b:
                d["default_raw"] = b.group(2).strip()
        defs[key] = d
    # def->enum_values = def_top_fill_pattern->enum_values (copia de outra opcao)
    alias = {m.group(1): m.group(2) for m in re.finditer(r'(\w+)\s*=\s*def\s*=\s*this->add(?:_nullable)?\(\s*"([^"]+)"', src)}
    for idx, m in enumerate(starts):
        end = next(b for b in bounds if b > m.start())
        for f, var in re.findall(r'def->(enum_values|enum_labels)\s*=\s*(\w+)->\1', src[m.end():end]):
            if var in alias and alias[var] in defs:
                defs[m.group(1)][f] = list(defs[alias[var]][f])
    return defs


def add_axis_limits(defs):
    """Limites da maquina por eixo: no PrintConfig.cpp sao criados num laco sobre X, Y, Z e E."""
    for axis in "xyze":
        A = axis.upper()
        for kind, label, tip, unit in (("speed", "Maximum speed", "Maximum speed of the %s axis", "mm/s"),
                                       ("acceleration", "Maximum acceleration", "Maximum acceleration of the %s axis", "mm/s²"),
                                       ("jerk", "Maximum jerk", "Maximum jerk of the %s axis", "mm/s")):
            defs[f"machine_max_{kind}_{axis}"] = {
                "tipo": "float", "vetor": True, "nullable": False, "modo": "simples", "enum_values": [], "enum_labels": [],
                "label": f"{label} {A}", "tooltip": tip % A, "sidetext": unit, "min": 0.0}


def add_filament_overrides(defs, src):
    """filament_retraction_length etc. sao copias das opcoes da extrusora (loop no PrintConfig.cpp)."""
    m = re.search(r'filament_extruder_override_keys\s*=\s*\{(.*?)\}', src, re.S)
    keys = STR.findall(m.group(1)) if m else []
    simple = {"filament_retraction_length", "filament_z_hop", "filament_long_retractions_when_cut",
              "filament_retraction_distances_when_cut"}
    for k in keys:
        base = defs.get(k[len("filament_"):])
        if not base:
            continue
        d = json.loads(json.dumps(base))
        d.update(nullable=True, vetor=True, modo="simples" if k in simple else "avancado")
        defs[k] = d


# ---------------------------------------------------------------- Tab.cpp
def func_body(src, signature):
    i = src.find(signature)
    if i < 0:
        raise SystemExit(f"nao achei {signature} no Tab.cpp")
    j = src.find('{', i)
    depth, k = 0, j
    while k < len(src):
        if src[k] == '"':
            k += 1
            while src[k] != '"':
                k += 2 if src[k] == '\\' else 1
        elif src[k] == '{':
            depth += 1
        elif src[k] == '}':
            depth -= 1
            if depth == 0:
                return src[j + 1:k]
        k += 1
    raise SystemExit("chave nao fechada")


PAGE = re.compile(r'add_options_page\(\s*L\("([^"]+)"\)')
GROUP = re.compile(r'new_optgroup\(\s*L\("([^"]+)"\)')
LINE = re.compile(r'Line\s+\w+\s*=\s*\{\s*L\("([^"]+)"\)|\bline\s*=\s*\{\s*L\("([^"]+)"\)')
MARK = re.compile(r'@@CALL:(\w+)@@')


def expand_loops(body):
    """Abre os lacos do Tab.cpp que montam chaves (ex.: "machine_max_acceleration_" + axis) no lugar certo."""
    lists = {}
    for m in re.finditer(r'(?:const\s+)?std::vector<std::string>\s+(\w+)\s*\{(.*?)\};', body, re.S):
        lists[m.group(1)] = STR.findall(m.group(2))
    body = re.sub(r'(?:const\s+)?std::vector<std::string>\s+\w+\s*\{.*?\};', '', body, flags=re.S)

    def loop(m):
        var, name, inner = m.group(1), m.group(2), m.group(3)
        items = lists.get(name)
        if items is None:
            return m.group(0)
        out = []
        for it in items:
            out.append(re.sub(r'"([a-z0-9_]*)"\s*\+\s*' + var + r'\b', lambda mm: f'"{mm.group(1)}{it}"', inner)
                       .replace(f', {var},', f', "{it}",').replace(f'({var})', f'("{it}")'))
        return "\n".join(out)
    body = re.sub(r'for\s*\(\s*const\s+std::string\s*&\s*(\w+)\s*:\s*(\w+)\s*\)\s*\{(.*?)\}', loop, body, flags=re.S)
    # for (const std::string opt_key : { "a", "b" }) append_xxx_option(...): cada item vira uma linha da tela
    return re.sub(r'for\s*\(\s*(?:const\s+)?(?:std::string|auto|const char\s*\*)\s*&?\s*\w+\s*:\s*\{(.*?)\}\s*\)',
                  lambda m: " ".join(f'append_single_option_line("{k}");' for k in STR.findall(m.group(1))), body, flags=re.S)


def walk(body, defs, pages, expand, continue_last=False):
    """Percorre o corpo de uma funcao de montagem de tela, na ordem, juntando chaves conhecidas."""
    body = expand_loops(body)
    page = pages[-1] if pages and continue_last else None
    group = page["grupos"][-1] if page and page["grupos"] else None
    line_label = None
    tokens = re.finditer(r'add_options_page\(\s*L\("[^"]+"\)|new_optgroup\(\s*L\("[^"]+"\)|'
                         r'Line\s+\w+\s*=\s*\{\s*L\("[^"]+"\)|\bline\s*=\s*\{\s*L\("[^"]+"\)|'
                         r'append_line\(|@@CALL:\w+@@|'
                         r'(?:append_single_option_line|get_option|append_\w+_option)\(\s*"[a-z0-9_]+"|'
                         r'(?:append_option_line|create_line_with_widget)\(\s*[\w.()]+\s*,\s*"[a-z0-9_]+"', body)
    for t in tokens:
        s = t.group(0)
        if s.startswith('add_options_page'):
            if page is None and pages is None:
                pass
            page = {"titulo": PAGE.match(s).group(1), "grupos": []}
            pages.append(page); group = None; line_label = None
        elif s.startswith('new_optgroup'):
            group = {"titulo": GROUP.match(s).group(1), "campos": []}
            page["grupos"].append(group); line_label = None
        elif s.startswith(('Line', 'line')):
            mm = LINE.match(s); line_label = mm.group(1) or mm.group(2)
        elif s.startswith('append_line'):
            line_label = None
        elif s.startswith('@@CALL'):
            name = MARK.match(s).group(1)
            walk(expand[name], defs, pages, expand, continue_last=True)
            page = pages[-1]; group = page["grupos"][-1] if page["grupos"] else None
        else:
            key = STR.findall(s)[-1]
            if key in defs and group is not None and not any(key == c["chave"] for c in group["campos"]):
                if any(key == c["chave"] for p in pages for g in p["grupos"] for c in g["campos"]):
                    continue
                group["campos"].append({"chave": key, **({"linha": line_label} if line_label else {})})


def build_tabs(tab_src, defs, publish_src):
    src = strip_comments(tab_src)
    retr = re.search(r'publishable_printer_retraction_options\(\)\s*\{(.*?)\n\}', publish_src, re.S)
    zhop = re.search(r'publishable_printer_z_hop_options\(\)\s*\{(.*?)\n\}', publish_src, re.S)
    retr_keys = [k for k in STR.findall(retr.group(1)) if k in defs] if retr else []
    zhop_keys = [k for k in STR.findall(zhop.group(1)) if k in defs] if zhop else []
    if not retr_keys:  # declaracao com lista unica: divide pelos itens de z-hop conhecidos
        allk = [k for k in STR.findall(publish_src) if k in defs]
        zset = {"retract_lift_enforce", "z_hop_types", "z_hop", "travel_slope", "retract_lift_above", "retract_lift_below"}
        retr_keys = [k for k in allk if k not in zset]
        zhop_keys = [k for k in allk if k in zset]

    # --- Processo
    process = []
    walk(func_body(src, "void TabPrint::build()"), defs, process, {})

    # --- Filamento (a pagina de substituicoes entra onde o Orca a chama)
    fil_body = func_body(src, "void TabFilament::build()").replace("add_filament_overrides_page();", "@@CALL:over@@")
    over = func_body(src, "void TabFilament::add_filament_overrides_page()")
    filament = []
    walk(fil_body, defs, filament, {"over": over})

    # --- Impressora: informacoes basicas, movimento, G-code, multimaterial, extrusora, notas
    fff = func_body(src, "void TabPrinter::build_fff()")
    kin = func_body(src, "PageShp TabPrinter::build_kinematics_page()")
    unreg = func_body(src, "void TabPrinter::build_unregular_pages(bool from_initial_build)")
    unreg = re.sub(r'for \(const PublishablePrinterOption& opt : publishable_printer_retraction_options\(\)\)[^;]*;',
                   " ".join(f'append_single_option_line("{k}");' for k in retr_keys), unreg)
    unreg = re.sub(r'for \(const PublishablePrinterOption& opt : publishable_printer_z_hop_options\(\)\)[^;]*;',
                   " ".join(f'append_single_option_line("{k}");' for k in zhop_keys), unreg)
    printer = []
    walk(fff, defs, printer, {})
    notes = [p for p in printer if p["titulo"] == "Notes"]
    printer = [p for p in printer if p["titulo"] != "Notes"]
    extra = []
    walk(kin, defs, extra, {})
    walk(unreg, defs, extra, {})
    basic = [p for p in printer if p["titulo"] == "Basic information"]
    rest = [p for p in printer if p["titulo"] != "Basic information"]
    motion = [p for p in extra if p["titulo"] == "Motion ability"]
    others = [p for p in extra if p["titulo"] != "Motion ability"]
    printer = basic + motion + rest + others + notes

    def clean(pages):
        out = []
        for p in pages:
            gs = [g for g in p["grupos"] if g["campos"]]
            if gs:
                out.append({"titulo": p["titulo"], "grupos": gs})
        return out

    return [
        {"id": "process", "titulo": "Process", "paginas": clean(process)},
        {"id": "filament", "titulo": "Filament", "paginas": clean([p for p in filament if p["titulo"] != "Dependencies"])},
        {"id": "machine", "titulo": "Printer", "paginas": clean(printer)},
    ]


# ---------------------------------------------------------------- traducao
def parse_po(text):
    tr, cur, field = {}, {}, None
    for line in text.splitlines() + [""]:
        line = line.strip()
        if not line:
            if cur.get("msgid") and cur.get("msgstr") and "msgctxt" not in cur:
                tr[cur["msgid"]] = cur["msgstr"]
            cur, field = {}, None
            continue
        if line.startswith('#'):
            continue
        m = re.match(r'(msgctxt|msgid|msgstr)\s+"(.*)"$', line)
        if m:
            field = m.group(1); cur[field] = m.group(2)
        elif line.startswith('"') and field:
            cur[field] += line[1:-1]
    return tr


def read_config_block(path):
    vals, inside = {}, False
    for line in pathlib.Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("; CONFIG_BLOCK_START"):
            inside = True
        elif line.startswith("; CONFIG_BLOCK_END"):
            break
        elif inside and line.startswith("; ") and " = " in line:
            k, v = line[2:].split(" = ", 1)
            vals[k.strip()] = v
        elif inside and line.startswith("; ") and line.endswith(" ="):
            vals[line[2:-2].strip()] = ""
    return vals


def to_profile_raw(o, raw):
    """Valor serializado no bloco do G-code -> formato do perfil JSON (texto ou lista de textos)."""
    if o["tipo"] == "string" and not o.get("vetor"):
        return raw.replace("\\n", "\n")
    if not o.get("vetor") and o["tipo"] != "point":
        return raw
    if o["tipo"] == "string":
        # lista de textos: itens separados por ';', cada um com ou sem aspas ("a\nb";c)
        if raw == "":
            return []
        items, cur, quoted, i = [], "", False, 0
        esc = {"n": "\n", '"': '"', "\\": "\\"}
        while i < len(raw):
            ch = raw[i]
            if ch == "\\" and i + 1 < len(raw):
                cur += esc.get(raw[i + 1], ch + raw[i + 1]); i += 2; continue
            if ch == '"':
                quoted = not quoted
            elif ch == ";" and not quoted:
                items.append(cur); cur = ""
            else:
                cur += ch
            i += 1
        items.append(cur)
        return items
    return [x for x in raw.split(",")] if raw != "" else []


def main():
    root = pathlib.Path(sys.argv[1])
    out = pathlib.Path(sys.argv[2])
    block = read_config_block(sys.argv[sys.argv.index("--defaults") + 1]) if "--defaults" in sys.argv else {}
    pc = (root / "src/libslic3r/PrintConfig.cpp").read_text(encoding="utf-8")
    defs = parse_defs(pc)
    add_axis_limits(defs)
    add_filament_overrides(defs, pc)
    pub = ""
    for f in ("PublishSettings.hpp", "PublishSettings.cpp"):
        p = root / "src/libslic3r" / f
        if p.exists():
            pub += p.read_text(encoding="utf-8")
    tabs = build_tabs((root / "src/slic3r/GUI/Tab.cpp").read_text(encoding="utf-8"), defs, pub)
    tr = parse_po((root / "localization/i18n/pt_BR/OrcaSlicer_pt_BR.po").read_text(encoding="utf-8"))
    missing = []

    def t(raw):
        if raw is None or raw == "":
            return raw
        if raw in tr:
            return unescape(tr[raw])
        missing.append(raw)
        return unescape(raw)

    used = {}
    for tab in tabs:
        tab["titulo"] = {"Process": "Processo", "Filament": "Filamento", "Printer": "Impressora"}[tab["titulo"]]
        for p in tab["paginas"]:
            p["titulo"] = t(p["titulo"])
            for g in p["grupos"]:
                g["titulo"] = t(g["titulo"])
                for c in g["campos"]:
                    if "linha" in c:
                        c["linha"] = t(c["linha"])
                    used[c["chave"]] = tab["id"]

    opcoes = {}
    for key, target in used.items():
        d = defs[key]
        o = {"alvo": target, "tipo": d["tipo"], "modo": d["modo"]}
        o["rotulo"] = t(d.get("label") or d.get("full_label") or key)
        if d.get("tooltip"):
            o["ajuda"] = t(d["tooltip"])
        if d.get("sidetext"):
            o["unidade"] = t(d["sidetext"])
        for k in ("min", "max"):
            if k in d:
                o[k] = d[k]
        if d["vetor"]:
            o["vetor"] = True
        if d["nullable"]:
            o["anulavel"] = True
        if d.get("multiline") or d.get("is_code") or key.endswith("gcode") or key in ("post_process", "notes", "filament_notes", "printer_notes"):
            o["multilinha"] = True
        if d.get("readonly"):
            o["somente_leitura"] = True
        gui = d.get("gui")
        if d["enum_values"]:
            labels = d["enum_labels"] or d["enum_values"]
            opts = [{"valor": unescape(v), "rotulo": t(labels[i]) if i < len(labels) else unescape(v)}
                    for i, v in enumerate(d["enum_values"])]
            if d["tipo"] == "enum" or gui == "select_open":
                o["opcoes"] = opts
            else:  # f_enum_open / i_enum_open: numero livre com sugestoes
                o["sugestoes"] = opts
        if gui == "color":
            o["cor"] = True
        if d["tipo"] == "enum" and not d["enum_values"]:
            o["tipo"] = "string"
        if key in block:
            o["padrao"] = to_profile_raw(o, block[key])
        opcoes[key] = o

    # Tipo de mesa: no Orca fica na barra da placa, fora das abas de configuracao; o app mostra no cartao da impressora
    d = defs.get("curr_bed_type")
    if d:
        labels = d["enum_labels"] or d["enum_values"]
        opcoes["curr_bed_type"] = {"alvo": "process", "tipo": "enum", "modo": "simples", "rotulo": t(d.get("label", "Bed type")),
                                   "ajuda": t(d.get("tooltip", "")), "fora_das_abas": True,
                                   "opcoes": [{"valor": v, "rotulo": t(labels[i])} for i, v in enumerate(d["enum_values"])],
                                   **({"padrao": block["curr_bed_type"]} if "curr_bed_type" in block else {})}
    if "filament_type" in opcoes:
        opcoes["filament_type"]["sugestoes"] = [{"valor": x, "rotulo": x} for x in
            ("PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC", "PLA-CF", "PETG-CF", "PVA", "HIPS")]

    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    import orca_rules
    regras = []
    for kind, keys, cond, reason in orca_rules.RULES:
        keys = [k for k in keys if k in opcoes]
        if not keys:
            continue
        compile(cond, "regra", "eval")
        r = {"tipo": kind, "chaves": keys, "se": cond}
        if reason:
            r["motivo"] = t(reason.replace('"', '\\"'))
        regras.append(r)

    schema = {"fonte": "OrcaSlicer (Tab.cpp, PrintConfig.cpp, ConfigManipulation.cpp, pt_BR.po)",
              "abas": tabs, "opcoes": opcoes, "regras": regras}
    out.write_text(json.dumps(schema, ensure_ascii=False, indent=1), encoding="utf-8")
    n = sum(len(g["campos"]) for tb in tabs for p in tb["paginas"] for g in p["grupos"])
    print(f"{n} opcoes; sem traducao: {len(set(missing))}; com padrao do Orca: {sum('padrao' in o for o in opcoes.values())}")
    for tab in tabs:
        print(tab["titulo"], [f'{p["titulo"]}({sum(len(g["campos"]) for g in p["grupos"])})' for p in tab["paginas"]])


if __name__ == "__main__":
    main()
