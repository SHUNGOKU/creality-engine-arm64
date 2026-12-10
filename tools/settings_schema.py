"""Parametros ajustaveis no app, no estilo das abas do OrcaSlicer.

Cada campo: chave do Orca, rotulo em portugues, grupo (aba), nivel, tipo e limites.
O app desenha a tela a partir desta lista, entao novos parametros entram so aqui.
Niveis: "basico" agora; "intermediario" e "avancado" virao depois.
"""

GROUPS = ["Qualidade", "Resistência", "Velocidade", "Suporte", "Aba e saia", "Filamento"]

def _enum(*pairs):
    return [{"valor": v, "rotulo": r} for v, r in pairs]

FIELDS = [
    # --- Qualidade ---
    dict(key="layer_height", label="Altura da camada", group="Qualidade", type="float", unit="mm",
         min=0.08, max=0.32, step=0.02, help="Camadas mais finas: mais detalhe e mais tempo."),
    dict(key="initial_layer_print_height", label="Altura da 1ª camada", group="Qualidade", type="float", unit="mm",
         min=0.1, max=0.32, step=0.02, help="Uma 1ª camada mais grossa ajuda a peça a grudar na mesa."),
    dict(key="seam_position", label="Posição da costura", group="Qualidade", type="enum",
         options=_enum(("aligned", "Alinhada"), ("nearest", "Mais próxima"), ("back", "Atrás"),
                       ("aligned_back", "Alinhada atrás"), ("random", "Aleatória")),
         help="Onde cada volta da parede começa e termina (a marquinha visível na peça)."),
    # --- Resistencia ---
    dict(key="wall_loops", label="Paredes", group="Resistência", type="int", min=1, max=10, step=1,
         help="Quantidade de voltas de parede. Mais paredes = peça mais forte."),
    dict(key="top_shell_layers", label="Camadas sólidas no topo", group="Resistência", type="int", min=0, max=20, step=1),
    dict(key="bottom_shell_layers", label="Camadas sólidas na base", group="Resistência", type="int", min=0, max=20, step=1),
    dict(key="sparse_infill_density", label="Preenchimento", group="Resistência", type="percent", unit="%",
         min=0, max=100, step=5, help="Quanto do interior é preenchido. 15–20% é o comum para peças decorativas."),
    dict(key="sparse_infill_pattern", label="Padrão de preenchimento", group="Resistência", type="enum",
         options=_enum(("crosshatch", "Crosshatch"), ("grid", "Grade"), ("gyroid", "Giroide"),
                       ("cubic", "Cúbico"), ("adaptivecubic", "Cúbico adaptativo"), ("triangles", "Triângulos"),
                       ("honeycomb", "Colmeia"), ("rectilinear", "Retilíneo"), ("lightning", "Relâmpago"),
                       ("concentric", "Concêntrico"))),
    # --- Velocidade ---
    dict(key="initial_layer_speed", label="1ª camada", group="Velocidade", type="int", unit="mm/s", min=5, max=100, step=5,
         help="Mais devagar na 1ª camada melhora a aderência."),
    dict(key="outer_wall_speed", label="Parede externa", group="Velocidade", type="int", unit="mm/s", min=10, max=300, step=5,
         help="A parede que aparece. Mais devagar = acabamento melhor."),
    dict(key="inner_wall_speed", label="Paredes internas", group="Velocidade", type="int", unit="mm/s", min=10, max=300, step=5),
    dict(key="sparse_infill_speed", label="Preenchimento", group="Velocidade", type="int", unit="mm/s", min=10, max=300, step=5),
    dict(key="travel_speed", label="Deslocamento", group="Velocidade", type="int", unit="mm/s", min=50, max=500, step=10),
    # --- Suporte ---
    dict(key="enable_support", label="Gerar suporte", group="Suporte", type="bool",
         help="Cria apoios para partes que ficariam no ar (balanços)."),
    dict(key="support_type", label="Tipo de suporte", group="Suporte", type="enum",
         options=_enum(("normal(auto)", "Normal (automático)"), ("tree(auto)", "Árvore (automático)"))),
    dict(key="support_style", label="Estilo", group="Suporte", type="enum",
         options=_enum(("default", "Padrão"), ("grid", "Grade"), ("snug", "Justo"), ("organic", "Orgânico"),
                       ("tree_slim", "Árvore fina"), ("tree_strong", "Árvore forte"), ("tree_hybrid", "Árvore híbrida")),
         help="Orgânico e Árvore funcionam com o tipo Árvore; Grade e Justo com o tipo Normal."),
    dict(key="support_threshold_angle", label="Ângulo limite", group="Suporte", type="int", unit="°", min=0, max=90, step=5,
         help="Balanços mais inclinados que isso recebem suporte."),
    dict(key="support_on_build_plate_only", label="Só apoiado na mesa", group="Suporte", type="bool",
         help="Não cria suporte em cima da própria peça."),
    # --- Aba e saia ---
    dict(key="brim_type", label="Aba (brim)", group="Aba e saia", type="enum",
         options=_enum(("no_brim", "Sem aba"), ("auto_brim", "Automática"), ("outer_only", "Só por fora"),
                       ("brim_ears", "Orelhas")),
         help="Borda extra na 1ª camada que ajuda peças pequenas ou altas a não descolarem."),
    dict(key="brim_width", label="Largura da aba", group="Aba e saia", type="float", unit="mm", min=0, max=20, step=1),
    dict(key="skirt_loops", label="Voltas da saia", group="Aba e saia", type="int", min=0, max=10, step=1,
         help="Contorno separado da peça para limpar o bico antes de começar."),
    # --- Filamento ---
    dict(key="nozzle_temperature", label="Temperatura do bico", group="Filamento", type="int", unit="°C",
         min=170, max=280, step=5, target="filament"),
    dict(key="nozzle_temperature_initial_layer", label="Bico na 1ª camada", group="Filamento", type="int", unit="°C",
         min=170, max=280, step=5, target="filament"),
    dict(key="hot_plate_temp", label="Temperatura da mesa", group="Filamento", type="int", unit="°C",
         min=0, max=110, step=5, target="filament"),
    dict(key="hot_plate_temp_initial_layer", label="Mesa na 1ª camada", group="Filamento", type="int", unit="°C",
         min=0, max=110, step=5, target="filament"),
    dict(key="fan_max_speed", label="Ventoinha (máx.)", group="Filamento", type="int", unit="%",
         min=0, max=100, step=5, target="filament"),
]
# Campos que so valem quando outro campo booleano esta ligado (o app deixa cinza).
for k in ("support_type", "support_style", "support_threshold_angle", "support_on_build_plate_only"):
    next(f for f in FIELDS if f["key"] == k)["depende"] = "enable_support"
