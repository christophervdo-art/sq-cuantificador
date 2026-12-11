"""Una obra = carpeta con sus planos (copias), la revisión de cada área y las exportaciones.

Documentos\\Cuantificador SQ\\obras\\<obra>\\
    obra.json            datos de la obra, reglas y áreas con su estado (la revisión)
    planos\\             copias de los DXF (el original del cliente nunca se toca)
    cache\\              líneas para dibujar, por plano
    exportaciones\\      CSV para la app, DXF marcado y Excel
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from array import array
from pathlib import Path

from . import areas as A
from . import exportar, lector

def _documentos() -> Path:
    """Carpeta Documentos real del usuario (en Windows puede estar movida a OneDrive)."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

            # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
            fid = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            ruta = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(ruta)) == 0:
                valor = ruta.value
                ctypes.windll.ole32.CoTaskMemFree(ruta)
                if valor:
                    return Path(valor)
        except Exception:  # noqa: BLE001 (si falla, la carpeta de siempre)
            pass
    return Path.home() / "Documents"


RAIZ = Path(os.environ.get("CUANTIFICADOR_OBRAS") or _documentos() / "Cuantificador SQ" / "obras")
CARAS = ("pano", "acabado")  # a qué cara del muro se mide al detectar
REGLAS_BASE = Path(__file__).resolve().parent.parent / "reglas.json"
_candado = threading.Lock()


def slug(texto: str) -> str:
    s = re.sub(r"[^A-Za-z0-9áéíóúñÁÉÍÓÚÑ _-]", "", texto).strip()
    s = re.sub(r"\s+", " ", s)[:60]
    if not s or s in (".", ".."):
        raise ValueError("Nombre de obra no válido.")
    return s


def carpeta(nombre: str) -> Path:
    c = (RAIZ / slug(nombre)).resolve()
    if RAIZ.resolve() not in c.parents:
        raise ValueError("Ruta fuera de la carpeta de obras.")
    return c


def listar() -> list[dict]:
    RAIZ.mkdir(parents=True, exist_ok=True)
    salida = []
    for d in sorted(RAIZ.iterdir()):
        f = d / "obra.json"
        if f.is_file():
            o = json.loads(f.read_text("utf-8"))
            salida.append({"nombre": o["nombre"], "proyecto": o.get("proyecto", ""), "planos": len(o["planos"]),
                           "areas": len(o["areas"]), "modificada": f.stat().st_mtime})
    return salida


def crear(nombre: str, proyecto: str = "", prefijo: str = "") -> dict:
    c = carpeta(nombre)
    if (c / "obra.json").exists():
        raise ValueError("Ya existe una obra con ese nombre.")
    for sub in ("planos", "cache", "exportaciones"):
        (c / sub).mkdir(parents=True, exist_ok=True)
    reglas = json.loads(REGLAS_BASE.read_text("utf-8"))
    propias = RAIZ / "zonas-predeterminadas.json"
    if propias.is_file():
        try:
            reglas["zonas"] = json.loads(propias.read_text("utf-8"))
        except ValueError:
            pass
    o = {"nombre": slug(nombre), "proyecto": proyecto or nombre, "prefijo": (prefijo or re.sub(r"[^A-Z0-9]", "", slug(nombre).upper())[:4] or "SQ"),
         "folio": "", "elaboro": reglas.get("elaboro", ""), "reglas": reglas, "planos": [], "areas": [], "siguiente": 1,
         "creada": time.strftime("%Y-%m-%d %H:%M")}
    guardar(o)
    return o


def cargar(nombre: str) -> dict:
    return json.loads((carpeta(nombre) / "obra.json").read_text("utf-8"))


