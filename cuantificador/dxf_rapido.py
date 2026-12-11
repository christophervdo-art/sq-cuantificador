"""Lector rápido de DXF de texto (ASCII), solo con lo que usa el Cuantificador.

ezdxf arma en memoria todo el dibujo (en Laguna Villas, 520 mil vértices de polilíneas viejas dentro de bloques) y
tarda ~80 % de la carga. Aquí se recorre el archivo una vez, se guardan solo las entidades que dibujan líneas, los
textos, las inserciones y los contornos, y la geometría (arcos, elipses, splines, sistemas de coordenadas) se
calcula con las mismas funciones matemáticas de ezdxf. Si el archivo es binario o trae algo que no se entiende,
`leer()` lanza `NoSoportado` y el lector normal (ezdxf completo) toma el relevo.

Nunca modifica el archivo original: solo lo lee.
"""
from __future__ import annotations

import math

from ezdxf.math import (OCS, BSpline, ConstructionEllipse, Matrix44, Vec3, bulge_to_arc,
                        fit_points_to_cad_cv)
from ezdxf.tools.text import plain_mtext

TOL = 0.01  # máxima distancia entre la curva y sus segmentos (la misma que usa ezdxf al descomponer)
Z = Vec3(0, 0, 1)

# entidades que se guardan; las demás se saltan sin leerlas
QUIERO = {"LINE", "LWPOLYLINE", "POLYLINE", "VERTEX", "SEQEND", "ARC", "CIRCLE", "ELLIPSE", "SPLINE", "INSERT",
          "TEXT", "MTEXT", "HATCH", "DIMENSION", "LEADER", "SOLID", "TRACE", "3DFACE", "ATTRIB", "POINT",
          "ATTDEF", "WIPEOUT", "IMAGE", "MLINE", "MLEADER", "MULTILEADER", "MESH", "ACAD_TABLE", "REGION",
          "3DSOLID", "BODY", "HELIX", "RAY", "XLINE", "SHAPE", "VIEWPORT", "OLE2FRAME", "UNDERLAY",
          "PDFUNDERLAY", "DWFUNDERLAY", "DGNUNDERLAY", "TOLERANCE", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION",
          "SURFACE", "PLANESURFACE", "EXTRUDEDSURFACE", "LOFTEDSURFACE", "REVOLVEDSURFACE", "SWEPTSURFACE",
          "ACAD_PROXY_ENTITY", "SECTION", "OLEFRAME", "MPOLYGON"}
# dibujan muros y este lector no las sabe dibujar: si aparecen, se usa ezdxf completo
NO_SE: set = set()
# no dibujan líneas para el Cuantificador (texto, rellenos, imágenes, sólidos 3D…)
SIN_LINEAS = {"TEXT", "MTEXT", "ATTRIB", "ATTDEF", "HATCH", "SOLID", "IMAGE", "WIPEOUT", "POINT", "VIEWPORT",
              "REGION", "3DSOLID", "BODY", "RAY", "XLINE", "OLE2FRAME", "OLEFRAME", "UNDERLAY", "PDFUNDERLAY",
              "DWFUNDERLAY", "DGNUNDERLAY", "SURFACE", "PLANESURFACE", "EXTRUDEDSURFACE", "LOFTEDSURFACE",
              "REVOLVEDSURFACE", "SWEPTSURFACE", "ACAD_PROXY_ENTITY", "SECTION"}


class NoSoportado(Exception):
    pass


