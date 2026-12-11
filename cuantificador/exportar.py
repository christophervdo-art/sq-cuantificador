"""Salidas: CSV para el importador de medidas de la app SQ, DXF marcado y Excel sobrio.

El CSV sigue el contrato de sq-ecosistema/web/lib/importar-medidas.ts (commit 186f8e9) y de
app.importar_medidas(): columnas obligatorias import_id, nivel, area, sistema, largo_m; Nivel y Área de 1 a 60
caracteres; Grupo base | opcional | por_confirmar; máximo 2,000 filas. Ver docs/contrato-csv.md.
"""
from __future__ import annotations

import re
import unicodedata

import csv
import io
import shutil
from datetime import date

from . import __version__
from .areas import Area

COLUMNAS = ["Import_ID", "Folio", "Proyecto", "Elaboro", "Fecha_Medicion", "Nivel", "Area", "Sistema", "Elemento",
            "Tipo", "Descripcion", "Largo_m", "Ancho_Alto_m", "Piezas", "Grupo"]
GRUPO_TEXTO = {"base": "Base", "opcional": "Opcional", "por_confirmar": "Por confirmar"}
MAX_FILAS = 2000


def exportables(areas: list[Area]) -> list[Area]:
    """Solo lo que Christopher aprobó: «Va» entra con su grupo y «Por confirmar» entra como Por confirmar."""
    return [a for a in areas if a.estado in ("va", "por_confirmar")]


def _corto(texto: str, n: int = 60) -> str:
    texto = " ".join(str(texto).split())
    return texto if len(texto) <= n else texto[: n - 1].rstrip() + "…"


def filas_csv(areas: list[Area], obra: dict) -> list[dict]:
    filas = []
    for a in exportables(areas):
        grupo = "por_confirmar" if a.estado == "por_confirmar" else a.grupo
        alto = f" + {a.perimetro_muro:.2f} m × {a.altura:.2f} m" if a.altura and a.perimetro_muro else ""
        piezas = f" × {a.piezas} niveles" if a.piezas > 1 else ""
        nota = f". {a.nota}" if a.nota else ""
        filas.append({
            "Import_ID": f"{a.id}-P",
            "Folio": obra.get("folio", ""),
            "Proyecto": obra.get("proyecto", ""),
            "Elaboro": obra.get("elaboro", ""),
            "Fecha_Medicion": date.today().isoformat(),
            "Nivel": _corto(a.planta or "Planta"),
            "Area": _corto(a.nombre or a.id),
            "Sistema": a.sistema,
            "Elemento": "",
            "Tipo": "Suma",
            "Descripcion": f"{a.id} · {GRUPO_TEXTO[grupo]} · {a.area_neta:.2f} m²{alto}{piezas} · {a.origen}{nota}",
            # Como el CSV de BSL que aceptó la app: cantidad de un nivel en Largo_m y los niveles en Piezas.
            "Largo_m": f"{a.cantidad / max(a.piezas, 1):.4f}",
            "Ancho_Alto_m": "1",
            "Piezas": str(a.piezas),
            "Grupo": GRUPO_TEXTO[grupo],
        })
    return filas


