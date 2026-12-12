"""Operacoes de malha que a linha de comando do Orca nao oferece (o motor tem, mas so na tela dele).
So biblioteca padrao do Python, para rodar no Termux.

  transform(tris, ops)            escala por eixo e espelho (em volta do centro da peca)
  split(tris)                     divide em partes soltas (pedacos que nao se tocam)
  cut(tris, axis, frac, keep)     corta num plano reto em X, Y ou Z e fecha a face cortada (tampa)
  place_cut_face_down(...)        gira a parte para a face cortada ficar na mesa
  check_closed(tris)              confere se a malha ficou fechada (cada aresta em 2 triangulos, sentidos opostos)

Triangulo = tupla de 9 floats (x1, y1, z1, x2, y2, z2, x3, y3, z3), normal para fora pela regra da mao direita.
"""
import math


class MeshError(Exception):
    pass


# ---------------------------------------------------------------- basico
def bbox(tris):
    xs = [v for t in tris for v in t[0::3]]; ys = [v for t in tris for v in t[1::3]]; zs = [v for t in tris for v in t[2::3]]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def drop_to_bed(tris):
    zmin = min(v for t in tris for v in t[2::3])
    return [tuple(v - zmin if i % 3 == 2 else v for i, v in enumerate(t)) for t in tris]


def volume(tris):
    """Volume com sinal (positivo = normais para fora)."""
    s = 0.0
    for t in tris:
        ax, ay, az, bx, by, bz, cx, cy, cz = t
        s += ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)
    return s / 6.0


def check_closed(tris):
    """Arestas abertas (como o Orca conta): aresta sem o par no sentido oposto."""
    edges = {}
    for t in tris:
        p = (t[0:3], t[3:6], t[6:9])
        for i in range(3):
            a, b = p[i], p[(i + 1) % 3]
            edges[(a, b)] = edges.get((a, b), 0) + 1
    return sum(1 for (a, b), n in edges.items() if edges.get((b, a), 0) != n)


# ---------------------------------------------------------------- escala por eixo e espelho
def transform(tris, ops):
    if not tris:
        return tris
    (x0, y0, z0), (x1, y1, z1) = bbox(tris)
    c = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)
    for op in ops:
        if op["op"] == "scale_xyz":
            s = op["value"]
            tris = [tuple(c[i % 3] + (v - c[i % 3]) * s[i % 3] for i, v in enumerate(t)) for t in tris]
        elif op["op"] == "mirror":
            k = "xyz".index(op["value"])
            out = []
            for t in tris:
                pts = [list(t[3 * i:3 * i + 3]) for i in range(3)]
                for pt in pts:
                    pt[k] = 2 * c[k] - pt[k]
                pts = [pts[0], pts[2], pts[1]]  # espelhar inverte a face: troca a ordem para a normal continuar para fora
                out.append(tuple(v for pt in pts for v in pt))
            tris = out
    return drop_to_bed(tris)


