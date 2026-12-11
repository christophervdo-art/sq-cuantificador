"""Áreas a cuantificar: se proponen desde el plano y las revisa una persona.

Cantidad de una partida = (área + perímetro con muro × altura) × piezas (niveles).
Si dentro de un área hay otras áreas medidas (p. ej. un cuarto de máquinas sobre la azotea), su superficie se
descuenta del área que las contiene («descuento») para no contarla dos veces.
Si el plano ya trae la etiqueta «ID cantidad» (capa SQ-IMPER-MEDIDO de una cuantificación anterior),
esa cantidad se conserva como «cantidad del plano» y la altura se deduce de ella.
"""
from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field

from .lector import ETIQUETA, PALABRAS_PLANTA, VERTICAL, Plano, Poligono, Texto, niveles_de, titulos_de_planta

ESTADOS = ("pendiente", "va", "no_va", "por_confirmar")
GRUPOS = ("base", "opcional", "por_confirmar")


@dataclass
class Area:
    id: str
    plano: str
    planta: str
    nombre: str
    sistema: str
    grupo: str
    pts: list[list[float]]
    area: float
    perimetro: float
    perimetro_muro: float
    altura: float
    piezas: int = 1
    origen: str = ""
    estado: str = "pendiente"
    nota: str = ""
    cantidad_plano: float | None = None
    descuento: float = 0.0
    manual: bool = False
    lineal: bool = False  # vertical por línea (pretil, chaflán): sin superficie, cantidad = largo × altura
    historial: list[dict] = field(default_factory=list)

    @property
    def cantidad(self) -> float:
        return round((self.area_neta + self.perimetro_muro * self.altura) * self.piezas, 4)

    @property
    def area_neta(self) -> float:
        return round(max(0.0, self.area - self.descuento), 4)

    def a_dict(self) -> dict:
        d = asdict(self)
        d["cantidad"] = self.cantidad
        d["area_neta"] = self.area_neta
        return d


def _area_pts(pts) -> float:
    s = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2


def _per_pts(pts) -> float:
    return sum(math.dist(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts)))


def _largo(pts) -> float:
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def recalcular(a: Area) -> Area:
    if a.lineal:
        a.area, a.perimetro = 0.0, round(_largo(a.pts), 4)
        return a
    a.area = round(_area_pts(a.pts), 4)
    a.perimetro = round(_per_pts(a.pts), 4)
    return a


def _dentro(px: float, py: float, pts) -> bool:
    dentro = False
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if (y1 > py) != (y2 > py) and px < (x2 - x1) * (py - y1) / (y2 - y1) + x1:
            dentro = not dentro
    return dentro


def _planta_de(x: float, y: float, titulos) -> str:
    if not titulos:
        return "Planta"
    regiones = [t for t in titulos if getattr(t, "region", None)]
    if regiones:  # plantas en columna: la región que contiene el punto (si ninguna, la más cercana en Y)
        for t in regiones:
            x0, y0, x1, y1 = t.region
            if x0 <= x <= x1 and y0 <= y <= y1:
                return t.texto[:60]
        t = min(regiones, key=lambda t: abs((t.region[1] + t.region[3]) / 2 - y))
        return t.texto[:60]
    # Plantas en fila: la del título más cercano en X (y si empatan, en Y).
    t = min(titulos, key=lambda t: (abs(t.x - x), abs(t.y - y)))
    return t.texto[:60]


def en_alguna_planta(x: float, y: float, titulos) -> bool:
    """False si el punto queda fuera de toda planta (solo se sabe con plantas en columna)."""
    regiones = [t.region for t in titulos if getattr(t, "region", None)]
    return not regiones or any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in regiones)