def validar(filas: list[dict]) -> list[str]:
    """Las mismas reglas que revisa la app al importar, para que el CSV entre a la primera."""
    errores = []
    if not filas:
        errores.append("No hay partidas marcadas como «Va» o «Por confirmar».")
    if len(filas) > MAX_FILAS:
        errores.append(f"Son {len(filas)} filas; la app acepta {MAX_FILAS} como máximo.")
    vistos = set()
    for i, f in enumerate(filas, start=2):
        if not f["Import_ID"]:
            errores.append(f"Fila {i}: falta Import_ID.")
        if f["Import_ID"] in vistos:
            errores.append(f"Fila {i}: Import_ID repetido {f['Import_ID']}.")
        vistos.add(f["Import_ID"])
        for c in ("Nivel", "Area"):
            if not 1 <= len(f[c]) <= 60:
                errores.append(f"Fila {i}: {c} debe tener de 1 a 60 caracteres.")
        grupo = re.sub(r"[\s-]+", "_", unicodedata.normalize("NFD", f.get("Grupo", "")).encode("ascii", "ignore").decode().strip().lower())
        if grupo not in ("", "base", "opcional", "por_confirmar"):
            errores.append(f"Fila {i} ({f['Import_ID']}): grupo «{f['Grupo']}» no válido (Base, Opcional o Por confirmar).")
        if not f["Sistema"]:
            errores.append(f"Fila {i} ({f['Import_ID']}): falta el sistema.")
        try:
            if float(f["Largo_m"]) <= 0:
                errores.append(f"Fila {i} ({f['Import_ID']}): la cantidad es cero.")
        except ValueError:
            errores.append(f"Fila {i}: cantidad no numérica.")
    return errores


def csv_texto(filas: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNAS, lineterminator="\r\n")
    w.writeheader()
    w.writerows(filas)
    return "﻿" + buf.getvalue()  # BOM para que Excel en Windows abra bien los acentos


COLOR_SISTEMA = {"SIS-015": 4, "SIS-014": 6, "SIS-008": 200}


def dxf_marcado(original: str, destino: str, areas: list[Area], plano: str) -> int:
    """Copia del plano con la capa SQ-IMPER-MEDIDO (polígono + «ID cantidad»). Nunca toca el original."""
    import ezdxf

    shutil.copyfile(original, destino)
    doc = ezdxf.readfile(destino)
    msp = doc.modelspace()
    for capa in ("SQ-IMPER-MEDIDO", "SQ-IMPER-RELLENO"):
        if capa not in doc.layers:
            doc.layers.add(capa)
    # Se quitan las marcas anteriores para no duplicarlas; se vuelven a dibujar las revisadas.
    for e in list(msp):
        capa = e.dxf.get("layer", "").upper()
        if capa in ("SQ-IMPER-MEDIDO", "SQ-IMPER-RELLENO") or capa.startswith("SQ-VERTICAL-"):
            msp.delete_entity(e)
    n = 0
    for a in exportables(areas):
        if a.plano != plano:
            continue
        color = 40 if a.estado == "por_confirmar" or a.grupo == "por_confirmar" else COLOR_SISTEMA.get(a.sistema, 1)
        pts = [tuple(p) for p in a.pts]
        if a.lineal:  # vertical: línea en su capa con la altura en el nombre (se vuelve a leer igual)
            capa = f"SQ-VERTICAL-{round(a.altura * 100):03d}"
            if capa not in doc.layers:
                doc.layers.add(capa)
            msp.add_lwpolyline(pts, close=False, dxfattribs={"layer": capa, "color": color})
            msp.add_text(f"{a.id} {a.cantidad / max(a.piezas, 1):.2f}m2", height=0.15,
                         dxfattribs={"layer": "SQ-IMPER-MEDIDO", "color": color, "insert": pts[0]})
            n += 1
            continue
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "SQ-IMPER-MEDIDO", "color": color})
        h = msp.add_hatch(color=color, dxfattribs={"layer": "SQ-IMPER-RELLENO"})
        h.paths.add_polyline_path(pts, is_closed=True)
        h.transparency = 0.5
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        alto = max(0.15, min(0.6, (a.area ** 0.5) / 12))
        msp.add_text(f"{a.id} {a.cantidad / max(a.piezas, 1):.2f}m2", height=alto,
                     dxfattribs={"layer": "SQ-IMPER-MEDIDO", "color": color, "insert": (cx, cy)})
        n += 1
    doc.saveas(destino)
    return n


