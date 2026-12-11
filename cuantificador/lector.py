"""Lectura de planos DXF con ezdxf: líneas para dibujar, títulos de planta y polígonos candidatos.

Nunca modifica el archivo original: solo lo lee.
"""
from __future__ import annotations

import logging
import math
import re
from array import array
from dataclasses import dataclass, field

import ezdxf
from ezdxf import disassemble
from ezdxf.math import area as _area

logging.getLogger("ezdxf").setLevel(logging.ERROR)

# Entidades que no se dibujan como líneas (texto y rellenos).
NO_DIBUJAR = {"TEXT", "MTEXT", "ATTRIB", "ATTDEF", "HATCH", "SOLID", "IMAGE", "WIPEOUT", "POINT", "MPOLYGON"}
# Verticales con la altura en centímetros en el nombre de la capa: SQ-PRETIL-060, SQ-CHAFLAN-015, SQ-MURO-180…
VERTICAL = re.compile(r"^SQ[-_ ](PRETIL|CHAFL[AÁ]N|MURO|ZOCLO|VERTICAL)[-_ ]?(\d{2,3})$", re.I)
# Etiqueta de una partida medida: «BSL-001 531.53m2» o «LH02-003 12.5 m2».
ETIQUETA = re.compile(r"^\s*([A-Z0-9]+-[A-Z0-9-]*\d)\s+([\d.,]+)\s*m2?\s*$", re.I)


@dataclass
class Poligono:
    capa: str
    color: int
    pts: list[tuple[float, float]]
    tipo: str  # LWPOLYLINE | HATCH | POLYLINE

    @property
    def area(self) -> float:
        return abs(_area(self.pts)) if len(self.pts) >= 3 else 0.0

    @property
    def perimetro(self) -> float:
        n = len(self.pts)
        return sum(math.dist(self.pts[i], self.pts[(i + 1) % n]) for i in range(n)) if n >= 2 else 0.0

    @property
    def centro(self) -> tuple[float, float]:
        xs, ys = zip(*self.pts)
        return (sum(xs) / len(xs), sum(ys) / len(ys))


@dataclass
class Texto:
    capa: str
    texto: str
    x: float
    y: float
    alto: float


@dataclass
class Plano:
    nombre: str
    version: str
    unidades: int
    entidades: int
    capas: list[tuple[str, int]]
    seg: array = field(repr=False)  # x1,y1,x2,y2 en float32
    poligonos: list[Poligono] = field(default_factory=list, repr=False)
    textos: list[Texto] = field(default_factory=list, repr=False)
    # Capa de cada segmento (índice en capas_seg) y bloques insertados (nombre, x, y), para la detección automática.
    seg_capa: array = field(default_factory=lambda: array("H"), repr=False)
    capas_seg: list[str] = field(default_factory=list, repr=False)
    bloques: list[tuple[str, str, float, float]] = field(default_factory=list, repr=False)
    # Textos que viven dentro de bloques (p. ej. «REGADERA» dentro del bloque de un departamento), en coordenadas del plano.
    textos_anidados: list[Texto] = field(default_factory=list, repr=False)
    # Líneas de verticales (abiertas o cerradas) en capas SQ-PRETIL-060…: (capa, color, puntos, cerrada)
    verticales: list[tuple[str, int, list, bool]] = field(default_factory=list, repr=False)
    caja: tuple[float, float, float, float] = (0, 0, 0, 0)


def _pts_lw(e) -> list[tuple[float, float]]:
    # Con arcos (bulge) se aplana el contorno para que área y perímetro salgan bien.
    if e.has_arc:
        from ezdxf import path
        return [(v.x, v.y) for v in path.make_path(e).flattening(0.01)][:-1] or []
    return [(v.x, v.y) for v in e.vertices_in_wcs()]


def _texto_plano(e) -> str:
    if e.dxftype() == "MTEXT":
        return e.plain_text().strip()
    return (e.dxf.text or "").strip()


def leer(ruta: str, nombre: str | None = None, max_segmentos: int = 8_000_000) -> Plano:
    """Lee con el lector rápido; si el archivo es binario o trae algo que no conoce, con ezdxf completo."""
    from . import dxf_rapido

    try:
        return leer_rapido(ruta, nombre, max_segmentos)
    except dxf_rapido.NoSoportado:
        return leer_ezdxf(ruta, nombre, max_segmentos)