class Ent:
    """Una entidad: su tipo y sus pares (código, valor en bytes). POLYLINE guarda sus VERTEX en `hijos`."""
    __slots__ = ("tipo", "tags", "hijos")

    def __init__(self, tipo: str, tags: list):
        self.tipo = tipo
        self.tags = tags
        self.hijos: list = []

    def get(self, code: int, default=None):
        for c, v in self.tags:
            if c == code:
                return v
        return default

    def f(self, code: int, default: float = 0.0) -> float:
        v = self.get(code)
        return float(v) if v is not None else default

    def i(self, code: int, default: int = 0) -> int:
        v = self.get(code)
        return int(v) if v is not None else default

    def s(self, code: int, default: str = "") -> str:
        v = self.get(code)
        return _txt(v) if v is not None else default

    def capa(self) -> str:
        return self.s(8, "0")

    def color(self) -> int:
        return self.i(62, 256)

    def extrusion(self) -> Vec3:
        return Vec3(self.f(210, 0.0), self.f(220, 0.0), self.f(230, 1.0))

    def punto(self, code: int = 10) -> Vec3:
        return Vec3(self.f(code), self.f(code + 10), self.f(code + 20))


_COD = "utf-8"


def _txt(v: bytes) -> str:
    try:
        return v.decode(_COD)
    except UnicodeDecodeError:
        return v.decode("cp1252", errors="replace")


class Doc:
    def __init__(self):
        self.version = "AC1009"
        self.unidades = 0
        self.msp: list[Ent] = []
        self.bloques: dict[str, tuple[Vec3, list[Ent]]] = {}
        self.desconocidas: set[str] = set()
        self.estilos_ml: dict[str, Ent] = {}  # MLINESTYLE por nombre y por handle


def leer(ruta: str) -> Doc:
    global _COD
    with open(ruta, "rb") as fh:
        datos = fh.read()
    if datos[:22] == b"AutoCAD Binary DXF\r\n\x1a\x00":
        raise NoSoportado("DXF binario")
    L = datos.split(b"\n")
    del datos
    L[0::2] = [x.strip() for x in L[0::2]]  # los códigos, una sola vez; los valores conservan sus espacios
    n = len(L) - 1
    doc = Doc()
    i = 0
    seccion = None
    bloque = None  # (nombre, base, entidades)
    padre = None   # POLYLINE (espera VERTEX) o INSERT con atributos (espera ATTRIB)
    _COD = "utf-8"
    while i < n:
        codigo = L[i]
        if codigo != b"0":
            i += 2
            continue
        tipo = L[i + 1].strip().decode("ascii", "replace")
        i += 2
        if tipo == "SECTION":
            seccion = L[i + 1].strip().decode("ascii", "replace") if L[i] == b"2" else None
            i += 2
            continue
        if tipo == "ENDSEC":
            seccion = None
            continue
        if tipo == "EOF":
            break
        if seccion == "HEADER" and tipo != "SECTION":
            continue
        if seccion == "OBJECTS" and tipo == "MLINESTYLE":
            tags = []
            while i < n and L[i] != b"0":
                tags.append((int(L[i]), L[i + 1].rstrip(b"\r")))
                i += 2
            est = Ent(tipo, tags)
            doc.estilos_ml[est.s(2).upper()] = est
            doc.estilos_ml["#" + est.s(5).upper()] = est
            continue
        if seccion not in ("ENTITIES", "BLOCKS") and seccion != "HEADER":
            # TABLES, OBJECTS, CLASSES…: se salta hasta el siguiente 0
            while i < n and L[i] != b"0":
                i += 2
            continue
        quiero = tipo in QUIERO or tipo in ("BLOCK", "ENDBLK")
        tags = []
        if quiero:
            while i < n:
                c = L[i]
                if c == b"0":
                    break
                tags.append((int(c), L[i + 1].rstrip(b"\r")))
                i += 2
        else:
            while i < n and L[i] != b"0":
                i += 2
        if not quiero:
            doc.desconocidas.add(tipo)
            padre = None
            continue
        if tipo in NO_SE:
            raise NoSoportado(tipo)
        e = Ent(tipo, tags)
        if tipo == "BLOCK":
            bloque = (e.s(2), e.punto(10), [])
            padre = None
            continue
        if tipo == "ENDBLK":
            if bloque is not None:
                doc.bloques[bloque[0]] = (bloque[1], bloque[2])
            bloque = None
            padre = None
            continue
        if tipo in ("VERTEX", "ATTRIB", "SEQEND"):
            if tipo == "VERTEX" and padre is not None and padre.tipo == "POLYLINE":
                padre.hijos.append(e)
            elif tipo == "SEQEND":
                padre = None
            continue
        if seccion == "ENTITIES":
            if e.i(67) == 1:  # espacio papel
                padre = e if tipo in ("POLYLINE", "INSERT") else None
                e = None
            elif bloque is None:
                doc.msp.append(e)
        elif bloque is not None:
            bloque[2].append(e)
        padre = e if (e is not None and tipo in ("POLYLINE", "INSERT")) else None
    _encabezado(doc, L)
    return doc


