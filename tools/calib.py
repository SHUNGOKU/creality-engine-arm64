"""Calibracoes do Orca pela linha de comando, sem modificar o motor.

O Orca de PC monta cada teste na tela (Plater::calib_*) e manda o fatiador trocar valores durante a impressao.
A linha de comando nao tem esses modos, entao aqui montamos o mesmo teste com o que o Orca le de um 3MF:
  - o modelo do proprio Orca (resources/calib/...), cortado como ele corta;
  - os mesmos ajustes que ele aplica (borda, camada, etc.);
  - as trocas por altura como "G-code personalizado por camada" (Metadata/custom_gcode_per_layer.xml),
    que o proprio Orca insere no G-code na camada certa.

Torre de temperatura (Plater::calib_temp): blocos de 10 mm, 5 graus por bloco; o modelo comeca em 500 graus
no bloco de baixo, e o Orca corta em cima (fim) e embaixo (inicio).
"""
import pathlib
import zipfile

import mesh_ops

BLOCK_H = 10.0
STEP = 5
BED_CENTER = (110.0, 110.0)


def find_calib_dir(resources, exe):
    for c in (pathlib.Path(resources) / "calib", pathlib.Path(exe).parent / "resources" / "calib",
              pathlib.Path(exe).parent.parent / "resources" / "calib"):
        if c.is_dir():
            return c
    return None


def _cut_at(tris, height, keep):
    lo, hi = mesh_ops.bbox(tris)
    total = hi[2] - lo[2]
    if height <= 0 or height >= total:
        return tris
    lower, upper = mesh_ops.cut(tris, "z", height / total, keep)
    return lower if keep == "lower" else upper


def tower_stl(engine, calib_dir):
    """O Orca guarda a torre comprimida (temperature_tower.drc, Draco). O proprio Orca converte para STL
    (--export-stl) uma vez; a copia fica guardada."""
    import shutil, subprocess
    plain = calib_dir / "temperature_tower" / "temperature_tower.stl"
    if plain.exists():
        return plain
    cache = engine.workdir / "calib" / "temperature_tower.stl"
    if cache.exists():
        return cache
    drc = calib_dir / "temperature_tower" / "temperature_tower.drc"
    if not drc.exists():
        raise ValueError("o modelo da torre de temperatura do Orca não foi encontrado")
    out = engine.workdir / "calib" / "conv"
    shutil.rmtree(out, ignore_errors=True); out.mkdir(parents=True)
    cmd = [str(engine.exe), "--export-stl", "--outputdir", str(out), str(drc)]
    if shutil.which("xvfb-run"):
        cmd = ["xvfb-run", "-a"] + cmd
    with engine.lock:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    stls = sorted(out.rglob("*.stl"))
    if not stls:
        raise ValueError("o Orca não converteu a torre: " + (r.stdout + r.stderr)[-300:])
    shutil.copy(stls[0], cache)
    return cache


def temp_tower(stl_path, start, end, layer_h=0.2):
    """Triangulos da torre (start = bloco de baixo, end = bloco de cima) e as trocas de temperatura."""
    start, end = int(round(start)), int(round(end))
    if not (150 <= end < start <= 350) or (start - end) % STEP:
        raise ValueError("a torre vai do mais quente (embaixo) ao mais frio (em cima), de 5 em 5 °C, entre 150 e 350 °C")
    from slice_api import read_stl_triangles
    tris = read_stl_triangles(stl_path)
    tris = mesh_ops.drop_to_bed(tris)
    eps = 1e-3
    tris = _cut_at(tris, ((500 - end) // STEP + 1) * BLOCK_H - eps, "lower")   # corta em cima (como o Orca)
    tris = mesh_ops.drop_to_bed(tris)
    tris = _cut_at(tris, ((500 - start) // STEP) * BLOCK_H + eps, "upper")     # corta embaixo
    tris = mesh_ops.drop_to_bed(tris)
    lo, hi = mesh_ops.bbox(tris)
    dx, dy = BED_CENTER[0] - (lo[0] + hi[0]) / 2, BED_CENTER[1] - (lo[1] + hi[1]) / 2
    tris = [tuple(v + (dx if i % 3 == 0 else dy if i % 3 == 1 else 0.0) for i, v in enumerate(t)) for t in tris]
    blocks = (start - end) // STEP + 1
    # troca de temperatura na primeira camada de cada bloco, como o modo de calibracao do Orca
    changes = [(round(k * BLOCK_H + layer_h, 4), start - k * STEP) for k in range(1, blocks)]
    overrides = {
        "nozzle_temperature_initial_layer": start, "nozzle_temperature": start,
        "layer_height": layer_h, "initial_layer_print_height": layer_h,
        "brim_type": "outer_only", "brim_width": 5.0, "brim_object_gap": 0.0,
        "alternate_extra_wall": False, "seam_slope_type": "none", "overhang_reverse": False,
        "precise_z_height": False, "enable_wrapping_detection": False, "resonance_avoidance": False,
    }
    return tris, changes, overrides, hi[2] - lo[2]


CT = ('<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
      '<Default Extension="xml" ContentType="application/xml"/></Types>')
RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')


def write_3mf(path, tris, gcode_changes=()):
    """Um objeto (vertices juntados) + G-code personalizado por altura: [(top_z, "M104 S225"), ...]."""
    index, verts, faces = {}, [], []
    for t in tris:
        f = []
        for k in range(3):
            v = (t[3 * k], t[3 * k + 1], t[3 * k + 2])
            if v not in index:
                index[v] = len(verts); verts.append(v)
            f.append(index[v])
        faces.append(f)
    body = ['<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources><object id="1" type="model"><mesh><vertices>']
    body += ['<vertex x="%.6f" y="%.6f" z="%.6f"/>' % v for v in verts]
    body.append("</vertices><triangles>")
    body += ['<triangle v1="%d" v2="%d" v3="%d"/>' % tuple(f) for f in faces]
    body.append('</triangles></mesh></object></resources><build><item objectid="1"/></build></model>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("3D/3dmodel.model", "".join(body))
        if gcode_changes:
            layers = "".join('<layer top_z="%s" type="4" extruder="1" color="" extra="%s" gcode="%s"/>' % (z_, g, g)
                             for z_, g in gcode_changes)
            z.writestr("Metadata/custom_gcode_per_layer.xml",
                       '<?xml version="1.0" encoding="utf-8"?>\n<custom_gcodes_per_layer><plate><plate_info id="1"/>'
                       + layers + '<mode value="SingleExtruder"/></plate></custom_gcodes_per_layer>')