def leer_ezdxf(ruta: str, nombre: str | None = None, max_segmentos: int = 8_000_000) -> Plano:
    doc = ezdxf.readfile(ruta)
    msp = doc.modelspace()
    capas: dict[str, int] = {}
    poligonos: list[Poligono] = []
    textos: list[Texto] = []
    bloques: list[tuple[str, str, float, float]] = []
    verticales: list[tuple[str, int, list, bool]] = []
    for e in msp:
        capa = e.dxf.layer
        capas[capa] = capas.get(capa, 0) + 1
        t = e.dxftype()
        try:
            if VERTICAL.match(capa) and t in ("LWPOLYLINE", "LINE", "POLYLINE"):
                if t == "LINE":
                    pts, cerrada = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)], False
                elif t == "LWPOLYLINE":
                    pts, cerrada = _pts_lw(e), bool(e.closed)
                else:
                    pts, cerrada = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices], bool(e.is_closed)
                if len(pts) >= 2:
                    verticales.append((capa, e.dxf.color, pts, cerrada))
                continue
            if t == "LWPOLYLINE" and e.closed and len(e) >= 3:
                poligonos.append(Poligono(capa, e.dxf.color, _pts_lw(e), t))
            elif t == "POLYLINE" and e.is_closed and e.is_2d_polyline:
                pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
                if len(pts) >= 3:
                    poligonos.append(Poligono(capa, e.dxf.color, pts, t))
            elif t == "HATCH":
                for bp in e.paths:
                    from ezdxf import path as _p
                    pts = [(v.x, v.y) for v in _p.from_hatch_boundary_path(bp).flattening(0.01)]
                    if len(pts) >= 4:
                        poligonos.append(Poligono(capa, e.dxf.color, pts[:-1], t))
            elif t == "INSERT":
                pass  # las inserciones (también las de adentro de otros bloques) se juntan en _segmentos
            elif t in ("TEXT", "MTEXT"):
                ins = e.dxf.insert
                alto = e.dxf.char_height if t == "MTEXT" else e.dxf.height
                textos.append(Texto(capa, _texto_plano(e), ins.x, ins.y, float(alto or 0)))
        except Exception:  # una entidad rara no debe tumbar la lectura
            continue

    seg, seg_capa, indice, (x0, y0, x1, y1), anidados, txt_anidados = _segmentos(doc, msp, max_segmentos)
    bloques.extend(anidados)
    return Plano(
        nombre=nombre or ruta.replace("\\", "/").split("/")[-1],
        version=doc.dxfversion,
        unidades=doc.units,
        entidades=len(msp),
        capas=sorted(capas.items(), key=lambda kv: -kv[1]),
        seg=seg,
        poligonos=poligonos,
        textos=textos,
        seg_capa=seg_capa,
        capas_seg=list(indice),
        bloques=bloques,
        textos_anidados=txt_anidados,
        verticales=verticales,
        caja=(x0, y0, x1, y1) if x0 != math.inf else (0, 0, 1, 1),
    )


def _prims(entidades) -> tuple[list, list]:
    """Segmentos de entidades que no son bloques (líneas, arcos, polilíneas…) y la capa de cada uno."""
    xy: list = []
    capas: list = []
    for p in disassemble.to_primitives(entidades):
        if p.entity is not None and p.entity.dxftype() in NO_DIBUJAR:
            continue
        v = list(p.vertices())
        nc = p.entity.dxf.layer if p.entity is not None else "0"
        for a, b in zip(v, v[1:]):
            xy.append((a.x, a.y, b.x, b.y))
            capas.append(nc)
    return xy, capas


def _transformar(xy, m) -> "np.ndarray":
    import numpy as np

    if not len(xy):
        return np.zeros((0, 4))
    M = np.array(list(m.rows()), dtype=np.float64)  # Matrix44 de ezdxf: vectores renglón, traslación abajo
    a = np.c_[xy[:, 0], xy[:, 1], np.zeros(len(xy)), np.ones(len(xy))] @ M
    b = np.c_[xy[:, 2], xy[:, 3], np.zeros(len(xy)), np.ones(len(xy))] @ M
    return np.c_[a[:, 0], a[:, 1], b[:, 0], b[:, 1]]