def guardar(o: dict) -> None:
    c = carpeta(o["nombre"])
    with _candado:
        tmp = c / "obra.json.tmp"
        tmp.write_text(json.dumps(o, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, c / "obra.json")


def zonas_de(o: dict) -> list[dict]:
    """La tabla de la obra; las obras de antes de v0.4 usan la de reglas.json."""
    z = o["reglas"].get("zonas")
    if z is None:
        z = json.loads(REGLAS_BASE.read_text("utf-8")).get("zonas", [])
    return z


def _lado_mayor(pts: list) -> float:
    return max(_lados(pts))


def _lados(pts: list) -> list:
    return [((pts[i][0] - pts[i - 1][0]) ** 2 + (pts[i][1] - pts[i - 1][1]) ** 2) ** 0.5 for i in range(len(pts))]


def muro_con_lados(pts: list, per: float, lados: int) -> float:
    """Largo de muro según cuántos lados lo llevan.
    4 = todo el perímetro; 3 = sin el lado más largo (la entrada);
    2 = en esquina: sin el lado más largo ni el más largo de sus dos vecinos."""
    if lados >= 4 or len(pts) < 3:
        return per
    ls = _lados(pts)
    i = max(range(len(ls)), key=ls.__getitem__)
    quitar = ls[i]
    if lados == 2:
        quitar += max(ls[i - 1], ls[(i + 1) % len(ls)])
    return round(max(per - quitar, 0.0), 4)


def aplicar_zona(o: dict, d: dict) -> bool:
    """Si el nombre dice regadera, terraza, azotea…, llena altura, muro, sistema y grupo con la tabla de zonas.
    No toca verticales ni áreas donde la persona ya cambió altura, muro, sistema o grupo a mano («fijo»)."""
    from . import detectar

    if d.get("lineal") or d.get("fijo"):
        return False
    z = detectar.zona_de(d.get("nombre", ""), zonas_de(o))
    if z is None:
        if d.pop("zona", None):
            return True
        return False
    d["zona"] = z["zona"]
    d["altura"] = float(z.get("altura", d["altura"]))
    if z.get("sistema") in o["reglas"].get("sistemas", {}):
        d["sistema"] = z["sistema"]
    if z.get("grupo") in A.GRUPOS:
        d["grupo"] = z["grupo"]
    per = d.get("perimetro") or 0
    d["perimetro_muro"] = muro_con_lados(d["pts"], per, int(z.get("lados", 4)))
    d["cantidad"] = _area_obj(d).cantidad
    return True


def _area_obj(d: dict) -> A.Area:
    campos = {k: v for k, v in d.items() if k in A.Area.__dataclass_fields__}
    return A.Area(**campos)


def areas_de(o: dict) -> list[A.Area]:
    return [_area_obj(d) for d in o["areas"]]


def _validar_pts(pts, minimo: int = 3) -> list[list[float]]:
    try:
        limpio = [[float(x), float(y)] for x, y in pts]
    except (TypeError, ValueError):
        raise ValueError("Contorno no válido.") from None
    if not minimo <= len(limpio) <= 5000 or not all(abs(c) < 1e9 for q in limpio for c in q):
        raise ValueError("Contorno no válido.")
    return limpio


def _siguiente(o: dict) -> int:
    patron = re.compile(rf"^{re.escape(o['prefijo'])}-(\d+)")
    usados = [int(m.group(1)) for a in o["areas"] if (m := patron.match(a["id"]))]
    return max([o.get("siguiente", 1) - 1, *usados]) + 1


def _cifras(o: dict) -> dict:
    return {d["id"]: [d.get("descuento", 0), d.get("area_neta", d["area"]), d["cantidad"]] for d in o["areas"]}


def _rehacer_descuentos(o: dict) -> None:
    """Después de mover vértices, trazar o marcar No va: se recalcula qué áreas quedan dentro de otras."""
    lista = areas_de(o)
    A.descontar_interiores(lista)
    for d, a in zip(o["areas"], lista):
        d["descuento"], d["area_neta"], d["cantidad"] = a.descuento, a.area_neta, a.cantidad


PARTE_MAX = 16 * 1024 * 1024  # la ventana manda el plano por partes: de un solo envío se atora con 100+ MB


def _nombre_dxf(o: dict, nombre_archivo: str) -> str:
    base = Path(nombre_archivo).name
    if not base.lower().endswith(".dxf"):
        raise ValueError("Solo se aceptan planos DXF (guárdalo como DXF en AutoCAD).")
    if any(p["archivo"] == base for p in o["planos"]):
        raise ValueError("Ese plano ya está en la obra.")
    return base


def recibir_parte(nombre_obra: str, nombre_archivo: str, parte: int, total: int, datos: bytes) -> dict:
    """Parte `parte` (0…total-1) del plano. Al llegar la última, se agrega el plano a la obra."""
    o = cargar(nombre_obra)
    base = _nombre_dxf(o, nombre_archivo)
    if not (0 <= parte < total <= 64) or len(datos) > PARTE_MAX:
        raise ValueError("Parte del plano no válida.")
    parcial = carpeta(nombre_obra) / "planos" / (base + ".parcial")
    with open(parcial, "wb" if parte == 0 else "ab") as f:
        f.write(datos)
    if parte < total - 1:
        return {"parte": parte, "total": total}
    return agregar_plano(nombre_obra, base, None, parcial)


def agregar_plano(nombre_obra: str, nombre_archivo: str, datos: bytes | None, parcial: Path | None = None) -> dict:
    o = cargar(nombre_obra)
    c = carpeta(nombre_obra)
    base = _nombre_dxf(o, nombre_archivo)
    destino = c / "planos" / base
    if parcial is not None:
        parcial.replace(destino)
    else:
        destino.write_bytes(datos)
    t = time.time()
    try:
        plano = lector.leer(str(destino), base)
    except Exception as e:  # noqa: BLE001 (DXF dañado o de otro programa)
        destino.unlink(missing_ok=True)
        raise ValueError(f"No se pudo leer el DXF ({type(e).__name__}). Vuelve a guardarlo como DXF en AutoCAD.") from e
    seg_t = time.time() - t
    usados = {x["id"] for x in o["planos"]}
    pid = next(f"p{i}" for i in range(1, 10_000) if f"p{i}" not in usados)
    (c / "cache" / f"{pid}.bin").write_bytes(plano.seg.tobytes())
    (c / "cache" / f"{pid}-capa.bin").write_bytes(plano.seg_capa.tobytes())
    (c / "cache" / f"{pid}-capas.json").write_text(json.dumps(plano.capas_seg, ensure_ascii=False), "utf-8")
    # Textos que pueden nombrar un área trazada a mano después (el plano no se vuelve a leer).
    (c / "cache" / f"{pid}-textos.json").write_text(json.dumps(
        [[t.capa, t.texto, round(t.x, 3), round(t.y, 3), t.alto] for t in A.textos_nombre(plano.textos)], ensure_ascii=False), "utf-8")
    # Las propuestas nuevas se numeran después de cualquier ID ya usado (en la obra o en las etiquetas del plano).
    nuevas = A.proponer(plano, o["reglas"], o["prefijo"], _siguiente(o))
    existentes = {a["id"] for a in o["areas"]}
    for a in nuevas:
        if a.id in existentes:  # mismo ID en otro plano (p. ej. original y medido): se renombra
            a.id = f"{a.id}-{pid}"
        o["areas"].append(a.a_dict())
    o["siguiente"] = _siguiente(o)
    detectadas = detectar_en_plano(o, plano, nuevas, pid)
    meta = {"id": pid, "archivo": base, "mb": round(destino.stat().st_size / 1048576, 2), "entidades": plano.entidades,
            "capas": plano.capas[:400], "caja": plano.caja, "vista": _vista(plano), "segmentos": len(plano.seg) // 4,
            "titulos": [{"texto": t.texto, "x": t.x, "y": t.y, "niveles": lector.niveles_de(t.texto)} for t in lector.titulos_de_planta(plano)],
            "areas_propuestas": len(nuevas) + detectadas, "detectadas": detectadas, "segundos": round(seg_t, 1), "version_dxf": plano.version, "unidades": plano.unidades}
    o["planos"].append(meta)
    guardar(o)
    return meta


def detectar_en_plano(o: dict, plano, nuevas: list, pid: str) -> int:
    """Detección automática (sin IA, por reglas): solo en planos sin áreas medidas y solo las zonas que la pasaron
    contra un plano aprobado (hoy: regaderas, 50 de 58 en BSL al 10 %). Quedan pendientes: la persona decide."""
    from . import detectar

    medidas = set(o["reglas"].get("capas_medidas", []))
    if any(p.capa in medidas for p in plano.poligonos):
        return 0
    tabla = {detectar._norm(z["zona"]): z for z in zonas_de(o)}
    zonas = []
    for f in detectar.ZONAS_DE_FABRICA:
        if not f.get("auto"):
            continue
        z = dict(f)
        propia = tabla.get(detectar._norm(f["zona"]))
        if propia:  # palabras de la tabla de la obra (Christopher las ajusta), forma de buscar de fábrica
            z["palabras"] = list(dict.fromkeys([*f["palabras"], *[detectar._norm(x) for x in propia.get("palabras", [])]]))
        # cara a la que se mide (Christopher, 11-dic: ajustable por obra; de fábrica, paño de muro)
        z["cara"] = (propia or {}).get("cara", "pano")
        zonas.append(z)
    if not zonas:
        return 0
    try:
        hechas, _sin, _lin = detectar.detectar(plano, zonas, [a.pts for a in nuevas if not a.lineal])
    except Exception as e:  # noqa: BLE001 (la detección nunca impide agregar el plano)
        import sys
        print(f"detección falló en {plano.nombre}: {type(e).__name__}: {e}", file=sys.stderr)
        return 0
    titulos = lector.titulos_de_planta(plano)
    n = 0
    for h in hechas:
        pts = [[round(x, 4), round(y, 4)] for x, y in h["pts"]]
        cx, cy = sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts)
        if not A.en_alguna_planta(cx, cy, titulos):  # dibujo aparte que repite una planta: no se cuenta dos veces
            continue
        planta = A._planta_de(cx, cy, titulos)
        a = A.Area(id=f"{o['prefijo']}-{_siguiente(o):03d}", plano=plano.nombre, planta=planta,
                   nombre=h["zona"]["zona"].capitalize(), piezas=lector.niveles_de(planta), sistema="", grupo="base",
                   pts=pts, area=0, perimetro=0, perimetro_muro=0, altura=0.10,
                   origen=f"{plano.nombre} · detectada ({h['de']})",
                   nota="Detectada sola: revisa el contorno antes de darle Va.")
        A.recalcular(a)
        a.perimetro_muro = a.perimetro
        d = a.a_dict()
        aplicar_zona(o, d)
        o["areas"].append(d)
        o["siguiente"] = _siguiente(o)
        n += 1
    return n