def proponer(plano: Plano, reglas: dict, prefijo: str, inicio: int = 1) -> list[Area]:
    """Propuestas a partir de un plano: primero las áreas ya medidas (con etiqueta), luego las candidatas."""
    titulos = titulos_de_planta(plano)
    medidas = set(reglas.get("capas_medidas", []))
    candidatas = [c.lower() for c in reglas.get("capas_candidatas", [])]
    sistema_color = reglas.get("sistema_por_color", {})
    grupo_color = reglas.get("grupo_por_color", {})
    sistemas = reglas.get("sistemas", {})
    minimo = float(reglas.get("area_minima_m2", 0.25))
    etiquetas = [(m.group(1).upper(), float(m.group(2).replace(",", "")), t) for t in plano.textos
                 if t.capa in medidas and (m := ETIQUETA.match(t.texto))]
    areas: list[Area] = []
    usados: set[str] = set()
    patron = re.compile(rf"^{re.escape(prefijo)}-(\d+)$")
    n = max([inicio - 1, *(int(m.group(1)) for i, _, _ in etiquetas if (m := patron.match(i)))]) + 1

    def nueva(p: Poligono, ident: str, cantidad_plano: float | None, origen: str) -> Area:
        sis = sistema_color.get(str(p.color), "")
        altura = sistemas.get(sis, {}).get("altura", reglas.get("alturas", {}).get("zoclo", 0.10))
        per = p.perimetro
        cx, cy = p.centro
        planta = _planta_de(cx, cy, titulos)
        return Area(
            id=ident, plano=plano.nombre, planta=planta, nombre="", piezas=niveles_de(planta),
            sistema=sis, grupo=grupo_color.get(str(p.color), "base"),
            pts=[[round(x, 4), round(y, 4)] for x, y in p.pts], area=round(p.area, 4), perimetro=round(per, 4),
            perimetro_muro=round(per, 4), altura=altura, origen=origen, cantidad_plano=cantidad_plano,
        )

    medidos = [p for p in plano.poligonos if p.capa in medidas and p.tipo != "HATCH"]
    lineas = None  # muros del plano: solo se leen si hay polígonos candidatos
    for p in plano.poligonos:
        if p.area < minimo:
            continue
        if p.capa in medidas and p.tipo != "HATCH":
            et = next(((i, q) for i, q, t in etiquetas if i not in usados and _dentro(t.x, t.y, p.pts)), None)
            if et is None:  # etiqueta fuera del polígono: la más cercana al centro
                cx, cy = p.centro
                cerca = sorted(((math.dist((cx, cy), (t.x, t.y)), i, q) for i, q, t in etiquetas if i not in usados))
                et = (cerca[0][1], cerca[0][2]) if cerca and cerca[0][0] < max(5.0, math.sqrt(p.area)) else None
            if et:
                usados.add(et[0])
                areas.append(nueva(p, et[0], et[1], f"{plano.nombre} · capa {p.capa}"))
            else:
                areas.append(nueva(p, f"{prefijo}-{n:03d}", None, f"{plano.nombre} · capa {p.capa}")); n += 1
        elif p.capa not in medidas and not p.capa.upper().startswith("SQ-") \
                and any(c in p.capa.lower() for c in candidatas) \
                and not any(_dentro(*p.centro, m.pts) for m in medidos):
            a = nueva(p, f"{prefijo}-{n:03d}", None, f"{plano.nombre} · capa {p.capa} (propuesta)"); n += 1
            # el polígono del arquitecto a veces se mete en el muro o la columna de estructura: no se cuenta
            if lineas is None:
                from . import detectar
                lineas = detectar.Lineas(plano)
            nuevo = detectar.sin_estructura([tuple(q) for q in a.pts], lineas)
            if len(nuevo) != len(a.pts) or any(tuple(q) != tuple(r) for q, r in zip(nuevo, a.pts)):
                a.pts = [[round(x, 4), round(y, 4)] for x, y in nuevo]
                recalcular(a)
                a.perimetro_muro = a.perimetro
                a.nota = "Sin el muro o la columna de estructura que traía el polígono del plano."
            areas.append(a)
    # Verticales por capa (F2): SQ-PRETIL-060 = pretil de 0.60 m; la línea puede ser abierta o cerrada.
    for capa, color, pts, cerrada in plano.verticales:
        m = VERTICAL.match(capa)
        tipo, altura = m.group(1).capitalize().replace("Chaflan", "Chaflán"), int(m.group(2)) / 100
        if cerrada:
            pts = list(pts) + [pts[0]]
        largo = _largo(pts)
        if largo < 0.05:
            continue
        cx, cy = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        planta = _planta_de(cx, cy, titulos)
        areas.append(Area(id=f"{prefijo}-{n:03d}", plano=plano.nombre, planta=planta, nombre=f"{tipo} h={altura:.2f} m",
                          sistema=sistema_color.get(str(color), ""), grupo="base",
                          pts=[[round(x, 4), round(y, 4)] for x, y in pts], area=0.0, perimetro=round(largo, 4),
                          perimetro_muro=round(largo, 4), altura=altura, piezas=niveles_de(planta),
                          origen=f"{plano.nombre} · capa {capa}", lineal=True))
        n += 1
    # Sin sistema por color (p. ej. naranja «Por confirmar»): el sistema más usado del plano, con nota.
    usados_sis = [a.sistema for a in areas if a.sistema]
    if usados_sis:
        comun = max(set(usados_sis), key=usados_sis.count)
        for a in areas:
            if not a.sistema:
                a.sistema, a.nota = comun, (a.nota + " Sistema supuesto: el más usado del plano.").strip()
                if not a.lineal:
                    a.altura = sistemas.get(comun, {}).get("altura", a.altura)
    else:
        for a in areas:
            if not a.sistema and a.lineal:
                a.sistema, a.nota = next(iter(sistemas), ""), "Sistema supuesto: revisa."

    descontar_interiores(areas)
    candidatos = textos_nombre(plano.textos)
    for a in areas:
        if not a.lineal:
            a.nombre = nombre_propuesto(a.pts, candidatos, [b.pts for b in areas if _contiene(a, b)])
    _nombres_de_planta_tipo(areas, titulos)
    for a in areas:
        if a.cantidad_plano is not None and a.perimetro_muro > 0:
            # La etiqueta trae la cantidad total de una pieza: altura = (cantidad − área neta) / perímetro.
            a.altura = max(0.0, round((a.cantidad_plano - a.area_neta) / a.perimetro_muro, 6))
    return areas