def _segmentos(doc, msp, max_segmentos: int):
    """Todas las líneas del plano. Cada bloque se descompone UNA vez y se copia con la matriz de cada inserción
    (en BSL hay 75 mil inserciones de unos cientos de bloques): mismo resultado que explotar cada inserción, más rápido."""
    import numpy as np

    cache: dict[str, tuple] = {}
    MAX_ANIDADOS = 400_000  # tope de inserciones y textos anidados (solo sirven de semilla a la detección)

    def bloque(nombre: str, pila: tuple = ()):  # (xy N×4, capas con "0" = hereda, inserciones y textos anidados)
        if nombre in cache:
            return cache[nombre]
        if nombre in pila or len(pila) > 30:
            return np.zeros((0, 4)), [], [], []
        blk = doc.blocks.get(nombre)
        if blk is None:
            cache[nombre] = (np.zeros((0, 4)), [], [], [])
            return cache[nombre]
        cache[nombre] = contenido(blk, pila + (nombre,))
        return cache[nombre]

    def _lugar(h, bxy):
        """Dónde está el bloque: su punto de inserción, salvo que el punto base quede lejos del dibujo del bloque
        (pasa: coladeras de Kirah con el punto base a metros) y entonces el centro de su dibujo."""
        ins = h.dxf.insert
        if not len(bxy):
            return ins.x, ins.y
        bx0 = min(bxy[:, 0].min(), bxy[:, 2].min()); bx1 = max(bxy[:, 0].max(), bxy[:, 2].max())
        by0 = min(bxy[:, 1].min(), bxy[:, 3].min()); by1 = max(bxy[:, 1].max(), bxy[:, 3].max())
        try:
            bp = doc.blocks.get(h.dxf.name).block.dxf.base_point
            px, py = bp.x, bp.y
        except Exception:
            px = py = 0.0
        if bx0 - 0.5 <= px <= bx1 + 0.5 and by0 - 0.5 <= py <= by1 + 0.5:
            return ins.x, ins.y
        return _pt(h.matrix44(), (bx0 + bx1) / 2, (by0 + by1) / 2)

    def _pt(m, x, y):
        v = m.transform((x, y, 0))
        return v.x, v.y

    def contenido(entidades, pila):
        simples = [e for e in entidades if e.dxftype() not in NO_DIBUJAR and e.dxftype() != "INSERT"]
        xy, capas = _prims(disassemble.recursive_decompose(simples))  # MLINE, cotas y directrices se descomponen
        trozos = [np.array(xy, dtype=np.float64).reshape(-1, 4)]
        subs: list = []   # (nombre, capa, x, y) de las inserciones de adentro, en coordenadas de este bloque
        txts: list = []   # Texto de adentro, en coordenadas de este bloque
        dentro = bool(pila)
        for e in entidades:
            t = e.dxftype()
            if dentro and t in ("TEXT", "MTEXT") and len(txts) < MAX_ANIDADOS:
                try:
                    ins = e.dxf.insert
                    alto = e.dxf.char_height if t == "MTEXT" else e.dxf.height
                    txts.append(Texto(e.dxf.layer, _texto_plano(e), ins.x, ins.y, float(alto or 0)))
                except Exception:
                    pass
                continue
            if t != "INSERT":
                continue
            try:
                hijos = list(e.multi_insert()) if e.mcount > 1 else [e]
                for h in hijos:
                    bxy, bcapas, bsubs, btxts = bloque(h.dxf.name, pila)
                    capa = h.dxf.layer
                    m = None
                    if len(subs) < MAX_ANIDADOS:
                        subs.append((h.dxf.name, capa, *_lugar(h, bxy)))
                    if bsubs or btxts:
                        m = h.matrix44()
                        for n, c, x, y in bsubs[: MAX_ANIDADOS - len(subs)]:
                            subs.append((n, capa if c == "0" else c, *_pt(m, x, y)))
                        for tx in btxts[: MAX_ANIDADOS - len(txts)]:
                            txts.append(Texto(capa if tx.capa == "0" else tx.capa, tx.texto, *_pt(m, tx.x, tx.y), tx.alto))
                    if not len(bxy):
                        continue
                    trozos.append(_transformar(bxy, m or h.matrix44()))
                    capas.extend(capa if c == "0" else c for c in bcapas)
            except Exception:  # una inserción rara no debe tumbar la lectura
                continue
        return np.concatenate(trozos) if len(trozos) > 1 else trozos[0], capas, subs, txts

    xy, capas, anidados, txt_anidados = contenido(list(msp), ())
    xy = xy[:max_segmentos]
    capas = capas[:max_segmentos]
    indice: dict[str, int] = {}
    ids = [indice.setdefault(c, len(indice)) if len(indice) < 65000 else 0 for c in capas]
    seg = array("f")
    if len(xy):
        seg = array("f")
        seg.frombytes(xy.astype(np.float32).tobytes())
    seg_capa = array("H", ids)
    if len(xy):
        caja = (float(min(xy[:, 0].min(), xy[:, 2].min())), float(min(xy[:, 1].min(), xy[:, 3].min())),
                float(max(xy[:, 0].max(), xy[:, 2].max())), float(max(xy[:, 1].max(), xy[:, 3].max())))
    else:
        caja = (math.inf, math.inf, -math.inf, -math.inf)
    return seg, seg_capa, indice, caja, anidados, txt_anidados