# ---------------------------------------------------------------- partes soltas
def split(tris):
    """Separa em pedacos que nao compartilham nenhum vertice. Maior primeiro."""
    ids = {}
    nid = ids.setdefault
    tv = []
    for t in tris:
        a = nid(t[0:3], len(ids)); b = nid(t[3:6], len(ids)); c = nid(t[6:9], len(ids))
        tv.append((a, b, c))
    parent = list(range(len(ids)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, c in tv:
        ra, rb, rc = find(a), find(b), find(c)
        if rb != ra:
            parent[rb] = ra
        if rc != ra and rc != rb:
            parent[rc] = ra
        elif rc == rb and rb != ra:
            pass
    groups = {}
    for t, (a, _, _) in zip(tris, tv):
        groups.setdefault(find(a), []).append(t)
    if len(groups) == 1:
        return [list(tris)]
    return sorted(groups.values(), key=len, reverse=True)


# ---------------------------------------------------------------- corte reto
def _uv_axes(k):
    # (u, v, k) em ordem de mao direita: anti-horario no plano (u, v) = normal +k
    return {2: (0, 1), 0: (1, 2), 1: (2, 0)}[k]


def _area2(poly):
    s = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]; x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return s / 2.0


def _inside(pt, poly):
    x, y = pt
    c = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]; xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            c = not c
        j = i
    return c


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _bridge_holes(outer, holes):
    """Liga cada furo ao contorno externo (algoritmo de Eberly), devolvendo um poligono simples so.
    outer: lista de indices (anti-horario); holes: listas de indices (horario); P: coordenadas 2D."""
    P = _bridge_holes.P
    poly = list(outer)
    for h in sorted(holes, key=lambda hh: -max(P[i][0] for i in hh)):
        mi = max(range(len(h)), key=lambda j: (P[h[j]][0], -P[h[j]][1]))
        M = P[h[mi]]
        # raio de M para +u: aresta mais proxima cortada
        best, bx, bedge = None, math.inf, None
        n = len(poly)
        for j in range(n):
            a, b = P[poly[j]], P[poly[(j + 1) % n]]
            if (a[1] > M[1]) == (b[1] > M[1]) and not (a[1] == M[1] or b[1] == M[1]):
                continue
            if a[1] == b[1]:
                continue
            t = (M[1] - a[1]) / (b[1] - a[1])
            if t < 0 or t > 1:
                continue
            x = a[0] + t * (b[0] - a[0])
            if x >= M[0] - 1e-12 and x < bx:
                bx, bedge = x, j
        if bedge is None:
            raise MeshError("nao consegui ligar um furo da face cortada")
        j0, j1 = bedge, (bedge + 1) % n
        cand = j0 if P[poly[j0]][0] > P[poly[j1]][0] else j1
        I = (bx, M[1]); Pc = P[poly[cand]]
        # vertices reflexos dentro do triangulo M-I-P: usa o de menor angulo com o raio
        best = cand
        bestang = None
        for j in range(n):
            q = P[poly[j]]
            if j == cand:
                continue
            prev, nxt = P[poly[j - 1]], P[poly[(j + 1) % n]]
            if _cross(prev, q, nxt) >= 0:  # convexo
                continue
            if _point_in_tri(q, M, I, Pc) or _point_in_tri(q, M, Pc, I):
                ang = math.atan2(abs(q[1] - M[1]), q[0] - M[0])
                if bestang is None or ang < bestang or (ang == bestang and q[0] < P[poly[best]][0]):
                    best, bestang = j, ang
        hole_seq = h[mi:] + h[:mi] + [h[mi]]
        poly = poly[:best + 1] + hole_seq + poly[best:]
    return poly


def _point_in_tri(p, a, b, c):
    d1 = _cross(a, b, p); d2 = _cross(b, c, p); d3 = _cross(c, a, p)
    neg = d1 < 0 or d2 < 0 or d3 < 0
    pos = d1 > 0 or d2 > 0 or d3 > 0
    return not (neg and pos)


def _earclip(poly, P):
    """Triangula um poligono simples (anti-horario) por cortes de orelha. Devolve triplas de indices."""
    idx = list(poly)
    out = []
    n = len(idx)
    if n < 3:
        return out
    prev = [(i - 1) % n for i in range(n)]
    nxt = [(i + 1) % n for i in range(n)]
    alive = n
    i = 0
    stall = 0
    def is_convex(i):
        return _cross(P[idx[prev[i]]], P[idx[i]], P[idx[nxt[i]]]) > 1e-12
    reflex = set(j for j in range(n) if not is_convex(j))
    while alive > 3:
        a, b, c = prev[i], i, nxt[i]
        ear = False
        if b not in reflex:
            pa, pb, pc = P[idx[a]], P[idx[b]], P[idx[c]]
            ear = True
            for r in reflex:
                if r in (a, b, c):
                    continue
                q = P[idx[r]]
                if q == pa or q == pb or q == pc:
                    continue
                if _point_in_tri(q, pa, pb, pc):
                    ear = False
                    break
        if ear or stall > alive:  # stall: nenhuma orelha boa (numeros no limite) -> corta assim mesmo
            if _cross(P[idx[a]], P[idx[b]], P[idx[c]]) != 0 or not ear:
                out.append((idx[a], idx[b], idx[c]))
            nxt[a] = c; prev[c] = a
            reflex.discard(b)
            alive -= 1
            for j in (a, c):
                if is_convex(j):
                    reflex.discard(j)
                else:
                    reflex.add(j)
            i = a
            stall = 0
        else:
            i = nxt[i]
            stall += 1
    a, b, c = prev[i], i, nxt[i]
    out.append((idx[a], idx[b], idx[c]))
    return out