def _contiene(a: Area, b: Area) -> bool:
    return b is not a and not a.lineal and not b.lineal and b.plano == a.plano and b.area < a.area and all(_dentro(x, y, a.pts) for x, y in b.pts[:: max(1, len(b.pts) // 8)])


def descontar_interiores(areas: list[Area]) -> None:
    """descuento = suma de las áreas hijas directas (dentro de esta y no dentro de otra hija)."""
    for a in areas:
        hijas = [b for b in areas if b.estado != "no_va" and _contiene(a, b)]
        directas = [b for b in hijas if not any(_contiene(c, b) for c in hijas)]
        a.descuento = round(sum(b.area for b in directas), 4)


# ---------- Nombre propuesto: el texto del plano que cae dentro del área ----------
# Etiquetas de cancelería, puertas, cotas y niveles no son nombres de un área.
NO_ES_NOMBRE = re.compile(r"^(CANCEL|PUERTA|VENTANA|P-?\d|V-?\d|N\.?P\.?T|NIV|EJE|COTA|PEND|B\.?A\.?P|BAJA|SUBE|BAJA)", re.I)


def textos_nombre(textos: list[Texto]) -> list[Texto]:
    """Textos que pueden ser el nombre de un área: con 3+ letras, cortos, que no son etiqueta, título de planta ni código."""
    salida = []
    for t in textos:
        tx = " ".join((t.texto or "").split())
        if not 3 <= len(tx) <= 60 or ETIQUETA.match(tx) or PALABRAS_PLANTA.search(tx) or NO_ES_NOMBRE.match(tx):
            continue
        if len(re.findall(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]", tx)) < 3:
            continue
        corto = re.split(r"\s*[=:]", tx)[0].strip()  # «TANQUE TORMENTA A pluvial = 100.47 m3…» → antes del «=»
        salida.append(Texto(t.capa, corto if len(corto) >= 3 else tx, t.x, t.y, t.alto))
    return salida


def nombre_propuesto(pts, candidatos: list[Texto], hijas: list) -> str:
    """El texto dentro del contorno (y fuera de las áreas interiores): capa de textos primero, luego letra más grande,
    luego el más cercano al centro. Vacío si no hay ninguno (la persona lo escribe)."""
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
    dentro = [t for t in candidatos if x0 <= t.x <= x1 and y0 <= t.y <= y1 and _dentro(t.x, t.y, pts)
              and not any(_dentro(t.x, t.y, h) for h in hijas)]
    if not dentro:
        return ""
    t = min(dentro, key=lambda t: ("text" not in t.capa.lower(), -round(t.alto, 2), math.dist((cx, cy), (t.x, t.y))))
    return t.texto[:60]


def _nombres_de_planta_tipo(areas: list[Area], titulos) -> None:
    """Las plantas tipo repiten las mismas áreas, pero el plano suele rotular solo una: un área sin nombre toma el de
    la que tiene la misma superficie (±1 %) en la misma posición respecto al título de su planta (±1 m)."""
    if not titulos:
        return

    def relativa(a: Area):
        cx = sum(p[0] for p in a.pts) / len(a.pts); cy = sum(p[1] for p in a.pts) / len(a.pts)
        t = min(titulos, key=lambda t: (abs(t.x - cx), abs(t.y - cy)))
        return cx - t.x, cy - t.y

    con = [(a, relativa(a)) for a in areas if a.nombre]
    for a in areas:
        if a.nombre:
            continue
        r = relativa(a)
        igual = [b for b, rb in con if b.plano == a.plano and abs(b.area - a.area) <= 0.01 * max(a.area, 0.01)
                 and math.dist(r, rb) <= 1.0]
        if igual:
            a.nombre = igual[0].nombre