def _vista(plano) -> list[float]:
    """Encuadre sin los puntos sueltos lejanos (0.5 % a 99.5 % de los extremos de línea)."""
    import numpy as np  # viene con ezdxf

    s = np.frombuffer(bytes(plano.seg), dtype=np.float32).reshape(-1, 2) if len(plano.seg) else None
    if s is None or len(s) < 10:
        return list(plano.caja)
    # el dibujo principal: el grupo con más puntos, partiendo donde hay un hueco de más de 200 m (Laguna Flats
    # trae un plano de localización en coordenadas UTM, a 2,000 km del resto, con más del 0.5 % de los puntos)
    # (Laguna Villas: la topografía UTM tiene más puntos que las plantas): gana el grupo con más títulos de planta
    try:
        tit = np.array([(t.x, t.y) for t in lector.titulos_de_planta(plano)], dtype=np.float64).reshape(-1, 2)
    except Exception:  # noqa: BLE001 (el encuadre nunca impide agregar el plano)
        tit = np.zeros((0, 2))
    for _ in range(2):
        for eje in (0, 1):
            v = np.sort(s[:, eje])
            cortes = np.nonzero(np.diff(v) > 200)[0]
            if len(cortes):
                bordes = np.concatenate([[0], cortes + 1, [len(v)]])
                grupos = [(v[bordes[i]], v[bordes[i + 1] - 1], bordes[i + 1] - bordes[i]) for i in range(len(bordes) - 1)]
                lo, hi, _n = max(grupos, key=lambda g: (int(((tit[:, eje] >= g[0] - 50) & (tit[:, eje] <= g[1] + 50)).sum()), g[2]))
                s = s[(s[:, eje] >= lo) & (s[:, eje] <= hi)]
    x0, x1 = np.percentile(s[:, 0], [0.5, 99.5]); y0, y1 = np.percentile(s[:, 1], [0.5, 99.5])
    return [round(float(v), 3) for v in (x0, y0, x1, y1)]


