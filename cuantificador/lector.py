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
                bloques.append((e.dxf.name, capa, e.dxf.insert.x, e.dxf.insert.y))
            elif t in ("TEXT", "MTEXT"):
                ins = e.dxf.insert
                alto = e.dxf.char_height if t == "MTEXT" else e.dxf.height
                textos.append(Texto(capa, _texto_plano(e), ins.x, ins.y, float(alto or 0)))
        except Exception:  # una entidad rara no debe tumbar la lectura
            continue

    seg = array("f")
    seg_capa = array("H")
    indice: dict[str, int] = {}
    x0 = y0 = math.inf
    x1 = y1 = -math.inf
    entidades = (e for e in msp if e.dxftype() not in NO_DIBUJAR)
    for p in disassemble.to_primitives(disassemble.recursive_decompose(entidades)):
        if p.entity is not None and p.entity.dxftype() in NO_DIBUJAR:
            continue
        v = list(p.vertices())
        nc = p.entity.dxf.layer if p.entity is not None else "0"
        ic = indice.setdefault(nc, len(indice)) if len(indice) < 65000 else 0
        for a, b in zip(v, v[1:]):
            seg.extend((a.x, a.y, b.x, b.y))
            seg_capa.append(ic)
            x0 = min(x0, a.x, b.x); x1 = max(x1, a.x, b.x)
            y0 = min(y0, a.y, b.y); y1 = max(y1, a.y, b.y)
        if len(seg) >= max_segmentos * 4:
            break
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
        verticales=verticales,
        caja=(x0, y0, x1, y1) if x0 != math.inf else (0, 0, 1, 1),
    )


PALABRAS_PLANTA = re.compile(r"\b(PLANTA|NIVEL|S[OÓ]TANO|MEZZANINE|AZOTEA|CONJUNTO|ROOF|PB)\b", re.I)


def titulos_de_planta(plano: Plano) -> list[Texto]:
    """Títulos de planta: los textos con «PLANTA», «NIVEL», «SÓTANO»… del tamaño de letra más grande.

    En BSL son 11 títulos de 0.65 m bajo cada planta; las etiquetas de 0.23 m (cortes, cuartos) no cuentan.
    """
    cands = [t for t in plano.textos if t.texto and len(t.texto) <= 60 and PALABRAS_PLANTA.search(t.texto)
             and not ETIQUETA.match(t.texto)]
    if not cands:
        return []
    alto = max(round(t.alto, 2) for t in cands)
    vistos, salida = set(), []
    for t in sorted(cands, key=lambda t: t.x):
        clave = (t.texto.strip().upper(), round(t.x), round(t.y))
        if round(t.alto, 2) >= alto * 0.9 and clave not in vistos:
            vistos.add(clave)
            salida.append(Texto(t.capa, " ".join(t.texto.split()), t.x, t.y, t.alto))
    return salida


def niveles_de(titulo: str) -> int:
    """Cuántos niveles representa una planta tipo: «NIVEL 5-8» = 4, «12-16» = 4 (en México no hay nivel 13)."""
    m = re.search(r"(\d+)\s*[-–a]\s*(\d+)", titulo)
    if not m:
        return 1
    a, b = int(m.group(1)), int(m.group(2))
    if b < a or b - a > 60:
        return 1
    return sum(1 for n in range(a, b + 1) if n != 13)