def _encabezado(doc: Doc, L: list) -> None:
    """$ACADVER y $INSUNITS (están al principio del archivo)."""
    for k in range(0, min(len(L) - 3, 20000), 2):
        v = L[k + 1].strip()
        if v == b"$ACADVER":
            doc.version = L[k + 3].strip().decode("ascii", "replace")
        elif v == b"$INSUNITS":
            try:
                doc.unidades = int(L[k + 3])
            except ValueError:
                pass
        elif v == b"ENDSEC":
            break


# ---------- geometría (en coordenadas del dibujo o del bloque) ----------

def _arco_pts(c: Vec3, r: float, a0: float, a1: float) -> list[Vec3]:
    """Arco en el plano (ángulos en grados, a0 → a1 en sentido antihorario)."""
    barrido = (a1 - a0) % 360.0
    if barrido == 0 and a1 != a0:
        barrido = 360.0
    if r <= 0:
        return []
    paso = 2 * math.acos(max(-1.0, 1 - TOL / r)) if r > TOL else math.pi
    k = max(2, int(math.ceil(math.radians(barrido) / max(paso, 1e-6))))
    k = min(k, 2000)
    return [Vec3(c.x + r * math.cos(math.radians(a0 + barrido * j / k)), c.y + r * math.sin(math.radians(a0 + barrido * j / k)), c.z)
            for j in range(k + 1)]


def _bulge_pts(p0, p1, b) -> list:
    """Puntos intermedios de un tramo con bulge (sin p0, con p1)."""
    if not b:
        return [p1]
    try:
        centro, ai, af, r = bulge_to_arc(p0, p1, b)
    except Exception:
        return [p1]
    pts = _arco_pts(Vec3(centro.x, centro.y, 0), r, math.degrees(ai), math.degrees(af))
    if b < 0:
        pts = pts[::-1]
    return [(q.x, q.y) for q in pts[1:-1]] + [p1]


def _con_bulges(vs: list, cerrada: bool) -> list:
    """vs = [(x, y, bulge)] → puntos aplanados."""
    if not vs:
        return []
    out = [(vs[0][0], vs[0][1])]
    m = len(vs) if cerrada else len(vs) - 1
    for k in range(m):
        x0, y0, b = vs[k]
        x1, y1, _ = vs[(k + 1) % len(vs)]
        out.extend(_bulge_pts((x0, y0), (x1, y1), b))
    return out


def _es_z(v: Vec3) -> bool:
    return abs(v.x) < 1e-9 and abs(v.y) < 1e-9 and v.z > 0


def _a_wcs(pts2: list, extr: Vec3, elev: float = 0.0) -> list:
    if _es_z(extr):
        return [(p[0], p[1]) for p in pts2]
    ocs = OCS(extr)
    return [(q.x, q.y) for q in (ocs.to_wcs(Vec3(p[0], p[1], elev)) for p in pts2)]


def _lw_vertices(e: Ent) -> list:
    vs = []
    x = None
    for c, v in e.tags:
        if c == 10:
            if x is not None:
                vs.append([x, y, b])
            x, y, b = float(v), 0.0, 0.0
        elif c == 20 and x is not None:
            y = float(v)
        elif c == 42 and x is not None:
            b = float(v)
    if x is not None:
        vs.append([x, y, b])
    return vs