def leer_rapido(ruta: str, nombre: str | None = None, max_segmentos: int = 8_000_000) -> Plano:
    """Lo mismo que `leer_ezdxf`, con el lector propio (dxf_rapido): ~4 veces más rápido en planos grandes."""
    import numpy as np

    from . import dxf_rapido as R

    doc = R.leer(ruta)
    capas: dict[str, int] = {}
    poligonos: list[Poligono] = []
    textos: list[Texto] = []
    verticales: list[tuple[str, int, list, bool]] = []
    for e in doc.msp:
        capa = e.capa()
        capas[capa] = capas.get(capa, 0) + 1
        t = e.tipo
        try:
            if VERTICAL.match(capa) and t in ("LWPOLYLINE", "LINE", "POLYLINE"):
                if t == "LINE":
                    pts, cerrada = [(e.f(10), e.f(20)), (e.f(11), e.f(21))], False
                elif t == "LWPOLYLINE":
                    pts, cerrada = R.lw_puntos(e)
                    pts = _sin_cierre(pts, cerrada)
                else:
                    pts, cerrada = [(v.f(10), v.f(20)) for v in e.hijos], bool(e.i(70) & 1)
                if len(pts) >= 2:
                    verticales.append((capa, e.color(), pts, cerrada))
                continue
            if t == "LWPOLYLINE" and e.i(70) & 1 and len(R._lw_vertices(e)) >= 3:
                pts, _ = R.lw_puntos(e)
                poligonos.append(Poligono(capa, e.color(), _sin_cierre(pts, True), t))
            elif t == "POLYLINE" and e.i(70) & 1 and not e.i(70) & (8 | 16 | 64):
                pts = [(v.f(10), v.f(20)) for v in e.hijos if not v.i(70) & 16]
                if len(pts) >= 3:
                    poligonos.append(Poligono(capa, e.color(), pts, t))
            elif t == "HATCH":
                for pts in R.hatch_contornos(e):
                    pts = _sin_cierre(pts, True)
                    if len(pts) >= 3:
                        poligonos.append(Poligono(capa, e.color(), pts, t))
            elif t in ("TEXT", "MTEXT"):
                tx, x, y, alto = R.texto_de(e)
                textos.append(Texto(capa, tx, x, y, float(alto or 0)))
        except R.NoSoportado:
            raise
        except Exception:  # una entidad rara no debe tumbar la lectura
            continue

    MAX_ANIDADOS = 400_000
    DIMS = ("DIMENSION", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION")
    cache: dict[str, tuple] = {}

    def _pt(m, x, y):
        v = m.transform((x, y, 0))
        return v.x, v.y

    def _transf(xy, m):
        if not len(xy):
            return np.zeros((0, 4))
        M = np.array(list(m.rows()), dtype=np.float64)
        a = np.c_[xy[:, 0], xy[:, 1], np.zeros(len(xy)), np.ones(len(xy))] @ M
        b = np.c_[xy[:, 2], xy[:, 3], np.zeros(len(xy)), np.ones(len(xy))] @ M
        return np.c_[a[:, 0], a[:, 1], b[:, 0], b[:, 1]]

    def bloque(nombre, pila):
        if nombre in cache:
            return cache[nombre]
        if nombre in pila or len(pila) > 30:
            return np.zeros((0, 4)), [], [], []
        b = doc.bloques.get(nombre)
        if b is None:
            cache[nombre] = (np.zeros((0, 4)), [], [], [])
            return cache[nombre]
        cache[nombre] = contenido(b[1], pila + (nombre,))
        return cache[nombre]

    def lugar(ins, m, bxy, base):
        if not len(bxy):
            return ins.x, ins.y
        bx0 = min(bxy[:, 0].min(), bxy[:, 2].min()); bx1 = max(bxy[:, 0].max(), bxy[:, 2].max())
        by0 = min(bxy[:, 1].min(), bxy[:, 3].min()); by1 = max(bxy[:, 1].max(), bxy[:, 3].max())
        if bx0 - 0.5 <= base.x <= bx1 + 0.5 and by0 - 0.5 <= base.y <= by1 + 0.5:
            return ins.x, ins.y
        return _pt(m, (bx0 + bx1) / 2, (by0 + by1) / 2)

    def contenido(entidades, pila):
        xy: list = []
        capas_: list = []
        trozos: list = []
        subs: list = []
        txts: list = []
        dentro = bool(pila)
        for e in entidades:
            t = e.tipo
            if t in ("TEXT", "MTEXT"):
                if dentro and len(txts) < MAX_ANIDADOS:
                    try:
                        tx, x, y, alto = R.texto_de(e)
                        txts.append(Texto(e.capa(), tx, x, y, float(alto or 0)))
                    except Exception:
                        pass
                continue
            if t in NO_DIBUJAR or t in R.SIN_LINEAS:
                continue
            if t == "INSERT" or t in DIMS:
                es_dim = t in DIMS
                try:
                    for nombre_b, m, ins in R.inserciones(e, doc.bloques):
                        bxy, bcapas, bsubs, btxts = bloque(nombre_b, pila)
                        capa = e.capa()
                        if not es_dim:
                            if len(subs) < MAX_ANIDADOS:
                                base = doc.bloques.get(nombre_b, (R.Vec3(), []))[0]
                                subs.append((nombre_b, capa, *lugar(ins, m, bxy, base)))
                            if bsubs or btxts:
                                for n, c, x, y in bsubs[: MAX_ANIDADOS - len(subs)]:
                                    subs.append((n, capa if c == "0" else c, *_pt(m, x, y)))
                                for tx in btxts[: MAX_ANIDADOS - len(txts)]:
                                    txts.append(Texto(capa if tx.capa == "0" else tx.capa, tx.texto, *_pt(m, tx.x, tx.y), tx.alto))
                        if not len(bxy):
                            continue
                        trozos.append((_transf(bxy, m), [capa if c == "0" else c for c in bcapas]))
                except R.NoSoportado:
                    raise
                except Exception:
                    continue
                continue
            try:
                for pts in R.lineas_de(e, doc.estilos_ml):
                    c = e.capa()
                    for a, b in zip(pts, pts[1:]):
                        xy.append((a[0], a[1], b[0], b[1]))
                        capas_.append(c)
            except R.NoSoportado:
                raise
            except Exception:
                continue
        arr = [np.array(xy, dtype=np.float64).reshape(-1, 4)] + [tz for tz, _ in trozos]
        for _, cs in trozos:
            capas_.extend(cs)
        return (np.concatenate(arr) if len(arr) > 1 else arr[0]), capas_, subs, txts

    xy, capas_seg, anidados, txt_anidados = contenido(doc.msp, ())
    xy = xy[:max_segmentos]
    capas_seg = capas_seg[:max_segmentos]
    indice: dict[str, int] = {}
    ids = [indice.setdefault(c, len(indice)) if len(indice) < 65000 else 0 for c in capas_seg]
    seg = array("f")
    if len(xy):
        seg.frombytes(xy.astype(np.float32).tobytes())
        caja = (float(min(xy[:, 0].min(), xy[:, 2].min())), float(min(xy[:, 1].min(), xy[:, 3].min())),
                float(max(xy[:, 0].max(), xy[:, 2].max())), float(max(xy[:, 1].max(), xy[:, 3].max())))
    else:
        caja = (0, 0, 1, 1)
    return Plano(
        nombre=nombre or ruta.replace("\\", "/").split("/")[-1],
        version=doc.version,
        unidades=doc.unidades,
        entidades=len(doc.msp),
        capas=sorted(capas.items(), key=lambda kv: -kv[1]),
        seg=seg,
        poligonos=poligonos,
        textos=textos,
        seg_capa=array("H", ids),
        capas_seg=list(indice),
        bloques=anidados,
        textos_anidados=txt_anidados,
        verticales=verticales,
        caja=caja,
    )


def _sin_cierre(pts: list, cerrada: bool) -> list:
    if cerrada and len(pts) > 1 and math.dist(pts[0], pts[-1]) < 1e-9:
        return pts[:-1]
    return pts


PALABRAS_PLANTA = re.compile(r"\b(PLANTA|NIVEL|S[OÓ]TANO|MEZZANINE|AZOTEA|CONJUNTO|ROOF|PB)\b", re.I)


def _en_el_dibujo(plano: Plano, t: Texto) -> bool:
    """El texto está sobre el dibujo (la caja de las líneas, con holgura de 1/4 de su lado mayor + 10 m). Marina Towers B trae un texto
    suelto «REAR DOOR(PB)» de letra gigante a 13 km de las plantas: era el único «título» y tapaba los 24 reales."""
    c = getattr(plano, "caja", None)
    if not c or tuple(c) in ((0, 0, 0, 0), (0, 0, 1, 1)) or c[2] <= c[0]:
        return True  # sin líneas: no hay con qué comparar
    x0, y0, x1, y1 = c
    hx = hy = 0.25 * max(x1 - x0, y1 - y0) + 10  # los títulos van al pie o a un lado del dibujo
    return x0 - hx <= t.x <= x1 + hx and y0 - hy <= t.y <= y1 + hy


def titulos_de_planta(plano: Plano) -> list[Texto]:
    """Títulos de planta: los textos con «PLANTA», «NIVEL», «SÓTANO»… del tamaño de letra más grande.

    En BSL son 11 títulos de 0.65 m bajo cada planta; las etiquetas de 0.23 m (cortes, cuartos) no cuentan.
    """
    cands = [t for t in plano.textos if t.texto and len(t.texto) <= 60 and PALABRAS_PLANTA.search(t.texto)
             and not ETIQUETA.match(t.texto) and _en_el_dibujo(plano, t)]
    if not cands:
        return []
    alto = max(round(t.alto, 2) for t in cands)
    vistos, salida = set(), []
    for t in sorted(cands, key=lambda t: t.x):
        clave = (t.texto.strip().upper(), round(t.x), round(t.y))
        if round(t.alto, 2) >= alto * 0.9 and clave not in vistos:
            vistos.add(clave)
            salida.append(Texto(t.capa, " ".join(t.texto.split()), t.x, t.y, t.alto))
    _regiones_en_columna(plano, salida)
    return salida


def _regiones_en_columna(plano: Plano, titulos: list[Texto]) -> None:
    """Plantas una debajo de otra (Kirah: título arriba a la izquierda de cada lámina): a cada título le pone
    `region` = (x0, y0, x1, y1) de su planta. Lo que queda fuera de toda región (p. ej. las plantas de cada torre
    dibujadas aparte, que repiten la planta general) no es de ninguna planta. Plantas en fila (BSL): sin cambio."""
    import numpy as np

    if len(titulos) < 2:
        return
    xs = [t.x for t in titulos]; ys = sorted(t.y for t in titulos)
    if max(xs) - min(xs) >= max(ys) - min(ys):
        return
    paso = float(np.median(np.diff(ys)))
    if paso <= 0 or not len(plano.seg):
        return
    s = np.frombuffer(bytes(plano.seg), dtype=np.float32).reshape(-1, 4)
    mx = (s[:, 0] + s[:, 2]) / 2; my = (s[:, 1] + s[:, 3]) / 2
    cx = float(np.median(xs))
    franja = (mx > cx - 0.1 * paso) & (mx < cx + paso)
    # título arriba de su planta ⇒ hay dibujo bajo el título más bajo y nada sobre el más alto (y al revés)
    abajo = int(((my < ys[0]) & (my > ys[0] - paso) & franja).sum())
    arriba = int(((my > ys[-1]) & (my < ys[-1] + paso) & franja).sum())
    for t in titulos:
        y0, y1 = (t.y - paso, t.y + 0.05 * paso) if abajo >= arriba else (t.y - 0.05 * paso, t.y + paso)
        dentro = (my >= y0) & (my <= y1)
        # la planta sigue a los lados del título hasta un hueco sin líneas de 10 % del paso: así entran los
        # edificios iguales dibujados en la misma fila (Laguna Villas 1, 2 y 3) y no los dibujos aparte
        # (plantas por torre de Laguna Flats, a 32 m)
        # cada línea cubre de su x menor a su x mayor (en cajones de 1 % del paso)
        sd = s[dentro]
        a0 = np.floor((np.minimum(sd[:, 0], sd[:, 2]) - t.x) / (0.01 * paso)).astype(np.int64)
        a1 = np.floor((np.maximum(sd[:, 0], sd[:, 2]) - t.x) / (0.01 * paso)).astype(np.int64)
        a0 = np.clip(a0, -400, 400); a1 = np.clip(a1, -400, 400)
        cub = np.zeros(802, np.int64)
        np.add.at(cub, a0 + 400, 1); np.add.at(cub, a1 + 401, -1)
        cub = np.cumsum(cub)[:801]
        b = sorted((np.nonzero(cub >= 5)[0] - 400).tolist())  # una línea suelta no une dos dibujos
        # grupos de dibujo separados por huecos de más de 5 % del paso
        grupos: list[list[int]] = []
        for v in b:
            if grupos and v - grupos[-1][1] <= 5:
                grupos[-1][1] = v
            else:
                grupos.append([v, v])
        rot = [(q.x - t.x) / (0.01 * paso) for q in plano.textos if q is not t and q.texto and len(q.texto) <= 60
               and PALABRAS_PLANTA.search(q.texto) and y0 <= q.y <= y1 and q.alto >= 0.25 * t.alto]

        def con_titulo(g):  # el dibujo trae su propio título («PLANTA BAJA - TORRE 1»): es un dibujo aparte
            return any(g[0] - 2 <= r <= g[1] + 2 for r in rot)

        k = next((i for i, g in enumerate(grupos) if g[0] - 5 <= 0 <= g[1] + 5 or g[0] >= 0), None)
        if k is None:
            t.region = (t.x - 0.1 * paso, y0, t.x + paso, y1)
            continue
        i0 = i1 = k
        # a los lados, los edificios iguales de la misma fila (Laguna Villas 1, 2 y 3), sin título propio y a
        # menos de 30 % del paso
        while i1 + 1 < len(grupos) and grupos[i1 + 1][0] - grupos[i1][1] <= 30 and not con_titulo(grupos[i1 + 1]):
            i1 += 1
        while i0 - 1 >= 0 and grupos[i0][0] - grupos[i0 - 1][1] <= 30 and not con_titulo(grupos[i0 - 1]):
            i0 -= 1
        ini, fin = min(grupos[i0][0], -10), grupos[i1][1]
        t.region = (t.x + ini * 0.01 * paso, y0, t.x + (fin + 1) * 0.01 * paso, y1)


def niveles_de(titulo: str) -> int:
    """Cuántos niveles representa una planta tipo: «NIVEL 5-8» = 4, «12-16» = 4 (en México no hay nivel 13)."""
    # «5-8», «N2-N6» (Laguna Flats), «2 AL 4» y «2 A 5» (Ocean Villas II); antes «N2-N6» contaba 1 nivel
    m = re.search(r"(\d+)\s*(?:[-–]|\bAL\b|\bA\b|a)\s*(?:N(?:IVEL)?\s*)?(\d+)", titulo, re.I)
    if not m:
        return 1
    a, b = int(m.group(1)), int(m.group(2))
    if b < a or b - a > 60:
        return 1
    return sum(1 for n in range(a, b + 1) if n != 13)