for f in FIELDS:
    f.setdefault("level", "basico")
    f.setdefault("target", "process")
    f.setdefault("help", "")

BY_KEY = {f["key"]: f for f in FIELDS}


def read_value(field, profile):
    """Valor do perfil ja normalizado para o app (numero, bool ou texto)."""
    v = profile.get(field["key"])
    if isinstance(v, list):
        v = v[0] if v else None
    if v is None:
        return None
    t = field["type"]
    try:
        if t == "bool":
            return str(v).lower() in ("1", "true")
        if t == "int":
            return int(float(str(v).rstrip("%")))
        if t in ("float", "percent"):
            return float(str(v).rstrip("%"))
    except ValueError:
        return None
    return str(v)


def to_profile_value(field, value, current):
    """Valida o valor vindo do app e devolve no formato que o Orca espera (lista para filamento)."""
    t = field["type"]
    if t == "bool":
        out = "1" if (value is True or str(value).lower() in ("1", "true")) else "0"
    elif t == "enum":
        allowed = [o["valor"] for o in field["options"]]
        if value not in allowed:
            raise ValueError(f"{field['label']}: opção inválida '{value}'")
        out = value
    else:
        try:
            num = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{field['label']}: valor inválido '{value}'")
        if not field["min"] <= num <= field["max"]:
            raise ValueError(f"{field['label']}: use entre {field['min']} e {field['max']}")
        if t == "int":
            out = str(int(round(num)))
        elif t == "percent":
            out = f"{num:g}%"
        else:
            out = f"{num:g}"
    return [out] if isinstance(current, list) else out


def describe(process_profile, filament_profile, level="basico"):
    levels = {"basico": 1, "intermediario": 2, "avancado": 3}
    maxlvl = levels.get(level, 1)
    fields = []
    for f in FIELDS:
        if levels[f["level"]] > maxlvl:
            continue
        src = filament_profile if f["target"] == "filament" else process_profile
        item = {k: v for k, v in f.items()}
        item["padrao"] = read_value(f, src)
        fields.append(item)
    return {"grupos": GROUPS, "campos": fields}
