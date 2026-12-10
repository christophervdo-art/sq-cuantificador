"""Lámina PDF de vistas marcadas: una página por planta con las áreas aprobadas sobre el plano del cliente.

Es el soporte del generador para el cliente: ID, nombre y m² de cada área, sin precios.
Se escribe el PDF a mano (líneas, rellenos, texto Helvetica y el logo), sin librerías nuevas.
"""
from __future__ import annotations

import json
import time
import zlib
from pathlib import Path

import numpy as np

from .areas import Area

PAG_W, PAG_H = 1224.0, 792.0  # tabloide horizontal (11 × 17 in), en puntos
MARGEN = 28.0
LISTA_W = 330.0
ENCAB_H = 64.0
PIE_H = 26.0
RENGLON = 10.5
NARANJA = (0.80, 0.45, 0.05)
RECURSOS = Path(__file__).resolve().parent / "recursos"
GRUPO = {"base": "Base", "opcional": "Opcional", "por_confirmar": "Por confirmar"}


def _hex(c: str) -> tuple[float, float, float]:
    c = (c or "#888888").lstrip("#")
    try:
        return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return (0.5, 0.5, 0.5)


def _tinte(c, f=0.72):
    return tuple(x + (1 - x) * f for x in c)


def _txt(s: str) -> bytes:
    b = str(s).encode("cp1252", "replace")
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _ancho(s: str, tam: float) -> float:
    return len(str(s)) * tam * 0.5  # Helvetica, promedio


def _corta(s: str, tam: float, ancho: float) -> str:
    s = " ".join(str(s).split())
    if _ancho(s, tam) <= ancho:
        return s
    n = max(1, int(ancho / (tam * 0.5)) - 1)
    return s[:n].rstrip() + "…"