def segmentos(nombre_obra: str, pid: str) -> bytes:
    if not re.fullmatch(r"p\d+", pid):
        raise ValueError("Plano no válido.")
    return (carpeta(nombre_obra) / "cache" / f"{pid}.bin").read_bytes()


EDITABLES = {"nombre", "planta", "sistema", "grupo", "altura", "piezas", "estado", "nota", "perimetro_muro", "pts"}
# Límites de lo que se captura a mano: un dedazo no debe llegar a la cotización.
ALTURA_MAX = 6.0     # m (muros de cisterna o fosas profundas; un pretil va de 0.10 a 1.20)
NIVELES_MAX = 60


def _numero(v, nombre: str) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{nombre}: escribe un número.") from None
    if x != x or x in (float("inf"), float("-inf")):
        raise ValueError(f"{nombre}: escribe un número.")
    return x


def actualizar_area(nombre_obra: str, ident: str, cambios: dict) -> dict:
    o = cargar(nombre_obra)
    for d in o["areas"]:
        if d["id"] == ident:
            antes = {k: d.get(k) for k in cambios if k in EDITABLES}
            if "lados" in cambios and not d.get("lineal"):
                n = _numero(cambios.pop("lados"), "Lados con muro")
                if n not in (0, 2, 3, 4):
                    raise ValueError("Los lados con muro son 0, 2, 3 o 4.")
                cambios["perimetro_muro"] = 0.0 if n == 0 else muro_con_lados(d["pts"], d.get("perimetro") or 0, int(n))
            for k, v in cambios.items():
                if k not in EDITABLES:
                    continue
                if k == "estado" and v not in A.ESTADOS:
                    raise ValueError("Estado no válido.")
                if k == "grupo" and v not in A.GRUPOS:
                    raise ValueError("Grupo no válido.")
                if k == "altura":
                    v = _numero(v, "Altura")
                    if not 0 <= v <= ALTURA_MAX:
                        raise ValueError(f"La altura va de 0 a {ALTURA_MAX:g} m (escribiste {v:g}).")
                if k == "perimetro_muro":
                    v = _numero(v, "Muro")
                    if v < 0:
                        raise ValueError("El perímetro con muro no puede ser negativo.")
                if k == "piezas":
                    x = _numero(v, "Niveles")
                    if x != int(x) or not 1 <= x <= NIVELES_MAX:
                        raise ValueError(f"Los niveles van de 1 a {NIVELES_MAX}, en entero (escribiste {x:g}).")
                    v = int(x)
                if k in ("nombre", "planta", "nota"):
                    v = str(v)[:300]
                if k == "pts":
                    v = _validar_pts(v, 2 if d.get("lineal") else 3)
                d[k] = v
            if any(k in cambios for k in ("altura", "perimetro_muro", "sistema", "grupo")):
                d["fijo"] = True
            elif "nombre" in cambios and cambios["nombre"] != antes.get("nombre"):
                aplicar_zona(o, d)
            a = _area_obj(d)
            if "pts" in cambios:
                viejo_per = d.get("perimetro") or 0
                A.recalcular(a)
                d["area"], d["perimetro"] = a.area, a.perimetro
                if "perimetro_muro" not in cambios and abs((d.get("perimetro_muro") or 0) - viejo_per) < 1e-6:
                    d["perimetro_muro"] = a.perimetro
                a = _area_obj(d)
            if ("perimetro_muro" in cambios or "pts" in cambios) and (d.get("perimetro_muro") or 0) > (d.get("perimetro") or 0) + 0.01:
                raise ValueError(f"El muro ({d['perimetro_muro']:.2f} m) no puede ser mayor que el perímetro del área ({d['perimetro']:.2f} m).")
            d["cantidad"] = a.cantidad
            if "pts" in cambios or "estado" in cambios:
                _rehacer_descuentos(o)
            d.setdefault("historial", []).append({"cuando": time.strftime("%Y-%m-%d %H:%M"), "antes": antes})
            d["historial"] = d["historial"][-20:]
            guardar(o)
            return {**d, "_otras": _cifras(o)}
    raise KeyError(ident)


