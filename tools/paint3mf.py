"""3MF simples com pintura de suporte/costura no formato do Orca (atributos paint_supports / paint_seam por
triangulo, codificados como o TriangleSelector do Orca). Usado pelos testes; o app gera o mesmo formato."""
import zipfile

CT = ('<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')

def leaf(state):
    """Triangulo inteiro (sem divisao): 0 nada, 1 forcar, 2 bloquear -> '', '4', '8'."""
    return "" if state == 0 else "%X" % (state << 2)

def encode(node):
    """node = estado (0/1/2) ou lista de 4 filhos [c0, c1, c2, c3] (divisao nos meios dos 3 lados, como o Orca).
    Os nibbles sao gravados do ultimo para o primeiro (o Orca inverte a string)."""
    nib = []
    def ser(n):
        if isinstance(n, list):
            nib.append(3)              # 3 lados divididos, lado especial 0
            for c in reversed(n):      # filhos em ordem inversa (compatibilidade com o PrusaSlicer 2.3.1)
                ser(c)
        else:
            nib.append(n << 2)
    ser(node)
    if all(x == 0 for x in nib):
        return ""
    return "".join("%X" % x for x in reversed(nib))

def write(path, verts, tris, supports=None, seam=None):
    """verts: [(x,y,z)], tris: [(a,b,c)], supports/seam: {indice_do_triangulo: string}."""
    supports, seam = supports or {}, seam or {}
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
           'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">',
           '<resources><object id="1" type="model"><mesh><vertices>']
    out += ['<vertex x="%.6g" y="%.6g" z="%.6g"/>' % v for v in verts]
    out.append('</vertices><triangles>')
    for i, (a, b, c) in enumerate(tris):
        extra = ""
        if supports.get(i): extra += ' paint_supports="%s"' % supports[i]
        if seam.get(i): extra += ' paint_seam="%s"' % seam[i]
        out.append('<triangle v1="%d" v2="%d" v3="%d"%s/>' % (a, b, c, extra))
    out.append('</triangles></mesh></object></resources><build><item objectid="1"/></build></model>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("3D/3dmodel.model", "".join(out))
