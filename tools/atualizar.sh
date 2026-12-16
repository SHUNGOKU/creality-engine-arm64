#!/bin/bash
# Atualiza os scripts do motor (dentro do Ubuntu do Termux) para a versao pedida pelo app.
# Uso: bash atualizar.sh <commit>
# Baixa tudo numa pasta temporaria, confere se o Python compila e so entao substitui.
set -e
REF="${1:?informe o commit}"
BASE="https://raw.githubusercontent.com/SHUNGOKU/creality-engine-arm64/$REF/tools"
FILES="slice_api.py settings_schema.py mesh_ops.py presets.py calib.py orca_options.py orca_schema.json orca_msgs.json flatten_profile.py quickslice.py make_cube.py stl_info.py atualizar.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "[atualizar] versao $REF"
for f in $FILES; do
  wget -q -O "$TMP/$f" "$BASE/$f" || { echo "[atualizar] falha ao baixar $f"; exit 1; }
done
for f in $FILES; do
  case "$f" in
    *.py) python3 -m py_compile "$TMP/$f" || { echo "[atualizar] $f com erro, nada foi trocado"; exit 1; } ;;
    *.json) python3 -c "import json,sys;json.load(open(sys.argv[1]))" "$TMP/$f" || { echo "[atualizar] $f com erro, nada foi trocado"; exit 1; } ;;
  esac
done
mkdir -p ~/tools
cp "$TMP"/*.py "$TMP"/*.sh "$TMP"/*.json ~/tools/
echo "$REF" > ~/tools/VERSAO
echo "[atualizar] ok"