def nueva_area(nombre_obra: str, pid: str, pts: list, planta: str, sistema: str) -> dict:
    o = cargar(nombre_obra)
    plano = next(p for p in o["planos"] if p["id"] == pid)
    o["siguiente"] = _siguiente(o)
    ident = f"{o['prefijo']}-{o['siguiente']:03d}"
    o["siguiente"] += 1
    sis = o["reglas"].get("sistemas", {})
    a = A.Area(id=ident, plano=plano["archivo"], planta=planta[:60], nombre="", sistema=sistema, grupo="base",
               pts=_validar_pts(pts), area=0, perimetro=0, perimetro_muro=0,
               altura=sis.get(sistema, {}).get("altura", 0.10), piezas=lector.niveles_de(planta),
               origen=f"{plano['archivo']} · trazo manual", estado="va", manual=True)
    A.recalcular(a)
    a.perimetro_muro = a.perimetro
    a.nombre = A.nombre_propuesto(a.pts, _textos(nombre_obra, pid), [d["pts"] for d in o["areas"] if d["plano"] == a.plano
                                                                        and d["estado"] != "no_va" and _area_obj(d).area < a.area
                                                                        and all(A._dentro(x, y, a.pts) for x, y in d["pts"])])
    o["areas"].append(a.a_dict())
    aplicar_zona(o, o["areas"][-1])
    _rehacer_descuentos(o)
    guardar(o)
    return {**o["areas"][-1], "_otras": _cifras(o)}


def _textos(nombre_obra: str, pid: str) -> list:
    f = carpeta(nombre_obra) / "cache" / f"{pid}-textos.json"
    if not re.fullmatch(r"p\d+", pid) or not f.is_file():
        return []
    return [lector.Texto(*t) for t in json.loads(f.read_text("utf-8"))]


_lineas_cache: dict = {}


def _lineas(nombre_obra: str, pid: str):
    from . import detectar

    f = carpeta(nombre_obra) / "cache" / f"{pid}.bin"
    clave = (str(f), f.stat().st_mtime)
    if clave not in _lineas_cache:
        _lineas_cache.clear()
        _lineas_cache[clave] = detectar.Lineas(seg=f.read_bytes())
    return _lineas_cache[clave]


def copiar_a_plantas(nombre_obra: str, ids: list[str]) -> dict:
    """Copia cada área a las otras plantas donde existen las mismas esquinas (plantas tipo). Quedan pendientes."""
    from . import detectar

    o = cargar(nombre_obra)
    nuevas = []
    for ident in ids:
        d = next((x for x in o["areas"] if x["id"] == ident), None)
        if d is None or d.get("lineal"):
            continue
        plano = next(p for p in o["planos"] if p["archivo"] == d["plano"])
        titulos = [lector.Texto("", t["texto"], t["x"], t["y"], 0) for t in plano.get("titulos", [])]
        ocupadas = [x["pts"] for x in o["areas"] if x["plano"] == d["plano"] and x["estado"] != "no_va"]
        copias = detectar.copiar_a_plantas([{"pts": d["pts"], "nombre": d["nombre"], "zona": {}, "x": 0, "y": 0, "hueco": 0, "de": ""}],
                                           _lineas(nombre_obra, plano["id"]), titulos, lambda x, y: A._planta_de(x, y, titulos), ocupadas)
        for c in copias:
            o["siguiente"] = _siguiente(o)
            nid = f"{o['prefijo']}-{o['siguiente']:03d}"
            o["siguiente"] += 1
            cx = sum(q[0] for q in c["pts"]) / len(c["pts"]); cy = sum(q[1] for q in c["pts"]) / len(c["pts"])
            planta = A._planta_de(cx, cy, titulos)
            muro_todo = abs((d.get("perimetro_muro") or 0) - (d.get("perimetro") or 0)) < 1e-6
            a = A.Area(id=nid, plano=d["plano"], planta=planta, nombre=d["nombre"], sistema=d["sistema"], grupo=d["grupo"],
                       pts=c["pts"], area=0, perimetro=0, perimetro_muro=0, altura=d["altura"], piezas=lector.niveles_de(planta),
                       origen=f"{d['plano']} · copia de {ident}", estado="pendiente", manual=True,
                       nota=f"Copiada de {ident} ({d['planta']}).")
            A.recalcular(a)
            a.perimetro_muro = a.perimetro if muro_todo else min(d.get("perimetro_muro") or 0, a.perimetro)
            o["areas"].append(a.a_dict())
            nuevas.append(nid)
    if nuevas:
        _rehacer_descuentos(o)
        guardar(o)
    return {"nuevas": [x for x in o["areas"] if x["id"] in nuevas], "_otras": _cifras(o)}