def lw_puntos(e: Ent) -> tuple[list, bool]:
    vs = _lw_vertices(e)
    cerrada = bool(e.i(70) & 1)
    return _a_wcs(_con_bulges(vs, cerrada), e.extrusion(), e.f(38)), cerrada


def poly_puntos(e: Ent) -> tuple[list, bool, bool]:
    """(puntos, cerrada, es_2d). Las mallas (polyface/mesh) regresan sin puntos."""
    fl = e.i(70)
    cerrada = bool(fl & 1)
    if fl & (16 | 64):
        return [], cerrada, False
    vs = [[v.f(10), v.f(20), v.f(42)] for v in e.hijos if not (v.i(70) & 16)]  # sin puntos de control de spline
    if fl & 8:  # 3D: coordenadas del dibujo, sin bulge
        return [(v[0], v[1]) for v in vs] + ([(vs[0][0], vs[0][1])] if cerrada and vs else []), cerrada, False
    pts = _con_bulges(vs, cerrada)
    if cerrada and pts and pts[0] != pts[-1] and not vs[-1][2]:
        pts.append(pts[0])
    return _a_wcs(pts, e.extrusion(), e.f(30)), cerrada, True


def _lw_cerrado(pts: list, cerrada: bool) -> list:
    if cerrada and pts and pts[0] != pts[-1]:
        return pts + [pts[0]]
    return pts


def _spline(e: Ent) -> list:
    grado = e.i(71, 3)
    nudos = [float(v) for c, v in e.tags if c == 40]
    pesos = [float(v) for c, v in e.tags if c == 41]
    ctrl = _pts3(e, 10)
    fit = _pts3(e, 11)
    try:
        if len(ctrl) > grado:
            sp = BSpline(ctrl, order=grado + 1, knots=nudos if len(nudos) == len(ctrl) + grado + 1 else None,
                         weights=pesos if len(pesos) == len(ctrl) else None)
        elif len(fit) >= 2:
            sp = fit_points_to_cad_cv(fit)
        else:
            return []
        return [(v.x, v.y) for v in sp.flattening(TOL)]
    except Exception:
        return [(p.x, p.y) for p in (ctrl or fit)]


def _pts3(e: Ent, code: int) -> list[Vec3]:
    out = []
    x = None
    for c, v in e.tags:
        if c == code:
            if x is not None:
                out.append(Vec3(x, y, z))
            x, y, z = float(v), 0.0, 0.0
        elif c == code + 10 and x is not None:
            y = float(v)
        elif c == code + 20 and x is not None:
            z = float(v)
    if x is not None:
        out.append(Vec3(x, y, z))
    return out


