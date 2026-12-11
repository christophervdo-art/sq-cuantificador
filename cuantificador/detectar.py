"""Detección automática en el plano ORIGINAL del cliente (sin capa SQ): la herramienta propone y la persona decide.

1. Semillas: textos del plano con una palabra de zona («TERRAZA», «REGADERA», «AZOTEA»…) y bloques cuyo nombre la
   trae (p. ej. «Shower_Bath_Faucet…» = regadera).
2. Para cada semilla se dibujan en una imagen solo las líneas que forman cuartos (muros, canceles, barandales,
   sardineles); se ignoran muebles, cotas, ejes, textos y la estructura (capas 00ST-…).
3. Relleno desde la semilla. Si se sale por una puerta, se cierran los huecos de hasta 0.2, 0.5 y 1.0 m y se
   vuelve a intentar; si aun así se sale o queda fuera de los límites de la zona, no se propone (queda en la lista
   de «no cerradas» para «Clic en el cuarto»).
4. El contorno se simplifica y cada esquina se pega al extremo de línea más cercano.
5. Plantas tipo: un área detectada se copia a las otras plantas donde las mismas esquinas existen (±3 cm).

Las zonas, sistemas y alturas vienen de reglas.json («zonas») y Christopher las decide; los valores de fábrica
son los de BSL (provisionales).

ESTADO (11-dic-2026, v0.5): criterio de Christopher: regaderas de muro a muro (incluye sardinel y banca), terrazas
hasta el cancel o barandal. Medido contra áreas aprobadas:
- Regaderas («auto», se proponen solas): BSL 49 propuestas, 46 al 10 % (32 al 2 %); MOST N2/N22/N24, 32 de 37 al 2 %.
  Cruzan sardinel, banca y mobiliario fijo; si el arquitecto dibujó la impermeabilización (capa «IMPER…»), llegan a ella.
- Terrazas: 6 de 24 al 2 % en BSL (las E/F); las columnas y ductos dentro de la terraza todavía las cortan. Apagadas.
- Pasillos, azoteas, estacionamiento: sin texto o sin cerrar; se trazan con «Clic en el cuarto».
Una zona se prende («auto») solo cuando acierta la mayoría contra un plano aprobado.
`copiar_a_plantas` sí se usa (botón «Copiar a plantas iguales»): con BSL, 33 de 41 copias cuadran al 1 %.
"""
from __future__ import annotations

import math
import re
import unicodedata

import numpy as np

RES = 0.025  # m por pixel

# Capas que forman cuartos (lista blanca); si un plano no tiene ninguna, se usa la lista negra de abajo.
ES_MURO = re.compile(r"muro|wall|sardinel|ventan|vidrio|cancel|herrer|barandal|puert|door|escal|pretil|fachada|borde|"
                     r"pilar|columna arq|celos|jardiner|alberc|cistern", re.I)
# Capas de puertas y canceles abatibles (la hoja dibujada abierta no limita el cuarto).
HOJA = re.compile(r"cancel|puert|door", re.I)
# Capas que no forman cuartos (muebles, anotaciones, estructura, simbología).
NO_ES_MURO = re.compile(
    r"mobil|mueble|^a-mue|auto|eje|cota|text|txt|simbolog|proyecc|defpoints|arbol|lumin|piso|nivel|detalle|nota|hatch|"
    r"标注|^00st|viga|column|losa|cimen|pila|cabezal|refuerzo|frontera|disto|punto|revision|propiedad|flor|cajones|"
    r"limite terreno|ductos y pasos",
    re.I,
)

ZONAS_DE_FABRICA = [
    {"zona": "regadera", "palabras": ["REGADERA", "DUCHA", "SHOWER"], "sistema": "SIS-015", "altura": 1.80,
     "grupo": "base", "min": 0.5, "max": 3.5, "cruza": r"sardinel|mobiliario fijo|banca", "auto": True,
     "pendientes": True, "bloques": ["LLUVIA"]},
    {"zona": "terraza", "palabras": ["TERRAZA", "BALCON", "ROOFTOP", "ROOF GARDEN"], "sistema": "SIS-015",
     "altura": 0.10, "grupo": "base", "min": 1.5, "max": 400, "cruza": r"herreria|barandal|jardiner|muro block",
     "celda_max": 3, "hasta_borde": True},
    {"zona": "azotea", "palabras": ["AZOTEA"], "sistema": "SIS-014", "altura": 0.30, "grupo": "base", "min": 5, "max": 3000},
    {"zona": "cuarto de máquinas", "palabras": ["CUARTO DE MAQUINAS"], "sistema": "SIS-015", "altura": 0.40,
     "grupo": "base", "min": 3, "max": 300},
    {"zona": "alberca", "palabras": ["ALBERCA"], "sistema": "SIS-015", "altura": 1.40, "grupo": "por_confirmar", "min": 3, "max": 300},
    {"zona": "jacuzzi", "palabras": ["JACUZZI"], "sistema": "SIS-015", "altura": 0.90, "grupo": "por_confirmar", "min": 1, "max": 40},
    {"zona": "cisterna", "palabras": ["CISTERNA", "TANQUE"], "sistema": "SIS-015", "altura": 3.00, "grupo": "por_confirmar",
     "min": 3, "max": 400},
    {"zona": "fosa", "palabras": ["CARCAMO", "FOSA"], "sistema": "SIS-015", "altura": 1.50, "grupo": "por_confirmar", "min": 0.5, "max": 100},
    {"zona": "subestación", "palabras": ["SUBESTACION"], "sistema": "SIS-015", "altura": 0.10, "grupo": "por_confirmar",
     "min": 3, "max": 200},
]
NO_SEMILLA = re.compile(r"PROYECCION|MAQUINA HIELOS|=", re.I)


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFD", t or "")
    return " ".join("".join(c for c in t if unicodedata.category(c) != "Mn").upper().replace("_", " ").split())


def zona_de(texto: str, zonas: list[dict]) -> dict | None:
    n = _norm(texto)
    for z in zonas:
        if any(re.search(rf"(^|[^A-Z]){re.escape(p)}", n) for p in z["palabras"]):
            return z
    return None