def guardar_zonas(nombre_obra: str, zonas: list, predeterminar: bool = False) -> dict:
    """Christopher corrige la tabla. Se vuelve a aplicar a las áreas pendientes que tomaron su valor de la tabla."""
    o = cargar(nombre_obra)
    if not isinstance(zonas, list) or len(zonas) > 60:
        raise ValueError("La tabla de zonas no es válida.")
    limpias = []
    for i, z in enumerate(zonas, start=1):
        nombre = str(z.get("zona", "")).strip()[:40]
        palabras = [str(p).strip().upper()[:40] for p in z.get("palabras", []) if str(p).strip()][:12]
        if not nombre or not palabras:
            raise ValueError(f"Renglón {i}: falta el nombre de la zona o sus palabras.")
        alt = _numero(z.get("altura", 0), "Altura")
        if not 0 <= alt <= ALTURA_MAX:
            raise ValueError(f"Renglón {i} ({nombre}): la altura va de 0 a {ALTURA_MAX:g} m.")
        lados = int(_numero(z.get("lados", 4), "Lados"))
        if lados not in (2, 3, 4):
            raise ValueError(f"Renglón {i} ({nombre}): los lados con muro son 2, 3 o 4.")
        sis = str(z.get("sistema", ""))
        if sis and sis not in o["reglas"].get("sistemas", {}):
            raise ValueError(f"Renglón {i} ({nombre}): el sistema {sis} no existe.")
        grupo = z.get("grupo", "base")
        if grupo not in A.GRUPOS:
            raise ValueError(f"Renglón {i} ({nombre}): grupo no válido.")
        cara = z.get("cara", "pano")
        if cara not in CARAS:
            raise ValueError(f"Renglón {i} ({nombre}): «mide a» es paño de muro o acabado.")
        limpias.append({"zona": nombre, "palabras": palabras, "sistema": sis, "altura": alt, "lados": lados, "cara": cara,
                        "grupo": grupo})
    o["reglas"]["zonas"] = limpias
    n = 0
    for d in o["areas"]:
        if d["estado"] == "pendiente" and d.get("manual") and aplicar_zona(o, d):
            n += 1
    _rehacer_descuentos(o)
    guardar(o)
    if predeterminar:  # para obras nuevas: se guarda junto a las obras (fuera de la carpeta del programa)
        f = RAIZ / "zonas-predeterminadas.json"
        f.write_text(json.dumps(limpias, ensure_ascii=False, indent=1), "utf-8")
    return {"zonas": limpias, "actualizadas": n, "areas": o["areas"], "_otras": _cifras(o)}


def _segs_canon(s, tx: float = 0.0, ty: float = 0.0) -> set:
    """Segmentos como conjunto comparable (1 cm), sin importar el sentido."""
    import numpy as np

    if not len(s):
        return set()
    a = np.round((s[:, :2] - (tx, ty)) / 0.01).astype(np.int64)
    b = np.round((s[:, 2:] - (tx, ty)) / 0.01).astype(np.int64)
    out = set()
    for (x1, y1), (x2, y2) in zip(a.tolist(), b.tolist()):
        if (x1, y1) == (x2, y2):
            continue
        out.add((x1, y1, x2, y2) if (x1, y1) <= (x2, y2) else (x2, y2, x1, y1))
    return out


def _dist_borde(x: float, y: float, pts: list) -> float:
    mejor = 1e18
    for i in range(len(pts)):
        ax, ay = pts[i - 1]
        bx, by = pts[i]
        dx, dy = bx - ax, by - ay
        L = dx * dx + dy * dy or 1e-12
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L))
        mejor = min(mejor, ((ax + t * dx - x) ** 2 + (ay + t * dy - y) ** 2) ** 0.5)
    return mejor


def _traslado(viejo: dict, nuevo: dict) -> tuple[float, float]:
    """Si el cliente movió el dibujo, los títulos de planta dicen cuánto (mediana); si no, 0."""
    import statistics

    tv = {t["texto"]: (t["x"], t["y"]) for t in viejo.get("titulos", [])}
    d = [(t["x"] - tv[t["texto"]][0], t["y"] - tv[t["texto"]][1]) for t in nuevo.get("titulos", []) if t["texto"] in tv]
    if not d:
        return 0.0, 0.0
    tx, ty = statistics.median(x for x, _ in d), statistics.median(y for _, y in d)
    return (0.0, 0.0) if abs(tx) < 0.01 and abs(ty) < 0.01 else (tx, ty)


def _seg_cliente(nombre_obra: str, pid: str):
    """Segmentos del cliente (N×4): sin nuestras capas SQ-*, para que un medido y un original se vean y comparen igual."""
    import numpy as np

    cache = carpeta(nombre_obra) / "cache"
    seg = np.frombuffer((cache / f"{pid}.bin").read_bytes(), dtype=np.float32).reshape(-1, 4)
    fc, fn = cache / f"{pid}-capa.bin", cache / f"{pid}-capas.json"
    if fc.is_file() and fn.is_file():
        capa = np.frombuffer(fc.read_bytes(), dtype=np.uint16)
        nombres = json.loads(fn.read_text("utf-8"))
        sq = np.array([n.upper().startswith(("SQ-", "SQ_")) for n in nombres] or [False], dtype=bool)
        if len(capa) == len(seg):
            seg = seg[~sq[np.minimum(capa, len(sq) - 1)]]
    return seg