def lineas_de(e: Ent, estilos: dict | None = None) -> list[list]:
    """Polilíneas (listas de puntos) que dibuja una entidad simple, en sus coordenadas."""
    t = e.tipo
    if t == "LINE":
        return [[(e.f(10), e.f(20)), (e.f(11), e.f(21))]]
    if t == "LWPOLYLINE":
        if e.get(43) not in (None, b"0", b"0.0") and e.f(43) > 0:
            pass  # con ancho: ezdxf la dibuja como malla; aquí se toma su línea de centro
        pts, cerrada = lw_puntos(e)
        return [_lw_cerrado(pts, cerrada)]
    if t == "POLYLINE":
        fl = e.i(70)
        if fl & 64:  # malla de caras: se dibujan los lados de cada cara
            vs = [v for v in e.hijos]
            pos = [(v.f(10), v.f(20)) for v in vs if v.i(70) & 64]
            out = []
            for v in vs:
                if v.i(70) & 128 and not v.i(70) & 64:
                    idx = [abs(v.i(c)) for c in (71, 72, 73, 74) if v.i(c)]
                    cara = [pos[k - 1] for k in idx if 0 < k <= len(pos)]
                    if len(cara) >= 2:
                        out.append(cara + [cara[0]])
            return out
        if fl & 16:
            raise NoSoportado("malla de polilínea")
        pts, cerrada, _ = poly_puntos(e)
        return [pts]
    if t in ("CIRCLE", "ARC"):
        c = e.punto(10)
        r = e.f(40)
        a0, a1 = (0.0, 360.0) if t == "CIRCLE" else (e.f(50), e.f(51))
        pts = _arco_pts(Vec3(c.x, c.y, 0), r, a0, a1)
        return [_a_wcs([(q.x, q.y) for q in pts], e.extrusion(), c.z)]
    if t == "ELLIPSE":
        try:
            el = ConstructionEllipse(center=e.punto(10), major_axis=e.punto(11), extrusion=e.extrusion(),
                                     ratio=e.f(40, 1.0), start_param=e.f(41, 0.0), end_param=e.f(42, math.tau))
            return [[(v.x, v.y) for v in el.flattening(TOL)]]
        except Exception:
            return []
    if t == "SPLINE":
        return [_spline(e)]
    if t == "MLINE":
        return mline(e, estilos)
    if t == "LEADER":
        return [[(p.x, p.y) for p in _pts3(e, 10)]]
    if t in ("TRACE", "3DFACE"):
        q = [(e.f(c), e.f(c + 10)) for c in (10, 11, 12, 13)]
        orden = [q[0], q[1], q[2], q[3]] if t == "3DFACE" else [q[0], q[1], q[3], q[2]]
        if t == "TRACE":
            orden = _a_wcs(orden, e.extrusion(), e.f(30))
        return [orden + [orden[0]]]
    return []


# ---------- contornos de HATCH ----------

def hatch_contornos(e: Ent) -> list[list]:
    """Contornos de un HATCH (polilínea con bulges o lados de línea/arco/elipse/spline), en coordenadas del dibujo."""
    tags = e.tags
    k = 0
    n = len(tags)
    # los contornos empiezan después del código 91 (número de contornos)
    while k < n and tags[k][0] != 91:
        k += 1
    if k >= n:
        return []
    total = int(tags[k][1]); k += 1
    out = []
    elev = e.f(30)
    extr = e.extrusion()
    for _ in range(total):
        while k < n and tags[k][0] != 92:
            k += 1
        if k >= n:
            break
        tipo = int(tags[k][1]); k += 1
        pts: list = []
        if tipo & 2:  # polilínea
            tiene_bulge = closed = False
            nv = 0
            while k < n and tags[k][0] in (72, 73, 93):
                if tags[k][0] == 72:
                    tiene_bulge = int(tags[k][1]) != 0
                elif tags[k][0] == 73:
                    closed = int(tags[k][1]) != 0
                else:
                    nv = int(tags[k][1])
                k += 1
            vs = []
            while k < n and tags[k][0] in (10, 20, 42) and not (tags[k][0] == 10 and len(vs) >= nv):
                c, v = tags[k]
                if c == 10:
                    vs.append([float(v), 0.0, 0.0])
                elif c == 20 and vs:
                    vs[-1][1] = float(v)
                elif c == 42 and vs:
                    vs[-1][2] = float(v)
                k += 1
            pts = _con_bulges(vs, True)
        else:  # lados
            while k < n and tags[k][0] != 93:
                k += 1
            if k >= n:
                break
            nl = int(tags[k][1]); k += 1
            for _l in range(nl):
                while k < n and tags[k][0] != 72:
                    k += 1
                if k >= n:
                    break
                tl = int(tags[k][1]); k += 1
                val: dict[int, list] = {}
                while k < n and tags[k][0] not in (72, 97, 92, 75):
                    val.setdefault(tags[k][0], []).append(tags[k][1])
                    k += 1
                g = lambda c, j=0, d=0.0: float(val[c][j]) if c in val and len(val[c]) > j else d
                if tl == 1:
                    seg = [(g(10), g(20)), (g(11), g(21))]
                elif tl in (2, 3):
                    # los arcos en sentido horario se guardan con ángulos complementarios (360 − ángulo):
                    # se convierten a antihorario intercambiando inicio y fin, como ezdxf
                    a0, a1 = g(50), g(51)
                    if not g(73, d=1.0):
                        a0, a1 = 360.0 - a1, 360.0 - a0
                    if tl == 2:
                        seg = [(p.x, p.y) for p in _arco_pts(Vec3(g(10), g(20), 0), g(40), a0, a1)]
                    else:
                        try:
                            el = ConstructionEllipse(center=Vec3(g(10), g(20), 0), major_axis=Vec3(g(11), g(21), 0),
                                                     ratio=g(40, d=1.0), start_param=math.radians(a0),
                                                     end_param=math.radians(a1))
                            seg = [(v.x, v.y) for v in el.flattening(TOL)]
                        except Exception:
                            seg = []
                else:  # spline
                    ctrl = [Vec3(float(x), float(y), 0) for x, y in zip(val.get(10, []), val.get(20, []))]
                    try:
                        grado = int(g(94, d=3))
                        nudos = [float(x) for x in val.get(40, [])]
                        sp = BSpline(ctrl, order=grado + 1,
                                     knots=nudos if len(nudos) == len(ctrl) + grado + 1 else None)
                        seg = [(v.x, v.y) for v in sp.flattening(TOL)]
                    except Exception:
                        seg = [(p.x, p.y) for p in ctrl]
                if pts and seg and math.dist(pts[-1], seg[0]) > math.dist(pts[-1], seg[-1]) + 1e-9:
                    seg = seg[::-1]
                pts.extend(seg if not pts else seg[1:] if seg and math.dist(pts[-1], seg[0]) < 1e-9 else seg)
        # salta los objetos de contorno (97 + códigos 330)
        if pts:
            out.append(_a_wcs(pts, extr, elev))
    return out


