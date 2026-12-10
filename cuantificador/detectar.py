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

ESTADO (10-dic-2026): la detección por textos se midió contra las 133 áreas aprobadas de BSL y solo 3 cuadraron
(±10 %): las regaderas tienen sardineles y bancas que las parten y las terrazas llegan al borde de losa, no al
barandal. Queda APAGADA (reglas «detectar_por_texto»: false) hasta tener el criterio de Christopher por zona.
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
# Capas que no forman cuartos (muebles, anotaciones, estructura, simbología).
NO_ES_MURO = re.compile(
    r"mobil|mueble|^a-mue|auto|eje|cota|text|txt|simbolog|proyecc|defpoints|arbol|lumin|piso|nivel|detalle|nota|hatch|"
    r"标注|^00st|viga|column|losa|cimen|pila|cabezal|refuerzo|frontera|disto|punto|revision|propiedad|flor|cajones|"
    r"limite terreno|ductos y pasos",
    re.I,
)

ZONAS_DE_FABRICA = [
    {"zona": "regadera", "palabras": ["REGADERA", "DUCHA", "SHOWER"], "sistema": "SIS-015", "altura": 1.80,
     "grupo": "base", "min": 0.5, "max": 3.5},
    {"zona": "terraza", "palabras": ["TERRAZA", "BALCON", "ROOFTOP", "ROOF GARDEN"], "sistema": "SIS-015",
     "altura": 0.10, "grupo": "base", "min": 1.5, "max": 400},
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

    def _armar(self, s):
        self.s = s
        self.xmin = np.minimum(self.s[:, 0], self.s[:, 2]); self.xmax = np.maximum(self.s[:, 0], self.s[:, 2])
        self.ymin = np.minimum(self.s[:, 1], self.s[:, 3]); self.ymax = np.maximum(self.s[:, 1], self.s[:, 3])
        e = np.concatenate([self.s[:, :2], self.s[:, 2:]])
        q = np.round(e / 0.02).astype(np.int64)
        self.claves = np.unique(q[:, 0] * 10_000_000 + q[:, 1])
        self.ext = e

    def en_caja(self, x0, y0, x1, y1):
        m = (self.xmax >= x0) & (self.xmin <= x1) & (self.ymax >= y0) & (self.ymin <= y1)
        return self.s[m]

    def hay_extremo(self, x: float, y: float) -> bool:
        qx, qy = round(x / 0.02), round(y / 0.02)
        k = [(qx + dx) * 10_000_000 + (qy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
        i = np.searchsorted(self.claves, k)
        i = np.minimum(i, len(self.claves) - 1)
        return bool(np.any(self.claves[i] == k))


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


def _rellenar(libre: np.ndarray, sx: int, sy: int, limite: int) -> np.ndarray | None:
    """Relleno por renglones. None si toca la orilla o pasa del límite de pixeles (no está cerrado)."""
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
            return None
        m[y, xi:xf + 1] = True
        n += xf - xi + 1
        if n > limite:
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


def _area(pts) -> float:
    return abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))) / 2


def _dentro(px, py, pts) -> bool:
    d = False
    for i in range(len(pts)):
        x1, y1 = pts[i]; x2, y2 = pts[(i + 1) % len(pts)]
        if (y1 > py) != (y2 > py) and px < (x2 - x1) * (py - y1) / (y2 - y1) + x1:
            d = not d
    return d


def cuarto_en(lineas: Lineas, x: float, y: float, amin: float, amax: float) -> tuple[list, float] | None:
    """Contorno del cuarto alrededor de (x, y) o None. Regresa (puntos, hueco cerrado en m)."""
    lado = min(max(math.sqrt(amax) * 2.2, 8.0), 90.0)
    x0, y0 = x - lado / 2, y - lado / 2
    W = H = int(lado / RES)
    seg = lineas.en_caja(x0, y0, x0 + lado, y0 + lado)
    muro = _rasterizar(seg, x0, y0, W, H)
    sx, sy = int((x - x0) / RES), int((y - y0) / RES)
    limite = int(amax / RES / RES * 1.05)
    for hueco in (0.0, 0.2, 0.5, 1.0):
        r = int(round(hueco / 2 / RES))
        bloqueo = _dilatar(muro, r)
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
            m = _dilatar(m, r) & ~muro  # regresa hasta la cara del muro
        a = m.sum() * RES * RES
        if not amin <= a <= amax:
            return None
        cont = _contorno(m)
        if len(cont) < 4:
            return None
        lejos = max(range(len(cont)), key=lambda i: (cont[i][0] - cont[0][0]) ** 2 + (cont[i][1] - cont[0][1]) ** 2)
        simple = _rdp(cont[: lejos + 1], 1.5)[:-1] + _rdp(cont[lejos:] + [cont[0]], 1.5)[:-1]
        mundo = [(x0 + (px + 0.5) * RES, y0 + (py + 0.5) * RES) for px, py in simple]
        mundo = _limpiar(_pegar(mundo, seg, 0.08), 0.03)
        if len(mundo) < 3 or not amin <= _area(mundo) <= amax:
            return None
        return [[round(px, 4), round(py, 4)] for px, py in mundo], hueco
    return None


def semillas(plano, zonas: list[dict]) -> list[tuple[str, dict, float, float, str]]:
    """(texto, zona, x, y, de_donde) de textos y bloques."""
    out = []
    for t in plano.textos:
        tx = " ".join((t.texto or "").split())
        if not tx or len(tx) > 60 or NO_SEMILLA.search(tx):
            continue
        z = zona_de(tx, zonas)
        if z:
            out.append((tx[:60], z, t.x, t.y, "texto"))
    for nombre, _capa, x, y in plano.bloques:
        z = zona_de(nombre, zonas)
        if z:
            out.append((z["zona"].capitalize(), z, x, y, "bloque"))
    return out


def detectar(plano, zonas: list[dict], ocupadas: list[list]) -> tuple[list[dict], list[dict], Lineas]:
    """Áreas detectadas [{pts, nombre, zona, x, y, hueco, de}] y semillas sin cuarto cerrado [{texto, x, y}]."""
    lineas = Lineas(plano)
    hechas: list[dict] = []
    sin_cerrar: list[dict] = []
    for texto, z, x, y, de in semillas(plano, zonas):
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
            r = cuarto_en(lineas, ix, iy, z["min"], z["max"])
            if r and (mejor is None or _area(r[0]) > _area(mejor[0])):
                mejor = r
        if mejor:
            hechas.append({"pts": mejor[0], "nombre": texto, "zona": z, "x": x, "y": y, "hueco": mejor[1], "de": de})
        elif de == "texto":
            sin_cerrar.append({"texto": texto, "x": round(x, 3), "y": round(y, 3)})
    return hechas, sin_cerrar, lineas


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