def _lineas_cliente(nombre_obra: str, pid: str):
    import numpy as np

    from . import detectar

    return detectar.Lineas(seg=np.ascontiguousarray(_seg_cliente(nombre_obra, pid)).tobytes())


def comparar_version(nombre_obra: str, pid_viejo: str, pid_nuevo: str) -> dict:
    """El cliente mandó otra versión del plano. Cada área del plano viejo pasa al nuevo con su ID:
    - igual: las líneas del cliente alrededor del contorno no cambiaron → conserva su revisión.
    - cambió: alguna línea a menos de 30 cm del contorno se movió → queda pendiente para revisar.
    - no está: casi no quedan líneas ahí → pendiente con aviso.
    Las áreas que el plano nuevo trae y no tenía el viejo quedan como «nueva»."""
    o = cargar(nombre_obra)
    pv = next((p for p in o["planos"] if p["id"] == pid_viejo), None)
    pn = next((p for p in o["planos"] if p["id"] == pid_nuevo), None)
    if pv is None or pn is None or pv is pn:
        raise ValueError("Elige dos planos distintos de esta obra.")
    lv, ln = _lineas_cliente(nombre_obra, pv["id"]), _lineas_cliente(nombre_obra, pn["id"])
    tx, ty = _traslado(pv, pn)
    marca = time.strftime("%Y-%m-%d %H:%M")
    propuestas_nuevas = [d for d in o["areas"] if d["plano"] == pn["archivo"] and not d.get("manual")]
    cuenta = {"igual": 0, "cambio": 0, "no_esta": 0, "nueva": 0}
    usadas: set[str] = set()
    for d in [x for x in o["areas"] if x["plano"] == pv["archivo"]]:
        pts = [[x + tx, y + ty] for x, y in d["pts"]]
        xs, ys = [q[0] for q in d["pts"]], [q[1] for q in d["pts"]]
        caja = (min(xs) - 0.3, min(ys) - 0.3, max(xs) + 0.3, max(ys) + 0.3)
        sv = _segs_canon(lv.en_caja(*caja))
        sn = _segs_canon(ln.en_caja(caja[0] + tx, caja[1] + ty, caja[2] + tx, caja[3] + ty), tx, ty)
        distintos = sv ^ sn
        cerca = [q for q in distintos if _dist_borde((q[0] + q[2]) / 200, (q[1] + q[3]) / 200, d["pts"]) < 0.3
                 and ((q[2] - q[0]) ** 2 + (q[3] - q[1]) ** 2) ** 0.5 > 5]
        quedan = len(sv & sn) / len(sv) if sv else 1.0
        estado_v = "no_esta" if sv and quedan < 0.2 else "cambio" if cerca else "igual"
        # la misma área ya propuesta en el plano nuevo (capa SQ o pretil): se quita para no duplicar
        cx, cy = sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts)
        for e in propuestas_nuevas:
            if e["id"] in usadas or bool(e.get("lineal")) != bool(d.get("lineal")):
                continue
            ex = sum(q[0] for q in e["pts"]) / len(e["pts"]); ey = sum(q[1] for q in e["pts"]) / len(e["pts"])
            if abs(ex - cx) < 0.05 and abs(ey - cy) < 0.05 and abs(_area_obj(e).cantidad / max(e.get("piezas", 1), 1)
                                                                   - _area_obj(d).cantidad / max(d.get("piezas", 1), 1)) < 0.01 * max(1, _area_obj(d).cantidad):
                usadas.add(e["id"])
                break
        d["plano"] = pn["archivo"]
        d["pts"] = pts
        d["version"] = estado_v
        cuenta[estado_v] += 1
        if estado_v != "igual" and d["estado"] != "no_va":
            d["estado"] = "pendiente"
            aviso = "el contorno cambió en el plano nuevo" if estado_v == "cambio" else "ya no aparece en el plano nuevo"
            d["nota"] = (f"Versión {pn['archivo']} ({marca}): {aviso}. " + (d.get("nota") or "")).strip()[:300]
        d.setdefault("historial", []).append({"cuando": marca, "antes": {"plano": pv["archivo"], "version": estado_v}})
    o["areas"] = [d for d in o["areas"] if d["id"] not in usadas]
    for d in o["areas"]:
        if d["plano"] == pn["archivo"] and "version" not in d:
            d["version"] = "nueva"
            cuenta["nueva"] += 1
    pv["reemplazado_por"] = pn["archivo"]
    pn["version_de"] = pv["archivo"]
    _rehacer_descuentos(o)
    guardar(o)
    return {"cuenta": cuenta, "traslado": [tx, ty], "areas": o["areas"], "planos": o["planos"], "_otras": _cifras(o)}


