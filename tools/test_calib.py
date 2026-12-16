#!/usr/bin/env python3
"""Calibracoes (entrega 3) com o Orca real. Uso: test_calib.py <token>"""
import json, re, sys, time, urllib.request
TOK = sys.argv[1]; BASE = "http://127.0.0.1:8765"; falhas = 0
def check(name, ok, info=""):
    global falhas
    print(("OK    " if ok else "FALHA ") + name, info); falhas += 0 if ok else 1
def req(path, body=None):
    r = urllib.request.Request(BASE + path, data=body, method="POST" if body is not None else "GET",
                               headers={"X-Token": TOK, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=900) as h: return h.read()
    except urllib.error.HTTPError as e: return e.read()
def run(body):
    r = json.loads(req("/calib/temp", json.dumps(body).encode()))
    if not r.get("ok"): return r, ""
    while True:
        st = json.loads(req(f"/jobs/{r['job']}"))
        if st.get("estado") in ("pronto", "erro", "cancelado"): break
        time.sleep(1)
    res = st.get("resultado") or {}
    return r, (req(f"/gcode/{r['job']}").decode("utf-8", "replace") if res.get("ok") else json.dumps(res)[:800])

r, g = run({"inicio": 230, "fim": 190})
check("torre 230 → 190: fatiou", bool(g) and g.startswith(";") or "G1" in g, str(r)[:300] if not g else f"altura {r.get('altura_mm')} mm")
z, temps, maxz, types = 0.0, [], 0.0, set()
for l in g.splitlines():
    if l.startswith(";TYPE:"): types.add(l[6:].strip())
    c = l.split(";")[0]
    m = re.search(r"\bZ(-?[\d.]+)", c)
    if c.startswith(("G1", "G0")) and m: z = float(m.group(1))
    if c.startswith(("G1", "G0")) and re.search(r"\bE[\d.]", c) and re.search(r"[XY]", c): maxz = max(maxz, z)
    m = re.match(r"M10[49] S(\d+)", c)
    if m: temps.append((round(z, 2), int(m.group(1))))
seq = [t for _, t in temps if t >= 150]
want = list(range(230, 185, -5))
dedup = [t for i, t in enumerate(seq) if i == 0 or t != seq[i - 1]]
check("altura da torre = 9 blocos de 10 mm", abs(maxz - 90) < 1.0, f"{maxz:.2f} mm")
check("temperaturas em ordem: 230, 225, … 190", dedup[-len(want):] == want, dedup)
changes = [(z_, t) for z_, t in temps if 150 <= t < 230]  # (o M104 S0 do fim nao conta)
ok = all(abs(z_ - ((230 - t) // 5) * 10) < 0.7 for z_, t in changes)
check("cada troca no começo do seu bloco (z ≈ bloco × 10 mm)", ok and len(changes) >= 8, changes[:9])
check("borda (brim) como no Orca", "Brim" in types or "brim" in str(types).lower(), sorted(types))
r2 = json.loads(req("/calib/temp", json.dumps({"inicio": 190, "fim": 230}).encode()))
check("faixa invertida: erro claro", not r2.get("ok") and "°C" in r2.get("erro", ""), r2)
print("FALHAS:", falhas); sys.exit(1 if falhas else 0)