def _f(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


class Pagina:
    def __init__(self):
        self.ops: list[bytes] = []

    def a(self, s: str):
        self.ops.append(s.encode("ascii"))

    def color(self, c, relleno=True):
        self.a(f"{c[0]:.3f} {c[1]:.3f} {c[2]:.3f} {'rg' if relleno else 'RG'}")

    def texto(self, x, y, s, tam=8.0, negrita=False, c=(0.08, 0.1, 0.11)):
        self.color(c)
        self.ops.append(b"BT /" + (b"F2" if negrita else b"F1") + f" {tam:.1f} Tf {x:.2f} {y:.2f} Td (".encode() + _txt(s) + b") Tj ET")

    def texto_der(self, x, y, s, tam=8.0, negrita=False, c=(0.08, 0.1, 0.11)):
        self.texto(x - _ancho(s, tam), y, s, tam, negrita, c)

    def contenido(self) -> bytes:
        return b"\n".join(self.ops)


def _region(seg: np.ndarray, titulos: list[dict], planta: str, areas: list[Area]):
    """Caja de la planta: franja en X entre los títulos vecinos (plantas en fila) recortada a las líneas que hay ahí."""
    xs = [q[0] for a in areas for q in a.pts]
    ys = [q[1] for a in areas for q in a.pts]
    caja_areas = (min(xs), min(ys), max(xs), max(ys))
    t = next((t for t in titulos if t["texto"][:60] == planta), None)
    if t is not None and len(titulos) > 1 and len(seg):
        orden = sorted(x["x"] for x in titulos)
        i = orden.index(t["x"])
        x0 = (orden[i - 1] + t["x"]) / 2 if i > 0 else -1e18
        x1 = (orden[i + 1] + t["x"]) / 2 if i + 1 < len(orden) else 1e18
        mx = (seg[:, 0] + seg[:, 2]) / 2
        sel = seg[(mx >= x0) & (mx <= x1)]
        if len(sel) > 20:
            # en la franja puede haber otros dibujos arriba o abajo (cortes, estructura): se queda la banda
            # continua en Y (huecos de más de 4 m la cortan) que contiene las áreas
            my = (sel[:, 1] + sel[:, 3]) / 2
            ys_ord = np.sort(my)
            cortes = np.where(np.diff(ys_ord) > 4.0)[0]
            bandas = np.split(ys_ord, cortes + 1)
            ay0, ay1 = caja_areas[1], caja_areas[3]
            utiles = [b for b in bandas if b[-1] >= ay0 - 1 and b[0] <= ay1 + 1]
            if utiles:
                sel = sel[(my >= utiles[0][0]) & (my <= utiles[-1][-1])]
            px = np.concatenate([sel[:, 0], sel[:, 2]])
            py = np.concatenate([sel[:, 1], sel[:, 3]])
            caja = (np.percentile(px, 0.5), np.percentile(py, 0.5), np.percentile(px, 99.5), np.percentile(py, 99.5))
            # nunca más allá de las áreas + la mitad de su tamaño (+5 m): lo lejano no aporta y achica el dibujo
            w, h = caja_areas[2] - caja_areas[0], caja_areas[3] - caja_areas[1]
            lim = (caja_areas[0] - w / 2 - 5, caja_areas[1] - h / 2 - 5, caja_areas[2] + w / 2 + 5, caja_areas[3] + h / 2 + 5)
            return (max(min(caja[0], caja_areas[0]), lim[0]), max(min(caja[1], caja_areas[1]), lim[1]),
                    min(max(caja[2], caja_areas[2]), lim[2]), min(max(caja[3], caja_areas[3]), lim[3]))
    w, h = caja_areas[2] - caja_areas[0], caja_areas[3] - caja_areas[1]
    m = max(w, h) * 0.15 + 2
    return (caja_areas[0] - m, caja_areas[1] - m, caja_areas[2] + m, caja_areas[3] + m)


def _encabezado(p: Pagina, obra: dict, titulo: str, subtitulo: str, logo: bool):
    y = PAG_H - MARGEN
    if logo:
        p.a(f"q 100 0 0 40.14 {MARGEN:.2f} {y - 42:.2f} cm /Logo Do Q")
    x = MARGEN + (115 if logo else 0)
    p.texto(x, y - 16, titulo, 15, True)
    p.texto(x, y - 32, subtitulo, 9, c=(0.33, 0.37, 0.4))
    p.texto_der(PAG_W - MARGEN, y - 16, obra.get("proyecto") or obra["nombre"], 11, True)
    datos = " · ".join(x for x in (obra.get("folio", ""), time.strftime("%d/%m/%Y")) if x)
    p.texto_der(PAG_W - MARGEN, y - 32, datos, 9, c=(0.33, 0.37, 0.4))
    p.color((0.85, 0.87, 0.89), False)
    p.a(f"0.6 w {MARGEN:.2f} {y - ENCAB_H + 12:.2f} m {PAG_W - MARGEN:.2f} {y - ENCAB_H + 12:.2f} l S")


def _pie(p: Pagina, archivo: str, n: int, total: int):
    texto = f"Medidas tomadas del plano del cliente ({archivo}). Cantidades en m² con subidas a muro incluidas. En naranja: por confirmar."
    p.texto(MARGEN, MARGEN - 10, _corta(texto, 7.5, PAG_W - 2 * MARGEN - 80), 7.5, c=(0.4, 0.43, 0.46))
    p.texto_der(PAG_W - MARGEN, MARGEN - 10, f"Hoja {n} de {total}", 7.5, c=(0.4, 0.43, 0.46))


def _lista(p: Pagina, areas: list[Area], sistemas: dict, x: float, y_arriba: float, y_abajo: float, total_planta: bool) -> list[Area]:
    """Tabla de la derecha. Regresa las áreas que no cupieron."""
    cols = [("ID", 0, False), ("Área", 50, False), ("m²/nivel", 236, True), ("Niv.", 268, True), ("Total m²", LISTA_W, True)]
    y = y_arriba
    for t, dx, der in cols:
        (p.texto_der if der else p.texto)(x + dx, y, t, 7.5, True, (0.33, 0.37, 0.4))
    y -= 4
    p.color((0.85, 0.87, 0.89), False)
    p.a(f"0.5 w {x:.2f} {y:.2f} m {x + LISTA_W:.2f} {y:.2f} l S")
    y -= RENGLON
    resto = list(areas)
    while resto and y > y_abajo + (RENGLON * 3 if total_planta else 0):
        a = resto.pop(0)
        conf = a.estado == "por_confirmar" or a.grupo == "por_confirmar"
        c = NARANJA if conf else _hex(sistemas.get(a.sistema, {}).get("color"))
        p.color(_tinte(c, 0.45))
        p.a(f"{x:.2f} {y - 1.5:.2f} 4 7 re f")
        p.texto(x + 7, y, a.id, 7.5, True)
        nombre = (a.nombre or "(sin nombre)") + (" · por confirmar" if conf else "")
        p.texto(x + 50, y, _corta(nombre, 7.5, 150), 7.5)
        p.texto_der(x + 236, y, f"{a.cantidad / max(a.piezas, 1):,.2f}", 7.5)
        p.texto_der(x + 268, y, str(a.piezas), 7.5)
        p.texto_der(x + LISTA_W, y, f"{a.cantidad:,.2f}", 7.5, True)
        y -= RENGLON
    if total_planta and not resto:
        y -= 2
        p.color((0.85, 0.87, 0.89), False)
        p.a(f"0.5 w {x:.2f} {y + RENGLON - 3:.2f} m {x + LISTA_W:.2f} {y + RENGLON - 3:.2f} l S")
        por_sis: dict[str, float] = {}
        for a in areas:
            k = sistemas.get(a.sistema, {}).get("nombre", a.sistema or "Sin sistema")
            por_sis[k] = por_sis.get(k, 0) + a.cantidad
        for k, v in sorted(por_sis.items()):
            p.texto(x + 7, y, _corta(k, 7.5, 240), 7.5)
            p.texto_der(x + LISTA_W, y, f"{v:,.2f}", 7.5, True)
            y -= RENGLON
    return resto


def generar(destino: str, obra: dict, plano: dict, areas: list[Area], seg: np.ndarray) -> int:
    """Escribe la lámina del plano. Regresa cuántas hojas tiene."""
    sistemas = obra["reglas"].get("sistemas", {})
    titulos = plano.get("titulos", [])
    plantas: dict[str, list[Area]] = {}
    for a in areas:
        plantas.setdefault(a.planta or "Planta", []).append(a)
    orden_t = {t["texto"][:60]: t["x"] for t in titulos}
    nombres = sorted(plantas, key=lambda k: (orden_t.get(k, 1e18), k))
    logo_json = RECURSOS / "logo-selloquin.json"
    logo = logo_json.is_file()
    paginas: list[Pagina] = []
    zona_w = PAG_W - 2 * MARGEN - LISTA_W - 20
    zona_h = PAG_H - 2 * MARGEN - ENCAB_H - PIE_H
    for planta in nombres:
        lista = sorted(plantas[planta], key=lambda a: a.id)
        p = Pagina()
        x0, y0, x1, y1 = _region(seg, titulos, planta, lista)
        k = min(zona_w / max(x1 - x0, 1e-6), zona_h / max(y1 - y0, 1e-6))
        ox = MARGEN + (zona_w - (x1 - x0) * k) / 2 - x0 * k
        oy = MARGEN + PIE_H + (zona_h - (y1 - y0) * k) / 2 - y0 * k
        tot = sum(a.cantidad for a in lista)
        _encabezado(p, obra, planta, f"Vistas de áreas medidas · {len(lista)} áreas · {tot:,.2f} m²", logo)
        # recorte a la zona del dibujo
        p.a(f"q {MARGEN:.2f} {MARGEN + PIE_H:.2f} {zona_w:.2f} {zona_h:.2f} re W n")
        # 1) rellenos de las áreas (debajo de las líneas del cliente)
        for a in lista:
            if a.lineal:
                continue
            conf = a.estado == "por_confirmar" or a.grupo == "por_confirmar"
            c = NARANJA if conf else _hex(sistemas.get(a.sistema, {}).get("color"))
            p.color(_tinte(c))
            p.a(" ".join(f"{ox + x * k:.2f} {oy + y * k:.2f} {'m' if i == 0 else 'l'}" for i, (x, y) in enumerate(a.pts)) + " h f")
        # 2) líneas del cliente
        if len(seg):
            m = (np.minimum(seg[:, 0], seg[:, 2]) <= x1) & (np.maximum(seg[:, 0], seg[:, 2]) >= x0) & \
                (np.minimum(seg[:, 1], seg[:, 3]) <= y1) & (np.maximum(seg[:, 1], seg[:, 3]) >= y0)
            s = seg[m] * k + np.array([ox, oy, ox, oy])
            largo = np.hypot(s[:, 2] - s[:, 0], s[:, 3] - s[:, 1])
            s = s[largo > 0.15]
            p.a("0.25 w 0.55 0.58 0.61 RG")
            trozos = [f"{a:.1f} {b:.1f} m {c:.1f} {d:.1f} l" for a, b, c, d in s.tolist()]
            for i in range(0, len(trozos), 2000):
                p.a("\n".join(trozos[i:i + 2000]) + " S")
        # 3) contornos y verticales
        for a in lista:
            conf = a.estado == "por_confirmar" or a.grupo == "por_confirmar"
            c = NARANJA if conf else _hex(sistemas.get(a.sistema, {}).get("color"))
            p.color(c, False)
            p.a(f"{2.2 if a.lineal else 0.9} w")
            p.a(" ".join(f"{ox + x * k:.2f} {oy + y * k:.2f} {'m' if i == 0 else 'l'}" for i, (x, y) in enumerate(a.pts)) + (" S" if a.lineal else " h S"))
        # 4) etiquetas
        for a in lista:
            cx = sum(q[0] for q in a.pts) / len(a.pts)
            cy = sum(q[1] for q in a.pts) / len(a.pts)
            if a.lineal:
                cx, cy = a.pts[0]
            px, py = ox + cx * k, oy + cy * k
            p.texto(px - _ancho(a.id, 6) / 2, py + 1, a.id, 6, True)
            q = f"{a.cantidad / max(a.piezas, 1):,.2f} m²"
            p.texto(px - _ancho(q, 5.5) / 2, py - 6, q, 5.5)
        p.a("Q")
        # leyenda de escala
        p.texto(MARGEN, MARGEN + PIE_H - 12, f"Escala aproximada 1:{round(72 / 0.0254 / k):,}  (hoja tabloide)", 7, c=(0.4, 0.43, 0.46))
        # lista a la derecha
        lx = PAG_W - MARGEN - LISTA_W
        resto = _lista(p, lista, sistemas, lx, PAG_H - MARGEN - ENCAB_H, MARGEN + PIE_H, True)
        paginas.append(p)
        while resto:  # la lista sigue en otra hoja
            p2 = Pagina()
            _encabezado(p2, obra, f"{planta} (continúa)", "Lista de áreas", logo)
            resto = _lista(p2, resto, sistemas, MARGEN, PAG_H - MARGEN - ENCAB_H, MARGEN + PIE_H, True)
            paginas.append(p2)
    # resumen de la obra
    p = Pagina()
    _encabezado(p, obra, "Resumen", f"{len(areas)} áreas en {len(nombres)} plantas", logo)
    y = PAG_H - MARGEN - ENCAB_H
    p.texto(MARGEN, y, "Planta", 8, True, (0.33, 0.37, 0.4))
    p.texto(MARGEN + 380, y, "Sistema", 8, True, (0.33, 0.37, 0.4))
    p.texto_der(MARGEN + 760, y, "Total m²", 8, True, (0.33, 0.37, 0.4))
    y -= 14
    por_sis: dict[str, float] = {}
    for planta in nombres:
        grupos: dict[str, float] = {}
        for a in plantas[planta]:
            conf = a.estado == "por_confirmar" or a.grupo == "por_confirmar"
            k = sistemas.get(a.sistema, {}).get("nombre", a.sistema or "Sin sistema") + (" · por confirmar" if conf else "")
            grupos[k] = grupos.get(k, 0) + a.cantidad
            por_sis[k] = por_sis.get(k, 0) + a.cantidad
        for i, (k, v) in enumerate(sorted(grupos.items())):
            if y < MARGEN + PIE_H + 40:
                break
            p.texto(MARGEN, y, _corta(planta, 8, 360) if i == 0 else "", 8)
            p.texto(MARGEN + 380, y, _corta(k, 8, 300), 8)
            p.texto_der(MARGEN + 760, y, f"{v:,.2f}", 8)
            y -= 12
    y -= 6
    p.color((0.85, 0.87, 0.89), False)
    p.a(f"0.6 w {MARGEN:.2f} {y + 9:.2f} m {MARGEN + 760:.2f} {y + 9:.2f} l S")
    for k, v in sorted(por_sis.items()):
        p.texto(MARGEN + 380, y, _corta(k, 8.5, 300), 8.5, True)
        p.texto_der(MARGEN + 760, y, f"{v:,.2f}", 8.5, True)
        y -= 13
    paginas.append(p)
    for i, pg in enumerate(paginas, start=1):
        _pie(pg, plano["archivo"], i, len(paginas))
    _escribir(destino, paginas, logo)
    return len(paginas)


def _escribir(destino: str, paginas: list[Pagina], logo: bool) -> None:
    objetos: list[bytes] = []

    def nuevo(cuerpo: bytes) -> int:
        objetos.append(cuerpo)
        return len(objetos)

    f1 = nuevo(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    f2 = nuevo(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    xobj = b""
    if logo:
        info = json.loads((RECURSOS / "logo-selloquin.json").read_text())
        datos = (RECURSOS / "logo-selloquin.rgb.z").read_bytes()
        im = nuevo(f"<< /Type /XObject /Subtype /Image /Width {info['w']} /Height {info['h']} /ColorSpace /DeviceRGB "
                   f"/BitsPerComponent 8 /Filter /FlateDecode /Length {len(datos)} >>\nstream\n".encode() + datos + b"\nendstream")
        xobj = f" /XObject << /Logo {im} 0 R >>".encode()
    raiz_paginas = len(objetos) + 2 * len(paginas) + 1  # se crea al final
    hijos = []
    for pg in paginas:
        c = zlib.compress(pg.contenido(), 6)
        cid = nuevo(f"<< /Length {len(c)} /Filter /FlateDecode >>\nstream\n".encode() + c + b"\nendstream")
        hijos.append(nuevo(f"<< /Type /Page /Parent {raiz_paginas} 0 R /MediaBox [0 0 {PAG_W:g} {PAG_H:g}] "
                           f"/Resources << /Font << /F1 {f1} 0 R /F2 {f2} 0 R >>".encode() + xobj + f" >> /Contents {cid} 0 R >>".encode()))
    assert nuevo(f"<< /Type /Pages /Kids [{' '.join(f'{h} 0 R' for h in hijos)}] /Count {len(hijos)} >>".encode()) == raiz_paginas
    cat = nuevo(f"<< /Type /Catalog /Pages {raiz_paginas} 0 R >>".encode())
    salida = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    pos = []
    for i, cuerpo in enumerate(objetos, start=1):
        pos.append(len(salida))
        salida += f"{i} 0 obj\n".encode() + cuerpo + b"\nendobj\n"
    xref = len(salida)
    salida += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode()
    salida += b"".join(f"{p:010d} 00000 n \n".encode() for p in pos)
    salida += f"trailer\n<< /Size {len(objetos) + 1} /Root {cat} 0 R /Info << /Producer (Cuantificador SQ) >> >>\nstartxref\n{xref}\n%%EOF\n".encode()
    Path(destino).write_bytes(bytes(salida))