class Lineas:
    """Segmentos que forman cuartos, con búsqueda por caja y extremos para pegar esquinas."""

    def __init__(self, plano=None, seg: bytes | None = None):
        self._todas = None
        if plano is None:  # solo las líneas (caché de la obra): se usan todas
            s = np.frombuffer(seg, dtype=np.float32).reshape(-1, 4).astype(np.float64)
            self._armar(s)
            return
        s = np.frombuffer(bytes(plano.seg), dtype=np.float32).reshape(-1, 4).astype(np.float64)
        capa = np.frombuffer(bytes(plano.seg_capa), dtype=np.uint16) if len(plano.seg_capa) else np.zeros(len(s), np.uint16)
        blancas = [bool(ES_MURO.search(c)) and not NO_ES_MURO.search(c) for c in plano.capas_seg]
        if not any(blancas):  # plano con otros nombres de capa: todo menos lo que claramente no es muro
            blancas = [not NO_ES_MURO.search(c) for c in plano.capas_seg]
        muro = np.array(blancas or [True], dtype=bool)
        keep = muro[np.minimum(capa, len(muro) - 1)] if len(capa) == len(s) else np.ones(len(s), bool)
        self._armar(s[keep])
        # hojas de puerta y de cancel (abatibles): dibujadas en diagonal parten la regadera; ver _sin_hojas
        hojas = np.array([bool(HOJA.search(c)) for c in plano.capas_seg] or [False], dtype=bool)
        self.hoja = hojas[np.minimum(capa, len(hojas) - 1)][keep] if len(capa) == len(s) else np.zeros(len(self.s), bool)
        # todas las líneas con su capa, para los divisores que una zona puede cruzar (sardinel, banca…)
        self._todas = s
        self._capa = capa if len(capa) == len(s) else np.zeros(len(s), np.uint16)
        self._nombres = list(plano.capas_seg) or ["0"]
        self._div_cache: dict = {}

    def _armar(self, s):
        self.s = s
        self.xmin = np.minimum(self.s[:, 0], self.s[:, 2]); self.xmax = np.maximum(self.s[:, 0], self.s[:, 2])
        self.ymin = np.minimum(self.s[:, 1], self.s[:, 3]); self.ymax = np.maximum(self.s[:, 1], self.s[:, 3])
        e = np.concatenate([self.s[:, :2], self.s[:, 2:]])
        q = np.round(e / 0.02).astype(np.int64)
        self.claves = np.unique(q[:, 0] * 10_000_000 + q[:, 1])
        self.ext = e

    def en_caja(self, x0, y0, x1, y1, sin: str | None = None, sin_hojas: bool = False):
        m = (self.xmax >= x0) & (self.xmin <= x1) & (self.ymax >= y0) & (self.ymin <= y1)
        if sin and self._todas is not None:  # sin las capas divisoras (se rasterizan aparte)
            nombres = np.array([bool(re.search(sin, c, re.I)) for c in self._nombres])
            m &= ~self._es_div(sin, nombres)[0]
        if sin_hojas and getattr(self, "hoja", None) is not None and self.hoja.any():
            m &= ~_hojas_en_diagonal(self.s, self.hoja, m)
        return self.s[m]

    def _es_div(self, regex: str, nombres=None):
        if regex not in self._div_cache:
            nombres = np.array([bool(re.search(regex, c, re.I)) for c in self._nombres]) if nombres is None else nombres
            todas_div = nombres[np.minimum(self._capa, len(nombres) - 1)]
            d = self._todas[todas_div]
            # máscara sobre self.s (muros): los muros que también son divisores
            q = lambda a: np.round(a / 0.001).astype(np.int64)
            claves = set(map(tuple, q(d)))
            en_s = np.array([tuple(r) in claves for r in q(self.s)], dtype=bool) if len(d) else np.zeros(len(self.s), bool)
            self._div_cache[regex] = (en_s, d)
        return self._div_cache[regex]

    def acabados(self, x0, y0, x1, y1) -> np.ndarray:
        """Líneas de impermeabilización que dibujó el arquitecto (capa con «IMPER», nunca las SQ): marcan la cara
        del muro detrás del azulejo y el aplanado."""
        if self._todas is None:
            return np.zeros((0, 4))
        if "_sin_sq" not in self._div_cache:
            no_sq = np.array([("IMPER" in c.upper()) and not c.upper().startswith(("SQ-", "SQ_")) for c in self._nombres])
            self._div_cache["_sin_sq"] = self._todas[no_sq[np.minimum(self._capa, len(no_sq) - 1)]]
        d = self._div_cache["_sin_sq"]
        m = (np.maximum(d[:, 0], d[:, 2]) >= x0) & (np.minimum(d[:, 0], d[:, 2]) <= x1) & \
            (np.maximum(d[:, 1], d[:, 3]) >= y0) & (np.minimum(d[:, 1], d[:, 3]) <= y1)
        return d[m]

    def caras(self, x0, y0, x1, y1) -> np.ndarray:
        """Líneas de acabado (capa con «ACABAD»): la cara terminada del muro, adentro del muro."""
        if self._todas is None:
            return np.zeros((0, 4))
        if "_caras" not in self._div_cache:
            si = np.array(["ACABAD" in c.upper() for c in self._nombres])
            self._div_cache["_caras"] = self._todas[si[np.minimum(self._capa, len(si) - 1)]]
        d = self._div_cache["_caras"]
        m = (np.maximum(d[:, 0], d[:, 2]) >= x0) & (np.minimum(d[:, 0], d[:, 2]) <= x1) & \
            (np.maximum(d[:, 1], d[:, 3]) >= y0) & (np.minimum(d[:, 1], d[:, 3]) <= y1)
        return d[m]

    def divisores(self, regex: str, x0, y0, x1, y1):
        if self._todas is None:
            return np.zeros((0, 4))
        d = self._es_div(regex)[1]
        m = (np.maximum(d[:, 0], d[:, 2]) >= x0) & (np.minimum(d[:, 0], d[:, 2]) <= x1) & \
            (np.maximum(d[:, 1], d[:, 3]) >= y0) & (np.minimum(d[:, 1], d[:, 3]) <= y1)
        return d[m]

    def hay_extremo(self, x: float, y: float) -> bool:
        qx, qy = round(x / 0.02), round(y / 0.02)
        k = [(qx + dx) * 10_000_000 + (qy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
        i = np.searchsorted(self.claves, k)
        i = np.minimum(i, len(self.claves) - 1)
        return bool(np.any(self.claves[i] == k))


def _hojas_en_diagonal(s: np.ndarray, hoja: np.ndarray, m: np.ndarray) -> np.ndarray:
    """Líneas de puerta o cancel que no van a escuadra con los muros de la ventana (la hoja abierta en diagonal y
    el arco de giro): no limitan el cuarto. Los muros y el cancel fijo sí van a escuadra."""
    fuera = np.zeros(len(s), bool)
    idx = np.nonzero(m & hoja)[0]
    base = np.nonzero(m & ~hoja)[0]
    if not len(idx) or not len(base):
        return fuera
    d = s[base]
    largo = np.hypot(d[:, 2] - d[:, 0], d[:, 3] - d[:, 1])
    ang = np.mod(np.arctan2(d[:, 3] - d[:, 1], d[:, 2] - d[:, 0]), np.pi / 2)
    # dirección dominante (módulo 90°) pesada por largo, con promedio circular
    th = np.arctan2((largo * np.sin(4 * ang)).sum(), (largo * np.cos(4 * ang)).sum()) / 4
    h = s[idx]
    a = np.mod(np.arctan2(h[:, 3] - h[:, 1], h[:, 2] - h[:, 0]) - th, np.pi / 2)
    desv = np.minimum(a, np.pi / 2 - a)
    fuera[idx[desv > math.radians(5)]] = True
    return fuera


def _direccion(seg: np.ndarray) -> float:
    """Dirección dominante de los muros (módulo 90°), pesada por largo."""
    if not len(seg):
        return 0.0
    largo = np.hypot(seg[:, 2] - seg[:, 0], seg[:, 3] - seg[:, 1])
    ang = np.mod(np.arctan2(seg[:, 3] - seg[:, 1], seg[:, 2] - seg[:, 0]), np.pi / 2)
    return float(np.arctan2((largo * np.sin(4 * ang)).sum(), (largo * np.cos(4 * ang)).sum()) / 4)


def _rasterizar(seg: np.ndarray, x0: float, y0: float, W: int, H: int) -> np.ndarray:
    muro = np.zeros((H, W), dtype=bool)
    if not len(seg):
        return muro
    a = (seg[:, :2] - (x0, y0)) / RES
    b = (seg[:, 2:] - (x0, y0)) / RES
    largo = np.hypot(*(b - a).T)
    n = np.minimum(np.ceil(largo * 2).astype(np.int64) + 1, 20000)
    idx = np.repeat(np.arange(len(seg)), n)
    t = (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)) / np.maximum(np.repeat(n - 1, n), 1)
    px = a[idx, 0] + (b[idx, 0] - a[idx, 0]) * t
    py = a[idx, 1] + (b[idx, 1] - a[idx, 1]) * t
    ix = np.floor(px).astype(np.int64); iy = np.floor(py).astype(np.int64)
    ok = (ix >= 0) & (iy >= 0) & (ix < W) & (iy < H)
    muro[iy[ok], ix[ok]] = True
    return muro


def _dilatar(m: np.ndarray, r: int) -> np.ndarray:
    if r <= 0:
        return m.copy()
    out = m.copy()
    for d in range(1, r + 1):
        out[:, d:] |= m[:, :-d]; out[:, :-d] |= m[:, d:]
    m2 = out.copy()
    for d in range(1, r + 1):
        out[d:, :] |= m2[:-d, :]; out[:-d, :] |= m2[d:, :]
    return out


def _rellenar(libre: np.ndarray, sx: int, sy: int, limite: int, parcial: list | None = None) -> np.ndarray | None:
    """Relleno por renglones. None si toca la orilla o pasa del límite de pixeles (no está cerrado).
    Si se da `parcial`, ahí queda lo recorrido cuando no cierra (para no volver a intentar desde ahí)."""
    H, W = libre.shape
    m = np.zeros_like(libre)
    pila = [(sx, sy)]
    n = 0
    fila_libre = libre
    while pila:
        x, y = pila.pop()
        if m[y, x] or not fila_libre[y, x]:
            continue
        r = fila_libre[y]
        xi = x
        while xi > 0 and r[xi - 1] and not m[y, xi - 1]:
            xi -= 1
        xf = x
        while xf < W - 1 and r[xf + 1] and not m[y, xf + 1]:
            xf += 1
        if xi == 0 or xf == W - 1 or y == 0 or y == H - 1:
            if parcial is not None:
                m[y, xi:xf + 1] = True; parcial.append(m)
            return None
        m[y, xi:xf + 1] = True
        n += xf - xi + 1
        if n > limite:
            if parcial is not None:
                parcial.append(m)
            return None
        for yy in (y - 1, y + 1):
            seg = fila_libre[yy, xi:xf + 1] & ~m[yy, xi:xf + 1]
            if seg.any():
                # una semilla por tramo libre del renglón vecino
                d = np.diff(np.concatenate(([0], seg.astype(np.int8), [0])))
                for ini in np.nonzero(d == 1)[0]:
                    pila.append((xi + int(ini), yy))
    return m


def _contorno(m: np.ndarray) -> list[tuple[int, int]]:
    H, W = m.shape
    ys, xs = np.nonzero(m)
    i0 = int(np.lexsort((xs, ys))[0])
    inicio = (int(xs[i0]), int(ys[i0]))
    D = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
    cont = [inicio]; cur = inicio; b = 4
    for _ in range(400000):
        hallado = False
        for t in range(1, 9):
            d = (b + t) % 8
            nx, ny = cur[0] + D[d][0], cur[1] + D[d][1]
            if 0 <= nx < W and 0 <= ny < H and m[ny, nx]:
                pd = (b + t - 1) % 8
                qx, qy = cur[0] + D[pd][0], cur[1] + D[pd][1]
                b = D.index((qx - nx, qy - ny)) if (qx - nx, qy - ny) in D else 4
                cur = (nx, ny); hallado = True
                break
        if not hallado or cur == inicio:
            break
        cont.append(cur)
    return cont


def _rdp(pts, tol):
    if len(pts) < 3:
        return pts
    (ax, ay), (bx, by) = pts[0], pts[-1]
    L = math.hypot(bx - ax, by - ay) or 1.0
    dm, im = 0.0, 0
    for i in range(1, len(pts) - 1):
        d = abs((bx - ax) * (ay - pts[i][1]) - (ax - pts[i][0]) * (by - ay)) / L
        if d > dm:
            dm, im = d, i
    if dm > tol:
        return _rdp(pts[: im + 1], tol)[:-1] + _rdp(pts[im:], tol)
    return [pts[0], pts[-1]]


def _limpiar(p, tol):
    p = list(p)
    cambio = True
    while cambio and len(p) > 3:
        cambio = False
        for i in range(len(p)):
            if len(p) <= 3:
                break
            a, b, c = p[i - 1], p[i], p[(i + 1) % len(p)]
            abx, aby, bcx, bcy = b[0] - a[0], b[1] - a[1], c[0] - b[0], c[1] - b[1]
            lab, lbc = math.hypot(abx, aby), math.hypot(bcx, bcy)
            if lab < tol or lbc < tol:
                p.pop(i); cambio = True; break
            cruz = abs(abx * bcy - aby * bcx) / (lab * lbc)
            if cruz < 0.03 or (abx * bcx + aby * bcy < 0 and cruz < 0.25):
                p.pop(i); cambio = True; break
    return p


def _pegar(pts, seg: np.ndarray, tol: float):
    """Cada esquina al extremo de línea más cercano (si hay uno a menos de tol)."""
    if not len(seg):
        return pts
    e = np.concatenate([seg[:, :2], seg[:, 2:]])
    out = []
    for x, y in pts:
        d = np.hypot(e[:, 0] - x, e[:, 1] - y)
        i = int(np.argmin(d))
        out.append((float(e[i, 0]), float(e[i, 1])) if d[i] <= tol else (x, y))
    return out


def _empujar(pts, seg: np.ndarray, maximo: float = 0.05, hacia: int = 1, al_ultimo: bool = False) -> list:
    """Si el arquitecto dibujó la impermeabilización (capa «IMPER…») pegada al muro, detrás del azulejo y el
    aplanado, cada lado se recorre hacia afuera hasta esa línea. Nunca más de `maximo`.
    Con `hacia=-1` se recorre hacia adentro (la cara del acabado, capa «…ACABADO…», como mide Kirah).
    Con `al_ultimo`, hasta la última línea dentro de `maximo` (la cara interior de un muro dibujado con varias).
    Con `hacia=0`, a la línea más cercana de cualquier lado."""
    n = len(pts)
    if n < 3 or not len(seg):
        return pts
    area_firmada = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n)) / 2
    signo = 1 if area_firmada > 0 else -1
    a = seg[:, :2]; d = seg[:, 2:] - a
    L = np.hypot(d[:, 0], d[:, 1]); ok = L > 1e-6
    a, d, L = a[ok], d[ok], L[ok]
    u = d / L[:, None]
    lineas = []  # cada lado: (punto, dirección unitaria) después de empujar
    for i in range(n):
        p0 = np.array(pts[i], float); p1 = np.array(pts[(i + 1) % n], float)
        e = p1 - p0; le = float(np.hypot(*e))
        if le < 1e-6:
            lineas.append((p0, e)); continue
        t = e / le
        normal = np.array([t[1], -t[0]]) * signo * (hacia or 1)  # hacia afuera (o adentro)
        paralela = np.abs(u[:, 0] * t[1] - u[:, 1] * t[0]) < 0.035
        dist = (a - p0) @ normal
        s0 = (a - p0) @ t; s1 = s0 + (d @ t)
        traslape = np.minimum(np.maximum(s0, s1), le) - np.maximum(np.minimum(s0, s1), 0)
        if hacia == 0:  # a la línea más cercana, de cualquier lado
            cand = dist[paralela & (traslape >= 0.5 * le) & (np.abs(dist) <= maximo)]
            off = float(cand[np.argmin(np.abs(cand))]) if len(cand) else 0.0
        else:
            cand = np.sort(dist[paralela & (traslape >= 0.5 * le) & (dist > 0.002) & (dist <= maximo)])
            off = float(cand[-1] if al_ultimo else cand[0]) if len(cand) else 0.0
        lineas.append((p0 + normal * off, t))
    out = []
    for i in range(n):
        (pa, ta), (pb, tb) = lineas[i - 1], lineas[i]
        den = ta[0] * tb[1] - ta[1] * tb[0]
        if abs(den) < 1e-9:
            out.append((float(pb[0]), float(pb[1]))); continue
        k = ((pb[0] - pa[0]) * tb[1] - (pb[1] - pa[1]) * tb[0]) / den
        q = pa + ta * k
        if np.hypot(*(q - np.array(pts[i]))) > maximo * 2:  # esquina rara: se deja como estaba
            q = np.array(pts[i], float)
        out.append((float(q[0]), float(q[1])))
    return out