def quitar_plano(nombre_obra: str, pid: str) -> dict:
    """Quita de la obra la COPIA del plano, su caché y sus áreas. El archivo original del cliente no se toca."""
    o = cargar(nombre_obra)
    p = next((x for x in o["planos"] if x["id"] == pid), None)
    if p is None:
        raise KeyError(pid)
    c = carpeta(nombre_obra)
    quitadas = [d["id"] for d in o["areas"] if d["plano"] == p["archivo"]]
    o["areas"] = [d for d in o["areas"] if d["plano"] != p["archivo"]]
    o["planos"] = [x for x in o["planos"] if x["id"] != pid]
    for x in o["planos"]:  # si era la versión nueva o la anterior de otro, se rompe el lazo
        if x.get("reemplazado_por") == p["archivo"]:
            x.pop("reemplazado_por", None)
        if x.get("version_de") == p["archivo"]:
            x.pop("version_de", None)
    _rehacer_descuentos(o)
    guardar(o)
    copia = c / "planos" / p["archivo"]
    if copia.resolve().parent == (c / "planos").resolve():
        copia.unlink(missing_ok=True)
    for f in (c / "cache").glob(f"{pid}*"):
        if re.fullmatch(rf"{re.escape(pid)}(\.bin|-capa\.bin|-capas\.json|-textos\.json)", f.name):
            f.unlink(missing_ok=True)
    _lineas_cache.clear()
    return {"ok": True, "quitadas": len(quitadas)}


def borrar_area(nombre_obra: str, ident: str) -> dict:
    """Solo las áreas trazadas a mano se pueden borrar; las del plano se marcan «No va»."""
    o = cargar(nombre_obra)
    d = next((d for d in o["areas"] if d["id"] == ident), None)
    if d is None:
        raise KeyError(ident)
    if not d.get("manual"):
        raise ValueError("Esta área viene del plano: márcala «No va» en lugar de borrarla.")
    o["areas"].remove(d)
    _rehacer_descuentos(o)
    guardar(o)
    return {"ok": True, "_otras": _cifras(o)}


def _dxf_en_fondo(dxfs: list, lista: list) -> None:
    for original, destino, archivo in dxfs:
        tmp = destino.with_name(destino.name + ".escribiendo")
        try:
            exportar.dxf_marcado(original, str(tmp), lista, archivo)
            os.replace(tmp, destino)
        except Exception:  # noqa: BLE001
            import logging
            logging.getLogger("cuantificador").exception("No se pudo escribir %s", destino.name)
            tmp.unlink(missing_ok=True)


def exportar_todo(nombre_obra: str, en_fondo: bool = False) -> dict:
    o = cargar(nombre_obra)
    c = carpeta(nombre_obra)
    lista = areas_de(o)
    filas = exportar.filas_csv(lista, o)
    errores = exportar.validar(filas)
    marca = time.strftime("%Y%m%d-%H%M")
    salida = c / "exportaciones"
    salida.mkdir(exist_ok=True)
    archivos = []
    if not errores:
        f = salida / f"{marca} {o['nombre']} carga-app-medidas.csv"
        f.write_text(exportar.csv_texto(filas), "utf-8", newline="")
        archivos.append(f.name)
        x = salida / f"{marca} {o['nombre']} cuantificacion.xlsx"
        exportar.excel(str(x), lista, o)
        archivos.append(x.name)
        dxfs = []
        for p in o["planos"]:
            if any(a.plano == p["archivo"] for a in exportar.exportables(lista)):
                d = salida / f"{marca} {Path(p['archivo']).stem}_SQ-MEDIDO.dxf"
                dxfs.append((str(c / "planos" / p["archivo"]), d, p["archivo"]))
                archivos.append(d.name)
                from . import lamina

                v = salida / f"{marca} {Path(p['archivo']).stem} vistas-marcadas.pdf"
                aprobadas = [a for a in exportar.exportables(lista) if a.plano == p["archivo"]]
                lamina.generar(str(v), o, p, aprobadas, _seg_cliente(nombre_obra, p["id"]).astype("float64"))
                archivos.append(v.name)
        if dxfs:  # el DXF marcado tarda (se lee y reescribe el plano completo): se escribe aparte
            hilo = threading.Thread(target=_dxf_en_fondo, args=(dxfs, lista), daemon=True)
            hilo.start()
            if not en_fondo:
                hilo.join()
    pendientes = sum(1 for a in lista if a.estado == "pendiente")
    sin_nombre = sum(1 for a in exportar.exportables(lista) if not a.nombre.strip())
    totales: dict[str, float] = {}
    for a in exportar.exportables(lista):
        g = "por_confirmar" if a.estado == "por_confirmar" else a.grupo
        k = f"{a.sistema or 'sin sistema'} · {exportar.GRUPO_TEXTO[g]}"
        totales[k] = round(totales.get(k, 0) + a.cantidad, 2)
    return {"errores": errores, "archivos": archivos, "filas": len(filas), "totales": totales, "carpeta": str(salida),
            "pendientes": pendientes, "sin_nombre": sin_nombre, "dxf_en_fondo": bool(en_fondo and not errores)}


def borrar_plano_copia(nombre_obra: str) -> None:  # utilidad de pruebas
    shutil.rmtree(carpeta(nombre_obra), ignore_errors=True)