def _zona(nombre: str) -> str:
    """«Terraza tipo 3» → «Terraza»; «Regadera 2» → «Regadera»: el tipo lo numera la volumetría."""
    n = re.sub(r"\s+(tipo\s*)?\d+\s*$", "", (nombre or "").strip(), flags=re.I)
    n = re.sub(r"\s+tipo\s*$", "", n, flags=re.I).strip()
    return (n[:1].upper() + n[1:]) if n else "Sin nombre"


def tipos_por_planta(areas: list[Area]) -> list[tuple[str, int, list[tuple[str, list[list[Area]]]]]]:
    """Volumetría como la de Kirah: por planta y zona, las piezas iguales juntas (área ±2 %, muro ±3 %, misma
    altura). Regresa [(planta, niveles, [(zona, [[áreas de un tipo], …]), …]), …] en el orden del plano."""
    plantas: dict[str, dict[str, list[list[Area]]]] = {}
    niveles: dict[str, int] = {}
    for a in exportables(areas):
        zonas = plantas.setdefault(a.planta, {})
        niveles[a.planta] = max(niveles.get(a.planta, 1), a.piezas)
        tipos = zonas.setdefault(_zona(a.nombre), [])
        for t in tipos:
            r = t[0]
            if (abs(r.altura - a.altura) < 1e-6 and abs(r.area_neta - a.area_neta) <= 0.02 * max(r.area_neta, 0.01)
                    and abs(r.perimetro_muro - a.perimetro_muro) <= 0.03 * max(r.perimetro_muro, 0.01)):
                t.append(a)
                break
        else:
            tipos.append([a])
    out = []
    for p, zonas in plantas.items():
        out.append((p, niveles[p], [(z, sorted(t, key=lambda g: (-len(g), -g[0].area_neta))) for z, t in zonas.items()]))
    return out


def _hoja_volumetria(ws, areas: list[Area], obra: dict, estilos) -> None:
    from openpyxl.styles import Font

    negr, fondo, linea = estilos
    ws.append([obra.get("proyecto", "") or obra.get("nombre", "")])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"Volumetría · Cuantificador SQ {__version__} · {date.today().isoformat()}"])
    cab = ["Tipo", "#", "Cantidad", "Área (m²)", "Total m²", "Longitud (ml)", "Total ml", "Altura (m)", "Vertical m²",
           "Total m²"]
    totales_planta = []
    for planta, niv, zonas in tipos_por_planta(areas):
        ws.append([])
        ws.append([planta + (f"  (× {niv} niveles)" if niv > 1 else "")])
        ws.cell(ws.max_row, 1).font = Font(bold=True, size=12)
        ws.append(cab)
        for c in ws[ws.max_row]:
            c.font = negr; c.fill = fondo; c.border = linea
        sub_zonas = []
        for zona, tipos in zonas:
            ini = ws.max_row + 1
            for k, t in enumerate(tipos, start=1):
                n = len(t)
                ar = sum(a.area_neta for a in t) / n
                ml = sum(a.perimetro_muro for a in t) / n
                r = ws.max_row + 1
                ws.append([zona if k == 1 else None, k, n, round(ar, 4), f"=C{r}*D{r}", round(ml, 4), f"=C{r}*F{r}",
                           t[0].altura, f"=G{r}*H{r}", f"=E{r}+I{r}"])
            fin = ws.max_row
            r = fin + 1
            ws.append([f"Total {zona}", None, f"=SUM(C{ini}:C{fin})", None, f"=SUM(E{ini}:E{fin})", None,
                       f"=SUM(G{ini}:G{fin})", None, f"=SUM(I{ini}:I{fin})", f"=SUM(J{ini}:J{fin})"])
            for c in ws[r]:
                c.font = negr
            sub_zonas.append(r)
        r = ws.max_row + 1
        suma = "+".join(f"J{x}" for x in sub_zonas)
        ws.append([f"Total {planta}" + (f" × {niv}" if niv > 1 else ""), None, None, None, None, None, None, None,
                   None, f"=({suma})*{niv}"])
        for c in ws[r]:
            c.font = negr; c.border = linea
        totales_planta.append(r)
    ws.append([])
    r = ws.max_row + 1
    ws.append(["Total de la obra", None, None, None, None, None, None, None, None,
                "=" + ("+".join(f"J{x}" for x in totales_planta) or "0")])
    ws.cell(r, 1).font = Font(bold=True, size=12); ws.cell(r, 10).font = Font(bold=True, size=12)
    for fila in ws.iter_rows(min_row=3):
        for c in fila[3:]:
            c.number_format = "#,##0.00"
        fila[1].number_format = "0"; fila[2].number_format = "0"
    for col, ancho in zip("ABCDEFGHIJ", (30, 5, 10, 11, 11, 13, 11, 11, 12, 12)):
        ws.column_dimensions[col].width = ancho