def cut(tris, axis, frac, keep="both"):
    """Corta no plano axis = min + frac * (max - min). Devolve (parte_de_baixo, parte_de_cima); a que nao foi
    pedida em keep vem vazia. Cada parte sai fechada: a face cortada e tampada.
    Pecas feitas de varias cascas que se encostam ou se sobrepoem (comum em kits) tambem cortam certo:
    o contorno de cada casca e seguido pelo sentido dos triangulos dela."""
    k = "xyz".index(axis)
    lo, hi = bbox(tris)
    if not 0.0 < frac < 1.0:
        raise MeshError("a posição do corte precisa ficar dentro da peça")
    c = lo[k] + frac * (hi[k] - lo[k])
    lower, upper = _cut_shell(tris, k, c)
    if not lower or not upper:
        raise MeshError("o plano de corte não passa pela peça")
    return (lower if keep in ("both", "lower") else []), (upper if keep in ("both", "upper") else [])


def _cut_shell(tris, k, c):
    vals = sorted(set(t[3 * i + k] for t in tris for i in range(3)))
    for _ in range(20):  # nenhum vertice exatamente no plano (evita casos degenerados)
        if all(abs(v - c) > 1e-6 for v in vals):
            break
        c += 2.3e-6
    ui, vi = _uv_axes(k)
    pts3 = {}      # aresta cortada -> ponto 3D (o mesmo para os dois triangulos vizinhos)
    out_edges = {}  # ponto -> pontos seguintes no contorno (sentido: material de baixo a esquerda, visto de +k)
    below, above = [], []

    def ipoint(a, b):
        key = (a, b) if a < b else (b, a)
        p = pts3.get(key)
        if p is None:
            a_, b_ = key
            da, db = a_[k] - c, b_[k] - c
            t = da / (da - db)
            p = [a_[i] + t * (b_[i] - a_[i]) for i in range(3)]
            p[k] = c
            p = tuple(p)
            pts3[key] = p
        return p

    for t in tris:
        P3 = (t[0:3], t[3:6], t[6:9])
        d = [p[k] - c for p in P3]
        if d[0] < 0 and d[1] < 0 and d[2] < 0:
            below.append(t); continue
        if d[0] > 0 and d[1] > 0 and d[2] > 0:
            above.append(t); continue
        poly_b, poly_a, is_cut = [], [], []
        for i in range(3):
            p, q = P3[i], P3[(i + 1) % 3]
            if d[i] < 0:
                poly_b.append(p); is_cut.append(False)
            else:
                poly_a.append(p)
            if (d[i] < 0) != (d[(i + 1) % 3] < 0):
                x = ipoint(p, q)
                poly_b.append(x); poly_a.append(x); is_cut.append(True)
        for poly, dest in ((poly_b, below), (poly_a, above)):
            for j in range(1, len(poly) - 1):  # leque (poligono convexo, mesma ordem = mesma normal)
                dest.append(poly[0] + poly[j] + poly[j + 1])
        # na parte de baixo, a aresta do corte aparece como (a -> b) entre dois pontos cortados seguidos;
        # a tampa (normal +k) precisa percorre-la ao contrario: b -> a
        n = len(poly_b)
        for j in range(n):
            if is_cut[j] and is_cut[(j + 1) % n]:
                a, b = poly_b[j], poly_b[(j + 1) % n]
                out_edges.setdefault(b, []).append(a)
                break

    # contornos: segue as arestas no sentido certo; onde duas cascas se encostam (ponto com 2 saidas),
    # vira o mais possivel para a esquerda, para cada casca fechar o seu proprio contorno
    def uv(p):
        return (p[ui], p[vi])
    used = {p: [False] * len(v) for p, v in out_edges.items()}
    loops = []
    for start, outs in out_edges.items():
        for oi in range(len(outs)):
            if used[start][oi]:
                continue
            loop = [start]; used[start][oi] = True
            prev, cur = start, outs[oi]
            guard = 0
            while cur != start:
                loop.append(cur)
                cand = [(j, q) for j, q in enumerate(out_edges.get(cur, [])) if not used[cur][j]]
                if not cand:
                    raise MeshError("a malha tem furos na altura do corte. Use Reparar antes de cortar.")
                if len(cand) > 1:
                    pu, cu = uv(prev), uv(cur)
                    h = math.atan2(cu[1] - pu[1], cu[0] - pu[0])
                    def turn(q):
                        qu = uv(q[1])
                        a = math.atan2(qu[1] - cu[1], qu[0] - cu[0]) - h
                        while a <= -math.pi: a += 2 * math.pi
                        while a > math.pi: a -= 2 * math.pi
                        return a if q[1] != prev else -10.0  # voltar pelo mesmo caminho so em ultimo caso
                    j, q = max(cand, key=turn)
                else:
                    j, q = cand[0]
                used[cur][j] = True
                prev, cur = cur, q
                guard += 1
                if guard > 4 * len(out_edges) + 10:
                    raise MeshError("contorno do corte inválido")
            if len(loop) >= 3:
                loops.append(loop)
    if not loops:
        raise MeshError("o plano de corte não passa pela peça")

    # tampa: contornos anti-horarios (externos) com os horarios (furos) dentro deles
    allpts = []
    index = {}
    polys = []
    for lp in loops:
        pl = []
        for p in lp:
            pl.append(len(allpts)); allpts.append(p)  # cada contorno com os seus indices (pontos podem se repetir)
        polys.append(pl)
    P2 = [uv(p) for p in allpts]
    pts2 = [[P2[i] for i in pl] for pl in polys]
    areas = [_area2(pp) for pp in pts2]
    outers = [i for i, a in enumerate(areas) if a > 0]
    holes_of = {i: [] for i in outers}
    for h, a in enumerate(areas):
        if a >= 0:
            continue
        mine = set(map(tuple, pts2[h]))
        best = None
        for o in outers:
            others = set(map(tuple, pts2[o]))
            probe = next((q for q in pts2[h] if q not in others), None)
            if probe is not None and _inside(probe, pts2[o]) and (best is None or areas[o] < areas[best]):
                best = o
        if best is None:
            raise MeshError("a malha tem faces invertidas na altura do corte. Use Reparar antes de cortar.")
        holes_of[best].append(polys[h])
    cap = []
    _bridge_holes.P = P2
    for o in outers:
        merged = _bridge_holes(polys[o], holes_of[o]) if holes_of[o] else polys[o]
        cap += _earclip(merged, P2)
    cap_b = [allpts[i] + allpts[j] + allpts[l] for i, j, l in cap]          # normal +k: para fora da parte de baixo
    cap_a = [allpts[i] + allpts[l] + allpts[j] for i, j, l in cap]          # invertida: para fora da parte de cima
    return below + cap_b, above + cap_a


def place_cut_face_down(tris, axis, part):
    """Gira a parte para a face cortada encostar na mesa. part = 'lower' (face cortada aponta +eixo)
    ou 'upper' (aponta -eixo)."""
    k = "xyz".index(axis)
    sign = 1 if part == "lower" else -1  # direcao da normal da face cortada
    # rotacao que leva (sign * eixo k) para (0, 0, -1)
    if k == 2:
        rot = (lambda x, y, z: (x, -y, -z)) if sign == 1 else (lambda x, y, z: (x, y, z))
    elif k == 0:
        rot = (lambda x, y, z: (z, y, -x)) if sign == 1 else (lambda x, y, z: (-z, y, x))
    else:
        rot = (lambda x, y, z: (x, z, -y)) if sign == 1 else (lambda x, y, z: (x, -z, y))
    out = [tuple(v for i in range(3) for v in rot(*t[3 * i:3 * i + 3])) for t in tris]
    return drop_to_bed(out)