def _area(pts) -> float:
    return abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))) / 2


def _dentro(px, py, pts) -> bool:
    d = False
    for i in range(len(pts)):
        x1, y1 = pts[i]; x2, y2 = pts[(i + 1) % len(pts)]
        if (y1 > py) != (y2 > py) and px < (x2 - x1) * (py - y1) / (y2 - y1) + x1:
            d = not d
    return d


def _geodilatar(m: np.ndarray, bloqueo: np.ndarray, r: int) -> np.ndarray:
    out = m.copy()
    for _ in range(r):
        out = _dilatar(out, 1) & ~bloqueo
    return out | m


CELDA_MAX = 1.1  # m²: un cuartito más grande detrás de un sardinel ya es otro espacio (el inodoro), no se junta


def _etiquetar(libre: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Componentes conexas (4 vecinos) de los pixeles libres, por tramos de renglón.
    Regresa (etiquetas, tamaño por etiqueta, toca la orilla por etiqueta); la etiqueta 0 es «no libre»."""
    H, W = libre.shape
    d = np.diff(np.pad(libre.astype(np.int8), ((0, 0), (1, 1))), axis=1)
    fy, fx = np.nonzero(d == 1)
    _, gx = np.nonzero(d == -1)  # mismo orden: renglón por renglón, de izquierda a derecha
    n = len(fy)
    padre = np.arange(n)

    def raiz(i):
        while padre[i] != i:
            padre[i] = padre[padre[i]]
            i = padre[i]
        return i

    inicio_fila = np.searchsorted(fy, np.arange(H + 1))
    for y in range(1, H):
        a0, a1 = inicio_fila[y - 1], inicio_fila[y]
        b0, b1 = a1, inicio_fila[y + 1]
        i, k = a0, b0
        while i < a1 and k < b1:
            if fx[i] < gx[k] and fx[k] < gx[i]:  # se traslapan
                ri, rk = raiz(i), raiz(k)
                if ri != rk:
                    padre[rk] = ri
            if gx[i] < gx[k]:
                i += 1
            else:
                k += 1
    raices = np.array([raiz(i) for i in range(n)], dtype=np.int64)
    _, comp = np.unique(raices, return_inverse=True)
    comp = comp + 1
    lab = np.zeros((H, W), dtype=np.int32)
    largos = gx - fx
    filas = np.repeat(fy, largos)
    cols = np.repeat(fx, largos) + (np.arange(largos.sum()) - np.repeat(np.cumsum(largos) - largos, largos))
    lab[filas, cols] = np.repeat(comp, largos)
    tam = np.bincount(lab.ravel(), minlength=comp.max() + 1 if n else 1)
    orilla = np.zeros_like(tam, dtype=bool)
    for borde in (lab[0], lab[-1], lab[:, 0], lab[:, -1]):
        orilla[borde] = True
    orilla[0] = True
    return lab, tam, orilla


def _franja(libre: np.ndarray, sx: int, sy: int, a: np.ndarray) -> np.ndarray | None:
    """Franja delgada a lo largo del área (pretil, jardinera, entre el muro y el borde de losa) que sigue de largo
    hacia las áreas vecinas: se corta a la altura de las esquinas del área (como si el muro divisorio siguiera)."""
    ys, xs = np.nonzero(a)
    y0, y1, x0, x1 = ys.min(), ys.max(), xs.min(), xs.max()
    H, W = libre.shape
    sal = int(round(0.6 / RES))
    for vy0, vy1, vx0, vx1, eje in ((y0, y1, max(x0 - sal, 0), min(x1 + sal, W - 1), "x"),
                                     (max(y0 - sal, 0), min(y1 + sal, H - 1), x0, x1, "y")):
        cx, cy = min(max(sx, vx0), vx1), min(max(sy, vy0), vy1)
        if not libre[cy, cx]:
            continue
        sub = np.zeros((vy1 - vy0 + 3, vx1 - vx0 + 3), dtype=bool)
        sub[1:-1, 1:-1] = libre[vy0:vy1 + 1, vx0:vx1 + 1]
        lado = (y1 - y0 + 1) if eje == "x" else (x1 - x0 + 1)
        b = _rellenar(sub, cx - vx0 + 1, cy - vy0 + 1, int(lado * 0.3 / RES * 1.1) + 10)
        if b is None:
            continue
        bys, bxs = np.nonzero(b[1:-1, 1:-1])
        ancho = (bxs.max() - bxs.min() + 1) if eje == "x" else (bys.max() - bys.min() + 1)
        largo = (bys.max() - bys.min() + 1) if eje == "x" else (bxs.max() - bxs.min() + 1)
        llega = (bxs.min() == 0 or bxs.max() == vx1 - vx0) if eje == "x" else (bys.min() == 0 or bys.max() == vy1 - vy0)
        # solo una franja angosta (≤ 0.3 m), a lo largo de casi toda el área y que no llega a la orilla de la ventana
        if ancho * RES <= 0.3 and largo >= 0.8 * lado and not llega:
            out = np.zeros_like(a)
            out[vy0:vy1 + 1, vx0:vx1 + 1] = b[1:-1, 1:-1]
            return out
    return None


def _fusionar(a: np.ndarray, muro: np.ndarray, div: np.ndarray, limite: int, r: int, celda_max: float = CELDA_MAX,
              franjas: bool = False) -> np.ndarray:
    """Junta al área los cuartitos cerrados que solo la separan líneas divisoras (sardinel, banca),
    sin cruzar muros y sin pasar del límite. Al final las líneas divisoras de en medio quedan dentro."""
    libre = ~(muro | div)
    lab, tam, orilla = _etiquetar(libre)
    cel = int(celda_max / RES / RES)
    dentro = np.bincount(lab[a], minlength=len(tam))
    descartadas: set = set(np.nonzero(dentro == tam)[0].tolist()) | {0}  # las que ya están completas en el área
    probadas: set = set()
    for _ in range(40):
        anillo = _geodilatar(a, muro, r) & libre & ~a
        candidatas = [int(e) for e in np.unique(lab[anillo]) if int(e) not in descartadas]
        if not candidatas:
            break
        nuevo = False
        for e in candidatas:
            b = None
            if not orilla[e] and tam[e] <= min(cel, max(limite - int(a.sum()), 0)):
                b = lab == e
                ys2, xs2 = np.nonzero(b)
                largo = max(xs2.max() - xs2.min(), ys2.max() - ys2.min()) + 1
                if largo * RES > 2.5 and len(xs2) / largo * RES < 0.3 and (b & _dilatar(a, r)).sum() < 0.5 * len(xs2):
                    b = None  # franja larga y delgada que solo toca el cuarto en una punta (muro que se mete)
            elif franjas and (e, int(a.sum())) not in probadas:
                probadas.add((e, int(a.sum())))
                py, px = np.nonzero(anillo & (lab == e))
                for k in np.linspace(0, len(px) - 1, min(12, len(px))).astype(int):
                    b = _franja(libre, int(px[k]), int(py[k]), a)
                    if b is not None and not (b & a).any():
                        break
                    b = None
            if b is None and not (franjas and tam[e] > cel):
                descartadas.add(e)
            if b is None:
                continue
            a = a | b
            nuevo = True
        if not nuevo:
            break
    return a | (div & _geodilatar(a, muro, 2))


def cuarto_en(lineas: Lineas, x: float, y: float, amin: float, amax: float, cruza: str | None = None,
              celda_max: float = CELDA_MAX, franjas: bool = False, a_acabado: bool = False) -> tuple[list, float] | None:
    """Contorno del cuarto alrededor de (x, y) o None. Regresa (puntos, hueco cerrado en m).
    `cruza`: capas que parten el cuarto pero no lo limitan (p. ej. sardinel y banca de una regadera, que se mide
    de muro a muro).
    Regadera (cruza sin franjas), en este orden: sin hojas de cancel y sin cerrar vanos (Laguna Flats: la hoja
    abierta la parte); con hojas sin cerrar vanos; con hojas cerrando vanos (Laguna Villas: el cancel abre a
    la regadera y sin cerrar se sale). Cerrar «engordando» muros se come esquinas: va al último.
    `a_acabado`: la cara a la que se mide es la línea del acabado (capa «…ACABAD…») y no el paño del muro;
    se ajusta por obra (Christopher, 11-dic: Laguna Flats mide a acabado, Ocean Villas II a paño)."""
    if cruza and not franjas:
        for sin_hojas, huecos in ((True, (0.0,)), (False, (0.0,)), (False, (0.2, 0.5, 1.0))):
            r = _cuarto_en(lineas, x, y, amin, amax, cruza, celda_max, franjas, sin_hojas, huecos, a_acabado)
            if r:
                return r
        return None
    return _cuarto_en(lineas, x, y, amin, amax, cruza, celda_max, franjas, bool(cruza), (0.0, 0.2, 0.5, 1.0),
                      a_acabado)


def _cuarto_en(lineas: Lineas, x: float, y: float, amin: float, amax: float, cruza: str | None,
               celda_max: float, franjas: bool, sin_hojas: bool, huecos: tuple,
               a_acabado: bool = False) -> tuple[list, float] | None:
    lado = min(max(math.sqrt(amax) * 2.2, 8.0), 90.0)
    x0, y0 = x - lado / 2, y - lado / 2
    W = H = int(lado / RES)
    seg = lineas.en_caja(x0, y0, x0 + lado, y0 + lado, sin=cruza, sin_hojas=sin_hojas)
    muro = _rasterizar(seg, x0, y0, W, H)
    div = _rasterizar(lineas.divisores(cruza, x0, y0, x0 + lado, y0 + lado), x0, y0, W, H) if cruza else np.zeros_like(muro)
    todo = muro | div
    sx, sy = int((x - x0) / RES), int((y - y0) / RES)
    limite = int(amax / RES / RES * 1.05)
    for hueco in huecos:
        r = int(round(hueco / 2 / RES))
        bloqueo = _dilatar(todo, r)
        libre = ~bloqueo
        # la semilla puede caer sobre una línea (texto encima de un muro): se busca el libre más cercano
        if not libre[sy, sx]:
            ys, xs = np.nonzero(libre[max(0, sy - 20):sy + 21, max(0, sx - 20):sx + 21])
            if not len(xs):
                continue
            k = int(np.argmin((xs - min(20, sx)) ** 2 + (ys - min(20, sy)) ** 2))
            sx2, sy2 = int(xs[k]) + max(0, sx - 20), int(ys[k]) + max(0, sy - 20)
        else:
            sx2, sy2 = sx, sy
        m = _rellenar(libre, sx2, sy2, limite)
        if m is None:
            continue
        if r:
            m = _dilatar(m, r) & ~todo  # regresa hasta la cara del muro
        if cruza:
            m = _fusionar(m, muro, div, limite, int(round(0.2 / RES)), celda_max, franjas)
        a = m.sum() * RES * RES
        if not amin <= a <= amax:
            return None
        m = _dilatar(m, 1)  # el borde queda sobre la línea del muro, no un pixel adentro
        cont = _contorno(m)
        if len(cont) < 4:
            return None
        lejos = max(range(len(cont)), key=lambda i: (cont[i][0] - cont[0][0]) ** 2 + (cont[i][1] - cont[0][1]) ** 2)
        simple = _rdp(cont[: lejos + 1], 1.5)[:-1] + _rdp(cont[lejos:] + [cont[0]], 1.5)[:-1]
        mundo = [(x0 + (px + 0.5) * RES, y0 + (py + 0.5) * RES) for px, py in simple]
        segp = np.concatenate([seg, lineas.divisores(cruza, x0, y0, x0 + lado, y0 + lado)]) if cruza else seg
        mundo = _limpiar(_pegar(mundo, segp, 0.08), 0.03)
        if cruza and len(mundo) >= 3:
            mundo = _empujar(mundo, lineas.acabados(x0, y0, x0 + lado, y0 + lado))
            if a_acabado:
                mundo = _empujar(mundo, lineas.caras(x0, y0, x0 + lado, y0 + lado), 0.06, -1)
        if len(mundo) < 3 or not amin <= _area(mundo) <= amax:
            return None
        return [[round(px, 4), round(py, 4)] for px, py in mundo], hueco
    return None


COLADERA = re.compile(r"colader|drain|desag", re.I)


def pendientes(plano) -> list:
    """Abanicos de pendiente del plano (se calculan una vez por plano)."""
    c = getattr(plano, "_pendientes", None)
    if c is None:
        c = _pendientes(plano)
        try:
            plano._pendientes = c
        except Exception:
            pass
    return c


def _pendientes(plano) -> list[tuple[float, float, float, float]]:
    """Líneas de pendiente de las regaderas: 3 o más líneas (de 0.3 a 3.5 m, en capas que no son muro) que salen
    del mismo punto junto a una coladera, hacia las esquinas. Regresa (x, y) del centro de cada abanico y (x, y)
    del punto de donde salen. Si el arquitecto las dibuja, cada regadera tiene las suyas."""
    if not len(plano.seg) or not len(plano.seg_capa):
        return []
    s = np.frombuffer(bytes(plano.seg), dtype=np.float32).reshape(-1, 4).astype(np.float64)
    capa = np.frombuffer(bytes(plano.seg_capa), dtype=np.uint16)
    if len(capa) != len(s):
        return []
    cols = np.array([(x, y) for n, _c, x, y in plano.bloques if COLADERA.search(n)], dtype=np.float64).reshape(-1, 2)
    if not len(cols):
        return []
    no_muro = np.array([not (ES_MURO.search(c) and not NO_ES_MURO.search(c)) and not HOJA.search(c)
                        for c in plano.capas_seg] or [False])
    sel = no_muro[np.minimum(capa, len(no_muro) - 1)]
    f = s[sel]; fc = capa[sel].astype(np.int64)
    largo = np.hypot(f[:, 2] - f[:, 0], f[:, 3] - f[:, 1])
    ok = (largo > 0.3) & (largo < 3.5)
    f = f[ok]; fc = fc[ok]
    if not len(f):
        return []
    e = np.round(np.concatenate([f[:, :2], f[:, 2:]]) / 0.01).astype(np.int64)
    clave = e[:, 0] * 100_000_000 + e[:, 1]
    u, inv, n = np.unique(clave, return_inverse=True, return_counts=True)
    nf = len(f)
    # pares de extremos unidos por una línea del mismo grupo (para descartar cajas con «X», p. ej. cubos de instalaciones)
    unidos = set(zip(fc.tolist(), clave[:nf].tolist(), clave[nf:].tolist()))
    # muros cercanos, para saber qué línea va en diagonal
    es_muro = np.array([bool(ES_MURO.search(c)) and not NO_ES_MURO.search(c) for c in plano.capas_seg] or [False])
    w = s[es_muro[np.minimum(capa, len(es_muro) - 1)]]
    w = w[np.hypot(w[:, 2] - w[:, 0], w[:, 3] - w[:, 1]) > 0.3]
    wx = (w[:, 0] + w[:, 2]) / 2; wy = (w[:, 1] + w[:, 3]) / 2
    salida = []
    # solo los puntos a menos de 0.6 m de una coladera (rejilla de 1 m para no comparar todos contra todos)
    rej: dict = {}
    for i, (x, y) in enumerate(cols):
        rej.setdefault((int(math.floor(x)), int(math.floor(y))), []).append(i)
    cand = np.nonzero(n >= 2)[0]
    orden = np.argsort(inv, kind="stable")
    ini = np.searchsorted(inv[orden], np.arange(len(u)))
    ou = e[orden[ini[cand]]] * 0.01
    cerca_col = []
    for k, (x, y) in zip(cand, ou):
        gx, gy = int(math.floor(x)), int(math.floor(y))
        ii = [i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for i in rej.get((gx + dx, gy + dy), ())]
        if ii and np.min(np.hypot(cols[ii, 0] - x, cols[ii, 1] - y)) <= 0.6:
            cerca_col.append(k)
    # muros por celda de 5 m
    celda: dict = {}
    for i, (x, y) in enumerate(zip(wx, wy)):
        celda.setdefault((int(x // 5), int(y // 5)), []).append(i)
    for k in cerca_col:
        idx = orden[ini[k]:ini[k] + n[k]]
        o = e[idx[0]] * 0.01
        capas_k = [int(fc[i % nf]) for i in idx]
        comun = max(set(capas_k), key=capas_k.count)
        if capas_k.count(comun) < 2:
            continue  # las pendientes van en una misma capa
        idx = np.array([i for i, c in zip(idx, capas_k) if c == comun])
        otros = np.array([f[i, 2:] if i < nf else f[i - nf, :2] for i in idx])
        cx5, cy5 = int(o[0] // 5), int(o[1] // 5)
        jj = [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in celda.get((cx5 + dx, cy5 + dy), ())]
        ww = w[jj] if jj else w[:0]
        cerca = (np.abs((ww[:, 0] + ww[:, 2]) / 2 - o[0]) < 2.5) & (np.abs((ww[:, 1] + ww[:, 3]) / 2 - o[1]) < 2.5)
        th = _direccion(ww[cerca])
        ang = np.mod(np.arctan2(otros[:, 1] - o[1], otros[:, 0] - o[0]) - th, np.pi / 2)
        diagonales = int((np.minimum(ang, np.pi / 2 - ang) > math.radians(10)).sum())
        casco = _casco([tuple(q) for q in otros] + [tuple(o)])
        if len(idx) >= 3:  # coladera en una esquina: abanico a las otras esquinas (Laguna Flats)
            lejos = [(int(fc[i % nf]), int(clave[i + nf]) if i < nf else int(clave[i - nf])) for i in idx]
            if any((ca, a, b) in unidos or (ca, b, a) in unidos for ca, a in lejos for cb, b in lejos
                   if a != b and ca == cb) and diagonales < 2:
                continue  # las puntas se unen con la misma capa y una sola diagonal: caja con «X» (cubo de inst.)
            if len(casco) < 4 and diagonales < 2:
                continue  # un triángulo no es una regadera con pendientes a sus esquinas
        elif diagonales < 2:
            continue  # coladera a media orilla: dos diagonales a las esquinas de enfrente (Laguna Villas)
        if len(casco) < 3:
            continue
        cx, cy = (otros.sum(0) + o) / (len(otros) + 1)
        salida.append((float(cx), float(cy), float(o[0]), float(o[1]), casco))
    return salida


def _casco(P: list) -> list:
    """Envolvente convexa (cadena monótona)."""
    P = sorted(set((round(x, 4), round(y, 4)) for x, y in P))
    if len(P) < 3:
        return P
    cr = lambda o, a, b: (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo, up = [], []
    for q in P:
        while len(lo) >= 2 and cr(lo[-2], lo[-1], q) <= 0:
            lo.pop()
        lo.append(q)
    for q in reversed(P):
        while len(up) >= 2 and cr(up[-2], up[-1], q) <= 0:
            up.pop()
        up.append(q)
    return lo[:-1] + up[:-1]


def semillas(plano, zonas: list[dict]) -> list[tuple[str, dict, float, float, str]]:
    """(texto, zona, x, y, de_donde) de abanicos de pendiente, textos y bloques."""
    out = []
    reg = next((z for z in zonas if z.get("pendientes")), None)
    pend = pendientes(plano) if reg else []
    for t in list(plano.textos) + list(getattr(plano, "textos_anidados", None) or []):
        tx = " ".join((t.texto or "").split())
        if not tx or len(tx) > 60 or NO_SEMILLA.search(tx):
            continue
        z = zona_de(tx, zonas)
        if z:
            out.append((tx[:60], z, t.x, t.y, "texto"))
    for nombre, _capa, x, y in plano.bloques:
        # bloques: además de las palabras, nombres que solo cuentan en bloques (la «lluvia» de la regadera;
        # en un texto, «lluvia» suele ser bajada pluvial)
        z = zona_de(nombre, zonas) or next((q for q in zonas if q.get("bloques") and zona_de(nombre, [
            {"palabras": q["bloques"]}])), None)
        if z:
            out.append((z["zona"].capitalize(), z, x, y, "bloque"))
    if pend:
        # un abanico de pendientes es regadera solo si tiene cerca (1.5 m) un texto o bloque de regadera;
        # las coladeras de balcones, terrazas y cocinas también tienen pendientes
        pistas = np.array([(x, y) for _t, z, x, y, _d in out if z is reg], dtype=np.float64).reshape(-1, 2)
        suyas = [(reg["zona"].capitalize(), reg, cx, cy, "pendientes") for cx, cy, _ox, _oy, _h in pend
                 if len(pistas) and np.min(np.hypot(pistas[:, 0] - cx, pistas[:, 1] - cy)) <= 1.5]
        out = suyas + out
    return out


def detectar(plano, zonas: list[dict], ocupadas: list[list]) -> tuple[list[dict], list[dict], Lineas]:
    """Áreas detectadas [{pts, nombre, zona, x, y, hueco, de}] y semillas sin cuarto cerrado [{texto, x, y}]."""
    lineas = Lineas(plano)
    hechas: list[dict] = []
    sin_cerrar: list[dict] = []
    sem = semillas(plano, zonas)
    abanicos = pendientes(plano) if any(z.get("pendientes") for z in zonas) else []
    if abanicos:
        # el plano «dibuja pendientes» solo si la mayoría de las pistas de regadera tienen un abanico a 1.5 m
        cen = np.array([(a[0], a[1]) for a in abanicos])
        pistas = [(x, y) for _t, z, x, y, de in sem if z.get("pendientes") and de != "pendientes"]
        con = sum(1 for x, y in pistas if np.min(np.hypot(cen[:, 0] - x, cen[:, 1] - y)) <= 1.5)
        if not pistas or con < 0.5 * len(pistas):
            abanicos = []
            sem = [q for q in sem if q[4] != "pendientes"]
    for texto, z, x, y, de in sem:
        if any(_dentro(x, y, p) for p in ocupadas) or any(_dentro(x, y, h["pts"]) for h in hechas):
            continue
        intentos = [(x, y)]
        if de == "bloque":  # la llave de la regadera está en el muro: se prueba alrededor
            intentos = [(x + dx, y + dy) for r in (0.35, 0.6) for dx, dy in
                        ((r, 0), (-r, 0), (0, r), (0, -r), (r * .7, r * .7), (-r * .7, r * .7), (r * .7, -r * .7), (-r * .7, -r * .7))]
        mejor = None
        for ix, iy in intentos:
            if any(_dentro(ix, iy, h["pts"]) for h in hechas):
                mejor = None
                break
            r = cuarto_en(lineas, ix, iy, z["min"], z["max"], z.get("cruza"), z.get("celda_max", CELDA_MAX), bool(z.get("hasta_borde")),
                          z.get("cara") == "acabado")
            # gana el que cerró sin tapar vanos; entre iguales, el más grande
            if r and (mejor is None or (r[1], -_area(r[0])) < (mejor[1], -_area(mejor[0]))):
                mejor = r
        if abanicos and z.get("pendientes") and len(abanicos) >= 3:
            mejor = _con_pendientes(mejor, abanicos, lineas, x, y, de, z)
        if mejor and z.get("pendientes"):
            rect = _cerrar_en_jamba(mejor[0], lineas, x, y)
            if rect is not mejor[0]:  # se cerró en la proyección del muro: los lados vienen de esquinas de muro
                mejor = (_a_la_cara(rect, lineas, z.get("cara") == "acabado"), mejor[1])
        if mejor and any(_dentro(*_centro(mejor[0]), h["pts"]) for h in hechas):
            mejor = None
        if mejor:
            hechas.append({"pts": mejor[0], "nombre": texto, "zona": z, "x": x, "y": y, "hueco": mejor[1], "de": de})
        elif de == "texto":
            sin_cerrar.append({"texto": texto, "x": round(x, 3), "y": round(y, 3)})
    return hechas, sin_cerrar, lineas


def _cerrar_en_jamba(pts: list, lineas: "Lineas", cx: float, cy: float) -> list:
    """Christopher (11-dic, Laguna Flats): la regadera no cierra en la puerta o el cancel sino en la proyección
    del muro. Si el contorno corre sobre hojas de puerta/cancel (≥ 15 cm), la regadera es el rectángulo a escuadra
    que forman los lados que sí son muro, prolongados a través del vano."""
    if len(pts) < 3 or getattr(lineas, "hoja", None) is None or not lineas.hoja.any():
        return pts
    xs = [q[0] for q in pts]; ys = [q[1] for q in pts]
    m = lineas.hoja & (np.maximum(lineas.s[:, 0], lineas.s[:, 2]) >= min(xs) - .1) & \
        (np.minimum(lineas.s[:, 0], lineas.s[:, 2]) <= max(xs) + .1) & \
        (np.maximum(lineas.s[:, 1], lineas.s[:, 3]) >= min(ys) - .1) & (np.minimum(lineas.s[:, 1], lineas.s[:, 3]) <= max(ys) + .1)
    hojas = lineas.s[m]
    if not len(hojas):
        return pts

    def sobre_hoja(a, b) -> float:
        """Largo del lado a–b que corre pegado (≤ 6 cm) a una hoja."""
        L = math.dist(a, b)
        if L < 1e-6:
            return 0.0
        k = max(2, int(L / 0.05))
        pa, pb = hojas[:, :2], hojas[:, 2:]
        dd = pb - pa; l2 = np.maximum((dd ** 2).sum(1), 1e-12)
        n = 0
        for i in range(k + 1):
            q = np.array([a[0] + (b[0] - a[0]) * i / k, a[1] + (b[1] - a[1]) * i / k])
            t = np.clip(((q - pa) * dd).sum(1) / l2, 0, 1)
            if np.min(np.hypot(*(pa + t[:, None] * dd - q).T)) <= 0.06:
                n += 1
        return L * n / (k + 1)

    def largo_hoja(poly) -> float:
        return sum(sobre_hoja(poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly)))

    flags = [sobre_hoja(pts[i], pts[(i + 1) % len(pts)]) > 0.5 * math.dist(pts[i], pts[(i + 1) % len(pts)])
             for i in range(len(pts))]
    total = largo_hoja(pts)
    if total < 0.15:
        return pts
    n = len(pts)
    # la regadera es el rectángulo a escuadra que forman sus muros: cada muro se prolonga a través del vano
    muro = [pts[k] for k in range(n) if not flags[k]] + [pts[(k + 1) % n] for k in range(n) if not flags[k]]
    if len(muro) < 3:
        return pts
    th = _direccion(lineas.en_caja(min(xs) - 1, min(ys) - 1, max(xs) + 1, max(ys) + 1))
    rect = _rect_alineado(muro, th)
    a0, ar = _area(pts), _area(rect)
    if not 0.6 * a0 <= ar <= 1.6 * a0 or not _dentro(cx, cy, rect):
        return pts
    return [(round(x, 4), round(y, 4)) for x, y in rect]


ESTRUCTURA = r"muro|column|estructur|concreto"


def _mascara_poligono(pts, x0: float, y0: float, W: int, H: int) -> np.ndarray:
    """Pixeles dentro del polígono (par-impar por renglón, al centro de cada pixel)."""
    P = np.asarray(pts, dtype=np.float64)
    Q = np.roll(P, -1, axis=0)
    ys = y0 + (np.arange(H) + 0.5) * RES
    xs = x0 + (np.arange(W) + 0.5) * RES
    m = np.zeros((H, W), dtype=bool)
    for (ax, ay), (bx, by) in zip(P, Q):
        if ay == by:
            continue
        cruza = (ys >= min(ay, by)) & (ys < max(ay, by))
        if not cruza.any():
            continue
        xc = ax + (ys[cruza] - ay) * (bx - ax) / (by - ay)
        filas = np.nonzero(cruza)[0]
        m[filas] ^= xs[None, :] < xc[:, None]
    return m


def sin_estructura(pts: list, lineas: "Lineas", regex: str = ESTRUCTURA) -> list:
    """Christopher (11-dic, terrazas de Laguna Flats): el muro o la columna de estructura no es parte del área.
    Se quita del polígono lo que queda entre las líneas de muro/columna (todo lo que no tiene al menos 25 cm
    libres de ancho); si no cambia más de 1 % o se parte en pedazos parecidos, se deja como estaba.
    También en regaderas (11-dic): el área llega al paño INTERIOR del muro (o al acabado, si la obra mide a
    acabado) y no entra a la columna de la esquina."""
    if len(pts) < 3:
        return pts
    xs = [q[0] for q in pts]; ys = [q[1] for q in pts]
    x0, y0 = min(xs) - 0.3, min(ys) - 0.3
    W, H = int((max(xs) - x0 + 0.3) / RES) + 1, int((max(ys) - y0 + 0.3) / RES) + 1
    if W * H > 9_000_000:
        return pts
    poli = _mascara_poligono(pts, x0, y0, W, H)
    muro = _rasterizar(lineas.divisores(regex, x0, y0, x0 + W * RES, y0 + H * RES), x0, y0, W, H)
    if not (muro & poli).any():
        return pts
    libre = poli & ~muro
    lab, tam, _ = _etiquetar(libre)
    angosto = _dilatar(~libre, 5)  # lo que no tiene 25 cm libres (el hueco entre las dos caras de un muro)
    vivos = np.unique(lab[~angosto & libre])
    vivos = vivos[vivos > 0]
    if not len(vivos):
        return pts
    orden = vivos[np.argsort(-tam[vivos])]
    if len(orden) > 1 and tam[orden[1]] > 0.1 * tam[orden[0]]:
        return pts
    m = _dilatar(lab == orden[0], 1) & poli  # el borde queda sobre la cara del muro
    a0 = _area(pts)
    if abs(m.sum() * RES * RES - a0) <= 0.01 * a0 or m.sum() * RES * RES < 0.5 * a0:
        return pts
    cont = _contorno(m)
    if len(cont) < 4:
        return pts
    lejos = max(range(len(cont)), key=lambda i: (cont[i][0] - cont[0][0]) ** 2 + (cont[i][1] - cont[0][1]) ** 2)
    simple = _rdp(cont[: lejos + 1], 1.5)[:-1] + _rdp(cont[lejos:] + [cont[0]], 1.5)[:-1]
    mundo = [(x0 + (px + 0.5) * RES, y0 + (py + 0.5) * RES) for px, py in simple]
    seg = np.concatenate([lineas.divisores(regex, x0, y0, x0 + W * RES, y0 + H * RES),
                          np.array([[*pts[i], *pts[(i + 1) % len(pts)]] for i in range(len(pts))])])
    mundo = _limpiar(_pegar(mundo, seg, 0.06), 0.03)
    if len(mundo) < 3:
        return pts
    return [(round(x, 4), round(y, 4)) for x, y in mundo]


def _a_la_cara(pts: list, lineas: "Lineas", a_acabado: bool) -> list:
    """Christopher (11-dic, Laguna Flats): la regadera llega al paño INTERIOR del muro y no entra a la columna.
    1) se quita lo que cae entre caras de muro o columna (la columna de la esquina);
    2) cada lado se lleva, por tramos, a la primera cara desde adentro (de 6 cm adentro a 30 cm afuera): la cara
       interior del muro o su acabado, o solo la línea del acabado si la obra mide a acabado. Si el muro hace un quiebre (columna,
       ducto), el lado lo sigue en escalón. Los tramos sin muro (cancel, vano) se quedan donde están."""
    r = sin_estructura(pts, lineas, ESTRUCTURA + "|acabad")
    xs = [q[0] for q in r]; ys = [q[1] for q in r]
    caja = (min(xs) - .5, min(ys) - .5, max(xs) + .5, max(ys) + .5)
    # la primera cara desde adentro, como el relleno del cuarto (que se detiene en la primera línea)
    caras = lineas.caras(*caja) if a_acabado else lineas.divisores(ESTRUCTURA + "|acabad", *caja)
    q = _escalonar(r, caras)
    if len(q) < 3 or not 0.85 * _area(r) <= _area(q) <= 1.2 * _area(r):
        return r
    return [(round(x, 4), round(y, 4)) for x, y in q]


def _escalonar(pts: list, seg: np.ndarray, adentro: float = 0.06, afuera: float = 0.30, paso: float = 0.05,
               minimo: float = 0.12, salto: float = 0.035) -> list:
    n = len(pts)
    if n < 3 or not len(seg):
        return pts
    sa = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
    signo = 1 if sa > 0 else -1
    a = seg[:, :2].astype(float); d = seg[:, 2:].astype(float) - a
    L = np.hypot(d[:, 0], d[:, 1]); ok = L > 1e-6
    a, d, L = a[ok], d[ok], L[ok]
    u = d / L[:, None]
    tramos = []  # por lado: [(s0, s1, desplazamiento)], con su punto de inicio, dirección y normal hacia afuera
    for i in range(n):
        p0 = np.array(pts[i], float); p1 = np.array(pts[(i + 1) % n], float)
        e = p1 - p0; le = float(np.hypot(*e))
        if le < 1e-6:
            continue
        t = e / le; nf = np.array([t[1], -t[0]]) * signo
        par = np.abs(u[:, 0] * t[1] - u[:, 1] * t[0]) < 0.035
        dist = (a - p0) @ nf
        s0 = (a - p0) @ t; s1 = s0 + d @ t
        lo, hi = np.minimum(s0, s1), np.maximum(s0, s1)
        m = par & (dist >= -adentro) & (dist <= afuera)
        k = max(2, int(le / paso))
        offs = []
        for j in range(k):
            sc = (j + 0.5) * le / k
            c = m & (lo <= sc) & (hi >= sc)
            offs.append(float(dist[c].min()) if c.any() else None)
        # tramos con el mismo desplazamiento (± salto)
        runs = []
        for j, o in enumerate(offs):
            if runs and abs((o or 0.0) - (runs[-1][2] or 0.0)) <= 0.005:
                runs[-1][1] = j + 1
            else:
                runs.append([j, j + 1, o])
        # tramos parecidos (± salto) o cortos: se unen al vecino más largo, que conserva su cara
        cambio = True
        while cambio and len(runs) > 1:
            cambio = False
            for j, rr in enumerate(runs):
                pegado = [runs[x] for x in (j - 1, j + 1) if 0 <= x < len(runs)
                          and abs((runs[x][2] or 0.0) - (rr[2] or 0.0)) <= salto and runs[x][1] - runs[x][0] >= rr[1] - rr[0]]
                if pegado or (rr[1] - rr[0]) * le / k < minimo:
                    v = [runs[x] for x in (j - 1, j + 1) if 0 <= x < len(runs)]
                    w = max(pegado or v, key=lambda q: q[1] - q[0])
                    w[0], w[1] = min(w[0], rr[0]), max(w[1], rr[1])
                    runs.pop(j); cambio = True
                    break
        tramos.append((p0, t, nf, [(r0 * le / k, r1 * le / k, o or 0.0) for r0, r1, o in runs]))
    if len(tramos) < 3:
        return pts
    out = []
    for i, (p0, t, nf, rs) in enumerate(tramos):
        pp, tp, nfp, rsp = tramos[i - 1]
        # esquina: el último tramo del lado anterior con el primero de este
        qa = pp + nfp * rsp[-1][2]; qb = p0 + nf * rs[0][2]
        den = tp[0] * t[1] - tp[1] * t[0]
        if abs(den) < 1e-9:
            out.append(tuple(qb))
        else:
            kk = ((qb[0] - qa[0]) * t[1] - (qb[1] - qa[1]) * t[0]) / den
            out.append(tuple(qa + tp * kk))
        for (a0, a1, oa), (b0, b1, ob) in zip(rs, rs[1:]):  # escalón
            out.append(tuple(p0 + t * a1 + nf * oa)); out.append(tuple(p0 + t * a1 + nf * ob))
    return [(float(x), float(y)) for x, y in out]


def _centro(pts) -> tuple[float, float]:
    return sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts)


def _rect_alineado(pts: list, th: float) -> list:
    """Rectángulo que encierra los puntos, a escuadra con los muros (ángulo th)."""
    c, s_ = math.cos(th), math.sin(th)
    u = [(x * c + y * s_, -x * s_ + y * c) for x, y in pts]
    a0, a1 = min(q[0] for q in u), max(q[0] for q in u)
    b0, b1 = min(q[1] for q in u), max(q[1] for q in u)
    return [(a * c - b * s_, a * s_ + b * c) for a, b in ((a0, b0), (a1, b0), (a1, b1), (a0, b1))]


def _con_pendientes(mejor, abanicos, lineas: Lineas, x: float, y: float, de: str, z: dict):
    """El plano dibuja pendientes (abanicos de líneas desde la coladera a las esquinas de cada regadera):
    - un cuarto sin abanico no es regadera (nicho, closet, columna…);
    - el cuarto debe medir entre 1.0 y 1.2 veces lo que cubre su abanico (si mide mucho más, se salió a otro
      cuarto; si mide menos, se cortó);
    - si no cuadra y la semilla es el abanico, se usa el abanico: su rectángulo a escuadra con los muros si el
      abanico lo llena (≥ 85 %), o el abanico mismo (regadera en trapecio)."""
    dentro = [a for a in abanicos if mejor and _dentro(a[0], a[1], mejor[0])]
    if mejor and dentro:
        h = max(dentro, key=lambda a: _area(a[4]))
        base = _area(h[4]) * (2 if len(h[4]) == 3 else 1)  # el triángulo cubre la mitad de su rectángulo
        r = _area(mejor[0]) / max(base, 1e-9)
        if 1.0 <= r <= 1.2:
            return mejor
    if de != "pendientes":
        return None
    a = next((a for a in abanicos if abs(a[0] - x) < 1e-6 and abs(a[1] - y) < 1e-6), None)
    if a is None or len(a[4]) < 3:
        return None
    casco = a[4]
    seg = lineas.en_caja(x - 3, y - 3, x + 3, y + 3)
    rect = _rect_alineado(casco, _direccion(seg))
    # triángulo (coladera a media orilla) o abanico que llena su rectángulo: el rectángulo; si no, el abanico
    pol = rect if len(casco) == 3 or _area(casco) >= 0.85 * _area(rect) else casco
    if not z["min"] <= _area(pol) <= z["max"]:
        return None
    return [[round(px, 4), round(py, 4)] for px, py in pol], 0.0


def copiar_a_plantas(hechas: list[dict], lineas: Lineas, titulos, planta_de, ocupadas: list[list]) -> list[dict]:
    """Copias de cada área en las otras plantas donde las mismas esquinas existen (plantas tipo)."""
    copias: list[dict] = []
    if len(titulos) < 2:
        return copias
    todas = [h["pts"] for h in hechas] + list(ocupadas)
    for h in hechas:
        cx = sum(p[0] for p in h["pts"]) / len(h["pts"]); cy = sum(p[1] for p in h["pts"]) / len(h["pts"])
        origen = planta_de(cx, cy)
        t0 = next((t for t in titulos if t.texto[:60] == origen), None)
        if t0 is None:
            continue
        for t in titulos:
            if t is t0:
                continue
            dx0, dy0 = t.x - t0.x, t.y - t0.y
            v0 = h["pts"][0]
            # candidatos de traslado: extremos de línea cerca del primer vértice trasladado (±3 m)
            cerca = lineas.ext[(np.abs(lineas.ext[:, 0] - (v0[0] + dx0)) < 3) & (np.abs(lineas.ext[:, 1] - (v0[1] + dy0)) < 3)]
            vistos = set()
            for ex, ey in cerca[:4000]:
                dx, dy = ex - v0[0], ey - v0[1]
                k = (round(dx, 2), round(dy, 2))
                if k in vistos:
                    continue
                vistos.add(k)
                if all(lineas.hay_extremo(px + dx, py + dy) for px, py in h["pts"]):
                    nuevo = [[round(px + dx, 4), round(py + dy, 4)] for px, py in h["pts"]]
                    ncx, ncy = cx + dx, cy + dy
                    if planta_de(ncx, ncy) != t.texto[:60] or any(_dentro(ncx, ncy, p) for p in todas):
                        continue
                    todas.append(nuevo)
                    copias.append({**h, "pts": nuevo, "x": h["x"] + dx, "y": h["y"] + dy, "de": f"copia de {origen}"})
                    break
    return copias