# ---------- inserciones ----------

def matriz_insert(e: Ent, base: Vec3, desplaza: Vec3 = Vec3()) -> Matrix44:
    """La misma matriz que ezdxf `Insert.matrix44()` (escala, giro, sistema del objeto y punto base)."""
    sx, sy, sz = e.f(41, 1.0), e.f(42, 1.0), e.f(43, 1.0)
    ocs = OCS(e.extrusion())
    extr = ocs.uz
    ux = Vec3(ocs.to_wcs(Vec3(1, 0, 0)))
    uy = Vec3(ocs.to_wcs(Vec3(0, 1, 0)))
    m = Matrix44.ucs(ux=ux * sx, uy=uy * sy, uz=extr * sz)
    ang = math.radians(e.f(50))
    if ang:
        m *= Matrix44.axis_rotate(extr, ang)
    ins = ocs.to_wcs(e.punto(10) + desplaza)
    ins -= m.transform_direction(base)
    m.set_row(3, ins.xyz)
    return m


def inserciones(e: Ent, bloques: dict) -> list[tuple[str, Matrix44, Vec3]]:
    """(bloque, matriz, punto de inserción) de un INSERT, MINSERT (cada celda) o DIMENSION (su bloque de dibujo)."""
    nombre = e.s(2)
    if e.tipo in ("DIMENSION", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION"):
        p = e.get(12)
        m = Matrix44.translate(e.f(12), e.f(22), e.f(32)) if p is not None else Matrix44()
        return [(nombre, m, Vec3())]
    base = bloques.get(nombre, (Vec3(), []))[0]
    filas, cols = max(1, e.i(71, 1)), max(1, e.i(70, 1))
    if filas * cols == 1:
        return [(nombre, matriz_insert(e, base), e.punto(10))]
    out, vistos = [], set()
    rot = e.f(50)
    for fi in range(filas):
        for co in range(cols):
            off = Vec3(co * e.f(44), fi * e.f(45))
            if off in vistos:
                continue
            vistos.add(off)
            if rot:
                off = off.rotate_deg(rot)
            out.append((nombre, matriz_insert(e, base, off), e.punto(10) + off))
    return out


def texto_de(e: Ent) -> tuple[str, float, float, float]:
    """(texto, x, y, alto) de TEXT o MTEXT."""
    if e.tipo == "MTEXT":
        crudo = b"".join(v for c, v in e.tags if c == 3) + (e.get(1) or b"")
        try:
            t = plain_mtext(_txt(crudo), split=False).strip()
        except Exception:
            t = _txt(crudo).strip()
        p = e.punto(10)
        return t, p.x, p.y, e.f(40)
    p = e.punto(10)  # como el lector de ezdxf: el punto tal cual (sistema del objeto)
    return e.s(1).strip(), p.x, p.y, e.f(40)


def mline(e: Ent, estilos: dict | None) -> list[list]:
    """Las líneas de un MLINE (muros dibujados con «multilínea»), como `ezdxf.render.mline`: cada elemento sigue
    los vértices a su distancia sobre la dirección de inglete; tapas cuadradas o redondas según el estilo."""
    estilos = estilos or {}
    est = estilos.get("#" + e.s(340).upper()) or estilos.get(e.s(2, "STANDARD").upper())
    flags = est.i(70) if est is not None else 0
    offs = [float(v) for c, v in est.tags if c == 49] if est is not None else []
    verts = []  # (punto, inglete, [distancias por elemento])
    actual = None
    for c, v in e.tags:
        if c == 11:
            actual = [[float(v), 0.0, 0.0], [0.0, 0.0, 0.0], []]
            verts.append(actual)
        elif actual is None:
            continue
        elif c == 21:
            actual[0][1] = float(v)
        elif c == 31:
            actual[0][2] = float(v)
        elif c in (13, 23, 33):
            actual[1][(c - 13) // 10] = float(v)
        elif c == 74:
            actual[2].append([])
        elif c == 41 and actual[2]:
            actual[2][-1].append(float(v))
    if len(verts) < 2:
        return []
    k = len(verts[0][2])
    if k == 0 or any(len(v[2]) != k for v in verts):
        return []
    orden = sorted(range(k), key=lambda j: offs[j]) if len(offs) == k else list(range(k))
    abajo, arriba = orden[0], orden[-1]
    ingletes = []
    for pt, mi, ds in verts:
        ingletes.append([(pt[0] + mi[0] * (d[0] if d else 0.0), pt[1] + mi[1] * (d[0] if d else 0.0)) for d in ds])
    cerrada = bool(e.i(71) & 2)
    if cerrada:
        ingletes.append(ingletes[0])
    out = [[m[j] for m in ingletes] for j in range(k)]

    def tapa(m):
        t, b = m[arriba], m[abajo]
        z = ((t[0] + b[0]) / 2, (t[1] + b[1]) / 2)
        return [[t, z], [b, z]]

    def redonda(m, a, b):
        p0, p1 = m[a], m[b]
        c = ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)
        r = math.dist(p0, p1) / 2
        ang = math.degrees(math.atan2(p0[1] - c[1], p0[0] - c[0]))
        return [[(q.x, q.y) for q in _arco_pts(Vec3(c[0], c[1], 0), r, ang, ang + 180)]]

    if not cerrada:
        if flags & 16:
            out += tapa(ingletes[0])
        if flags & 64:
            out += redonda(ingletes[0], arriba, abajo)
        if flags & 256:
            out += tapa(ingletes[-1])
        if flags & 1024:
            out += redonda(ingletes[-1], abajo, arriba)
    if flags & 2:
        for j, m in enumerate(ingletes):
            if j == len(ingletes) - 1 or (j == 0 and not cerrada):
                continue
            out += tapa(m)
    return out
