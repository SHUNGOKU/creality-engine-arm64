#!/usr/bin/env python3
"""Gera orca_msgs.json: mensagens do motor do Orca (src/libslic3r) com a traducao pt_BR oficial.
O Orca pela linha de comando escreve avisos em ingles; a API traduz com esta tabela.
Uso: gen_orca_msgs.py <pasta do fonte do Orca> <saida.json>"""
import json, pathlib, re, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from gen_orca_schema import parse_po, unescape, strip_comments, STR

root, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
tr = {unescape(k): unescape(v) for k, v in
      parse_po((root / "localization/i18n/pt_BR/OrcaSlicer_pt_BR.po").read_text(encoding="utf-8")).items()}
CALL = re.compile(r'\b(?:_u8L|_L|L|_)\(\s*((?:"(?:[^"\\]|\\.)*"\s*)+)\)')
msgs = {}
for f in sorted((root / "src/libslic3r").rglob("*.[ch]pp")):
    src = strip_comments(f.read_text(encoding="utf-8", errors="replace"))
    for m in CALL.finditer(src):
        raw = unescape("".join(STR.findall(m.group(1))))
        if raw in tr and len(raw) > 3:
            msgs[raw] = tr[raw]
out.write_text(json.dumps(msgs, ensure_ascii=False, indent=0), encoding="utf-8")
print(len(msgs), "mensagens traduzidas")