def excel(destino: str, areas: list[Area], obra: dict) -> None:
    """Excel sobrio (sin comentarios ni notas): Volumetría (formato de Kirah), Resumen por sistema y grupo, y
    Cantidades área por área."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    vol = wb.active
    vol.title = "Volumetría"
    res = wb.create_sheet("Resumen")
    can = wb.create_sheet("Cantidades")
    negr = Font(bold=True)
    fondo = PatternFill("solid", fgColor="E8EEF0")
    linea = Border(bottom=Side(style="thin", color="BBBBBB"))
    _hoja_volumetria(vol, areas, obra, (negr, fondo, linea))
    cab = ["ID", "Nivel", "Área", "Sistema", "Grupo", "Área m²", "Descuento m²", "Perímetro con muro m", "Altura m", "Niveles", "Cantidad m²", "Origen"]
    can.append(cab)
    for c in can[1]:
        c.font = negr; c.fill = fondo; c.border = linea
    for i, a in enumerate(exportables(areas), start=2):
        grupo = "por_confirmar" if a.estado == "por_confirmar" else a.grupo
        can.append([a.id, a.planta, a.nombre or a.id, a.sistema, GRUPO_TEXTO[grupo], round(a.area, 6), round(a.descuento, 6),
                    round(a.perimetro_muro, 6), round(a.altura, 6), a.piezas, None, a.origen])
        can.cell(i, 11).value = f"=(F{i}-G{i}+H{i}*I{i})*J{i}"
        for col in (6, 7, 8, 9, 11):
            can.cell(i, col).number_format = "#,##0.00"
    for col, ancho in zip("ABCDEFGHIJKL", (12, 26, 34, 10, 14, 10, 11, 12, 9, 8, 12, 48)):
        can.column_dimensions[col].width = ancho
    can.freeze_panes = "A2"
    ult = can.max_row
    res.append([obra.get("proyecto", "") or obra.get("nombre", ""), None, None])
    res["A1"].font = Font(bold=True, size=14)
    res.append([f"Cuantificación desde planos · Cuantificador SQ {__version__} · {date.today().isoformat()}"])
    res.append([])
    res.append(["Sistema", "Grupo", "Cantidad m²"])
    for c in res[4]:
        c.font = negr; c.fill = fondo; c.border = linea
    combos = sorted({(a.sistema, "por_confirmar" if a.estado == "por_confirmar" else a.grupo) for a in exportables(areas)})
    for sis, grupo in combos:
        r = res.max_row + 1
        res.append([sis, GRUPO_TEXTO[grupo], f'=SUMIFS(Cantidades!$K$2:$K${ult},Cantidades!$D$2:$D${ult},A{r},Cantidades!$E$2:$E${ult},B{r})'])
        res.cell(r, 3).number_format = "#,##0.00"
    res.column_dimensions["A"].width = 14
    res.column_dimensions["B"].width = 16
    res.column_dimensions["C"].width = 14
    for fila in res.iter_rows(min_row=5):
        for c in fila:
            c.alignment = Alignment(vertical="center")
    wb.save(destino)
