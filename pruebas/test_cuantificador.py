"""Pruebas del Cuantificador SQ.

    python -m unittest discover -s pruebas -v

Las pruebas sintéticas arman un DXF de juguete y no necesitan planos de clientes.
Los casos dorados (BSL, LH02) solo corren si existen los planos en insumos/ (fuera de git):
    insumos/bsl/medido.dxf   (2026-12-03h BSL ... _SQ-MEDIDO.dxf)
    insumos/lh02/medido.dxf  (LH02-AR-04 ... _SQ-MEDIDO.dxf)
"""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="cuantificador-pruebas-"))
os.environ["CUANTIFICADOR_OBRAS"] = str(TMP / "obras")

import ezdxf  # noqa: E402

from cuantificador import areas as A  # noqa: E402
from cuantificador import exportar, lector  # noqa: E402
from cuantificador import obra as O  # noqa: E402

REGLAS = json.loads((RAIZ / "reglas.json").read_text("utf-8"))


def dxf_juguete(ruta: Path) -> None:
    """Dos plantas en fila: 'PLANTA BAJA' y 'PLANTA TIPO NIVEL 5-8'.
    - Azotea medida 10×8 con etiqueta T-001 (SBS, color 6) y un cuarto interior 2×2 medido T-002.
    - Baño en capa candidata IMPER (3×2) sin etiqueta → propuesta nueva.
    - Pasillo medido color 4 en la planta tipo (4 niveles) con etiqueta T-003.
    """
    d = ezdxf.new("R2018")
    d.header["$INSUNITS"] = 6
    m = d.modelspace()
    for capa in ("SQ-IMPER-MEDIDO", "IMPER", "A-MUROS", "A-TEXTO"):
        d.layers.add(capa)
    m.add_text("PLANTA BAJA", height=0.65, dxfattribs={"layer": "A-TEXTO", "insert": (5, -3)})
    m.add_text("PLANTA TIPO NIVEL 5-8", height=0.65, dxfattribs={"layer": "A-TEXTO", "insert": (45, -3)})
    m.add_text("cocina", height=0.2, dxfattribs={"layer": "A-TEXTO", "insert": (2, 2)})
    # azotea 10×8 = 80 m², perímetro 36; etiqueta 80 − 4 + 36×0.30 = 86.8
    m.add_lwpolyline([(0, 0), (10, 0), (10, 8), (0, 8)], close=True, dxfattribs={"layer": "SQ-IMPER-MEDIDO", "color": 6})
    m.add_text("T-001 86.80m2", height=0.3, dxfattribs={"layer": "SQ-IMPER-MEDIDO", "insert": (1, 6)})
    # cuarto interior 2×2 = 4, perímetro 8; 4 + 8×0.30 = 6.40
    m.add_lwpolyline([(4, 3), (6, 3), (6, 5), (4, 5)], close=True, dxfattribs={"layer": "SQ-IMPER-MEDIDO", "color": 6})
    m.add_text("T-002 6.40m2", height=0.3, dxfattribs={"layer": "SQ-IMPER-MEDIDO", "insert": (4.2, 4)})
    # baño candidato 3×2
    m.add_lwpolyline([(20, 0), (23, 0), (23, 2), (20, 2)], close=True, dxfattribs={"layer": "IMPER", "color": 256})
    # pasillo planta tipo 10×1.2 = 12, perímetro 22.4; 12 + 2.24 = 14.24 por nivel
    m.add_lwpolyline([(40, 0), (50, 0), (50, 1.2), (40, 1.2)], close=True, dxfattribs={"layer": "SQ-IMPER-MEDIDO", "color": 4})
    m.add_text("T-003 14.24m2", height=0.3, dxfattribs={"layer": "SQ-IMPER-MEDIDO", "insert": (41, 0.4)})
    m.add_line((0, -1), (60, -1), dxfattribs={"layer": "A-MUROS"})
    d.saveas(ruta)


class Lector(unittest.TestCase):
    def test_niveles(self):
        self.assertEqual(lector.niveles_de("PLANTA TIPO NIVEL 5-8"), 4)
        self.assertEqual(lector.niveles_de("PLANTA TIPO NIVEL 12-16"), 4)  # sin piso 13
        self.assertEqual(lector.niveles_de("NIVEL 9-11"), 3)
        self.assertEqual(lector.niveles_de("PLANTA BAJA"), 1)

    def test_etiqueta(self):
        m = lector.ETIQUETA.match("BSL-001 531.53m2")
        self.assertEqual((m.group(1), m.group(2)), ("BSL-001", "531.53"))
        self.assertIsNone(lector.ETIQUETA.match("COCINA"))


class Juguete(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ruta = TMP / "juguete.dxf"
        dxf_juguete(cls.ruta)
        cls.plano = lector.leer(str(cls.ruta))
        cls.areas = {a.id: a for a in A.proponer(cls.plano, REGLAS, "T", 1)}

    def test_titulos(self):
        self.assertEqual(sorted(t.texto for t in lector.titulos_de_planta(self.plano)), ["PLANTA BAJA", "PLANTA TIPO NIVEL 5-8"])

    def test_etiquetas_y_descuento(self):
        a = self.areas["T-001"]
        self.assertEqual(a.sistema, "SIS-014")
        self.assertAlmostEqual(a.descuento, 4.0, places=4)  # el cuarto interior no se cuenta dos veces
        self.assertAlmostEqual(a.cantidad, 86.80, places=2)
        self.assertAlmostEqual(a.altura, 0.30, places=4)
        self.assertAlmostEqual(self.areas["T-002"].cantidad, 6.40, places=2)

    def test_niveles_por_planta(self):
        p = self.areas["T-003"]
        self.assertEqual((p.planta, p.piezas, p.sistema), ("PLANTA TIPO NIVEL 5-8", 4, "SIS-015"))
        self.assertAlmostEqual(p.cantidad, 14.24 * 4, places=2)

    def test_propuesta_nueva_sin_choque_de_id(self):
        nuevas = [a for a in self.areas.values() if a.cantidad_plano is None]
        self.assertEqual(len(nuevas), 1)
        self.assertEqual(nuevas[0].id, "T-004")  # después de la etiqueta más alta
        self.assertAlmostEqual(nuevas[0].area, 6.0, places=4)


class FlujoObra(unittest.TestCase):
    """Obra completa: crear, cargar plano, marcar, trazar, exportar; el original nunca cambia."""

    def test_plano_por_partes(self):
        """La ventana manda el plano en partes (de un solo envío se atoraba con 128 MB): mismo resultado."""
        ruta = TMP / "partes.dxf"
        dxf_juguete(ruta)
        datos = ruta.read_bytes()
        O.crear("Prueba partes", prefijo="P")
        n = 3
        tam = -(-len(datos) // n)
        for i in range(n - 1):
            self.assertEqual(O.recibir_parte("Prueba partes", "partes.dxf", i, n, datos[i * tam:(i + 1) * tam])["parte"], i)
        meta = O.recibir_parte("Prueba partes", "partes.dxf", n - 1, n, datos[(n - 1) * tam:])
        self.assertEqual(meta["areas_propuestas"], 4)
        copia = O.carpeta("Prueba partes") / "planos" / "partes.dxf"
        self.assertEqual(copia.read_bytes(), datos)
        self.assertFalse((O.carpeta("Prueba partes") / "planos" / "partes.dxf.parcial").exists())
        with self.assertRaises(ValueError):  # ya está en la obra
            O.recibir_parte("Prueba partes", "partes.dxf", 0, 1, datos)
        with self.assertRaises(ValueError):
            O.recibir_parte("Prueba partes", "otro.dxf", 5, 2, b"x")

    def test_flujo(self):
        ruta = TMP / "flujo.dxf"
        dxf_juguete(ruta)
        antes = ruta.read_bytes()
        O.crear("Prueba flujo", prefijo="T")
        O.guardar({**O.cargar("Prueba flujo"), "folio": "COT-0000-1"})
        meta = O.agregar_plano("Prueba flujo", "flujo.dxf", ruta.read_bytes())
        self.assertEqual(meta["areas_propuestas"], 4)
        # sin marcar nada no se exporta nada
        self.assertEqual(O.exportar_todo("Prueba flujo")["filas"], 0)
        for d in O.cargar("Prueba flujo")["areas"]:
            O.actualizar_area("Prueba flujo", d["id"], {"estado": "va"})
        # trazo manual de 1×1 dentro de la azotea: se descuenta de T-001
        nueva = O.nueva_area("Prueba flujo", meta["id"], [[1, 1], [2, 1], [2, 2], [1, 2]], "PLANTA BAJA", "SIS-014")
        self.assertEqual(nueva["id"], "T-005")
        self.assertAlmostEqual(nueva["_otras"]["T-001"][0], 5.0, places=4)
        # «No va» al trazo: el descuento regresa
        r = O.actualizar_area("Prueba flujo", "T-005", {"estado": "no_va"})
        self.assertAlmostEqual(r["_otras"]["T-001"][0], 4.0, places=4)
        with self.assertRaises(ValueError):
            O.actualizar_area("Prueba flujo", "T-001", {"estado": "otro"})
        r = O.exportar_todo("Prueba flujo")
        self.assertEqual(r["errores"], [])
        self.assertEqual(r["filas"], 4)
        self.assertAlmostEqual(r["totales"]["SIS-014 · Base"], 86.80 + 6.40 + 6.0 + 10 * 0.30, places=2)
        self.assertEqual(ruta.read_bytes(), antes)
        carpeta = TMP / "obras" / "Prueba flujo" / "exportaciones"
        texto = next(carpeta.glob("*.csv")).read_text("utf-8-sig")
        filas = list(csv.DictReader(io.StringIO(texto)))
        self.assertEqual(list(filas[0].keys()), exportar.COLUMNAS)
        self.assertTrue(all(f["Folio"] == "COT-0000-1" and f["Grupo"] == "Base" for f in filas))
        marcado = ezdxf.readfile(next(carpeta.glob("*_SQ-MEDIDO.dxf")))
        capas = {e.dxf.layer for e in marcado.modelspace()}
        self.assertTrue({"SQ-IMPER-MEDIDO", "SQ-IMPER-RELLENO", "A-MUROS"} <= capas)

    def test_nombres_peligrosos(self):
        for malo in ("..", "", "   ", "///"):
            with self.assertRaises(ValueError):
                O.carpeta(malo)
        for raro in ("../fuera", "..\\..\\Windows", "C:\\obra"):
            self.assertEqual(O.carpeta(raro).parent, O.RAIZ.resolve())


class Captura(unittest.TestCase):
    """v0.2: un dedazo no llega a la cotización; nombres desde el plano; borrar solo lo trazado a mano."""

    @classmethod
    def setUpClass(cls):
        ruta = TMP / "captura.dxf"
        dxf_juguete(ruta)
        O.crear("Prueba captura", prefijo="T")
        cls.meta = O.agregar_plano("Prueba captura", "captura.dxf", ruta.read_bytes())

    def test_limites(self):
        malos = [{"altura": -1}, {"altura": 1e9}, {"altura": "abc"}, {"altura": float("nan")}, {"piezas": 999},
                 {"piezas": 0}, {"piezas": 2.5}, {"perimetro_muro": -3}, {"perimetro_muro": 1000}]
        antes = O.cargar("Prueba captura")["areas"]
        for m in malos:
            with self.assertRaises(ValueError, msg=str(m)):
                O.actualizar_area("Prueba captura", "T-001", m)
        self.assertEqual(O.cargar("Prueba captura")["areas"], antes)  # nada se guardó
        r = O.actualizar_area("Prueba captura", "T-003", {"altura": 0.6, "piezas": 4, "perimetro_muro": 10})
        self.assertAlmostEqual(r["cantidad"], (12 + 10 * 0.6) * 4, places=4)
        O.actualizar_area("Prueba captura", "T-003", {"altura": 0.10, "perimetro_muro": 22.4})

    def test_nombres(self):
        nombres = {d["id"]: d["nombre"] for d in O.cargar("Prueba captura")["areas"]}
        self.assertEqual(nombres["T-001"], "cocina")      # texto dentro de la azotea
        self.assertEqual(nombres["T-002"], "")            # su etiqueta no es nombre
        self.assertEqual(nombres["T-004"], "")            # baño sin texto: lo escribe la persona
        nueva = O.nueva_area("Prueba captura", self.meta["id"], [[1, 1], [3, 1], [3, 3], [1, 3]], "PLANTA BAJA", "SIS-014")
        self.assertEqual(nueva["nombre"], "cocina")
        O.borrar_area("Prueba captura", nueva["id"])
        self.assertNotIn(nueva["id"], {d["id"] for d in O.cargar("Prueba captura")["areas"]})

    def test_borrar_solo_manual(self):
        with self.assertRaises(ValueError):
            O.borrar_area("Prueba captura", "T-001")

    def test_exportar_cuenta_pendientes(self):
        r = O.exportar_todo("Prueba captura")
        self.assertEqual(r["pendientes"], 4)
        self.assertEqual(r["filas"], 0)


def dxf_fase2(ruta: Path) -> None:
    """Dos plantas iguales (PLANTA BAJA en x=0, NIVEL 2 en x=30), un cuarto 4×3 con muros en cada una,
    un pretil abierto de 10 m en SQ-PRETIL-060 y un chaflán cerrado 4×4 en SQ-CHAFLAN-015."""
    d = ezdxf.new("R2018")
    d.header["$INSUNITS"] = 6
    m = d.modelspace()
    for capa in ("A-MUROS", "A-TEXTO", "SQ-PRETIL-060", "SQ-CHAFLAN-015"):
        d.layers.add(capa)
    for x0, titulo in ((0, "PLANTA BAJA"), (30, "NIVEL 2")):
        m.add_text(titulo, height=0.65, dxfattribs={"layer": "A-TEXTO", "insert": (x0 + 5, -3)})
        esq = [(x0 + 2, 2), (x0 + 6, 2), (x0 + 6, 5), (x0 + 2, 5)]
        for i in range(4):
            m.add_line(esq[i], esq[(i + 1) % 4], dxfattribs={"layer": "A-MUROS"})
    m.add_lwpolyline([(0, 10), (10, 10)], dxfattribs={"layer": "SQ-PRETIL-060"})
    m.add_lwpolyline([(12, 10), (16, 10), (16, 14), (12, 14)], close=True, dxfattribs={"layer": "SQ-CHAFLAN-015"})
    d.saveas(ruta)


class FaseDos(unittest.TestCase):
    """F2: verticales por capa (largo × altura del nombre). F5: copiar a plantas iguales."""

    @classmethod
    def setUpClass(cls):
        ruta = TMP / "fase2.dxf"
        dxf_fase2(ruta)
        O.crear("Prueba fase2", prefijo="V")
        cls.ruta = ruta
        cls.meta = O.agregar_plano("Prueba fase2", "fase2.dxf", ruta.read_bytes())

    def test_verticales(self):
        lin = [d for d in O.cargar("Prueba fase2")["areas"] if d.get("lineal")]
        self.assertEqual(len(lin), 2)
        pretil = next(d for d in lin if abs(d["altura"] - 0.60) < 1e-9)
        chaflan = next(d for d in lin if abs(d["altura"] - 0.15) < 1e-9)
        self.assertAlmostEqual(pretil["cantidad"], 10 * 0.60, places=4)
        self.assertAlmostEqual(chaflan["cantidad"], 16 * 0.15, places=4)
        self.assertEqual(pretil["area"], 0)
        self.assertEqual(pretil["estado"], "pendiente")
        # al exportar, la vertical entra al CSV con su cantidad y al DXF marcado en su capa
        O.actualizar_area("Prueba fase2", pretil["id"], {"estado": "va", "nombre": "Pretil azotea"})
        r = O.exportar_todo("Prueba fase2")
        aprobadas = [d for d in O.cargar("Prueba fase2")["areas"] if d["estado"] in ("va", "por_confirmar")]
        self.assertEqual(r["filas"], len(aprobadas))
        csvs = list((O.carpeta("Prueba fase2") / "exportaciones").glob("*.csv"))
        texto = csvs[0].read_text("utf-8-sig")
        self.assertIn("Pretil azotea", texto)
        marcados = list((O.carpeta("Prueba fase2") / "exportaciones").glob("*.dxf"))
        doc = ezdxf.readfile(marcados[0])
        self.assertEqual(len(doc.modelspace().query('LWPOLYLINE[layer=="SQ-VERTICAL-060"]')), 1)
        pdfs = list((O.carpeta("Prueba fase2") / "exportaciones").glob("*vistas-marcadas.pdf"))
        self.assertEqual(len(pdfs), 1)
        cuerpo = pdfs[0].read_bytes()
        self.assertTrue(cuerpo.startswith(b"%PDF-1.4") and cuerpo.rstrip().endswith(b"%%EOF"))
        self.assertGreaterEqual(cuerpo.count(b"/Type /Page "), 2)  # una planta + resumen
        O.actualizar_area("Prueba fase2", pretil["id"], {"estado": "pendiente"})
        # el original no se tocó
        self.assertEqual(self.ruta.read_bytes(), (TMP / "fase2.dxf").read_bytes())

    def test_altura_fuera_de_rango_en_capa(self):
        self.assertIsNone(lector.VERTICAL.match("SQ-PRETIL-ABC"))
        self.assertIsNotNone(lector.VERTICAL.match("sq_chaflán_15"))

    def test_copiar_a_plantas(self):
        a = O.nueva_area("Prueba fase2", self.meta["id"], [[2, 2], [6, 2], [6, 5], [2, 5]], "PLANTA BAJA", "SIS-015")
        O.actualizar_area("Prueba fase2", a["id"], {"altura": 0.10, "perimetro_muro": 14})
        r = O.copiar_a_plantas("Prueba fase2", [a["id"]])
        self.assertEqual(len(r["nuevas"]), 1)
        c = r["nuevas"][0]
        self.assertEqual(c["planta"], "NIVEL 2")
        self.assertEqual(c["estado"], "pendiente")
        self.assertAlmostEqual(c["area"], 12, places=4)
        self.assertAlmostEqual(c["cantidad"], 12 + 14 * 0.10, places=4)
        self.assertEqual(c["pts"][0], [32, 2])
        # copiar otra vez no duplica
        self.assertEqual(O.copiar_a_plantas("Prueba fase2", [a["id"]])["nuevas"], [])


class Zonas(unittest.TestCase):
    """Alturas por zona: el nombre llena altura, muro, sistema y grupo; lo editado a mano se respeta."""

    @classmethod
    def setUpClass(cls):
        ruta = TMP / "zonas.dxf"
        dxf_fase2(ruta)
        O.crear("Prueba zonas", prefijo="Z")
        cls.meta = O.agregar_plano("Prueba zonas", "zonas.dxf", ruta.read_bytes())

    def nueva(self, pts):
        return O.nueva_area("Prueba zonas", self.meta["id"], pts, "PLANTA BAJA", "SIS-014")

    def test_regadera_tres_lados(self):
        a = self.nueva([[0, 20], [1.5, 20], [1.5, 20.9], [0, 20.9]])  # 1.5 × 0.9
        r = O.actualizar_area("Prueba zonas", a["id"], {"nombre": "Regadera depto A"})
        self.assertEqual(r["zona"], "Regadera")
        self.assertEqual(r["sistema"], "SIS-015")
        self.assertAlmostEqual(r["perimetro_muro"], 4.8 - 1.5, places=4)
        self.assertAlmostEqual(r["cantidad"], 1.35 + 3.3 * 1.80, places=4)

    def test_lados_por_area(self):
        a = self.nueva([[20, 20], [21.5, 20], [21.5, 20.9], [20, 20.9]])
        O.actualizar_area("Prueba zonas", a["id"], {"nombre": "Regadera esquina"})
        r = O.actualizar_area("Prueba zonas", a["id"], {"lados": 2})  # en esquina: sin la entrada ni el lado de junto
        self.assertAlmostEqual(r["perimetro_muro"], 1.5 + 0.9, places=4)
        self.assertTrue(r["fijo"])
        r = O.actualizar_area("Prueba zonas", a["id"], {"lados": 0})
        self.assertEqual(r["perimetro_muro"], 0)
        with self.assertRaises(ValueError):
            O.actualizar_area("Prueba zonas", a["id"], {"lados": 5})

    def test_mano_manda(self):
        a = self.nueva([[10, 20], [14, 20], [14, 23], [10, 23]])
        O.actualizar_area("Prueba zonas", a["id"], {"altura": 0.25})
        r = O.actualizar_area("Prueba zonas", a["id"], {"nombre": "Terraza"})
        self.assertAlmostEqual(r["altura"], 0.25)
        self.assertNotIn("zona", r)

    def test_tabla_editada(self):
        a = self.nueva([[20, 20], [24, 20], [24, 23], [20, 23]])
        O.actualizar_area("Prueba zonas", a["id"], {"nombre": "Azotea", "estado": "pendiente"})
        zonas = O.zonas_de(O.cargar("Prueba zonas"))
        for z in zonas:
            if z["zona"] == "Azotea":
                z["altura"] = 0.45
        r = O.guardar_zonas("Prueba zonas", zonas)
        d = next(x for x in r["areas"] if x["id"] == a["id"])
        self.assertAlmostEqual(d["altura"], 0.45)
        self.assertGreaterEqual(r["actualizadas"], 1)
        with self.assertRaises(ValueError):
            O.guardar_zonas("Prueba zonas", [{"zona": "X", "palabras": ["X"], "altura": 9}])
        with self.assertRaises(ValueError):
            O.guardar_zonas("Prueba zonas", [{"zona": "X", "palabras": ["X"], "sistema": "SIS-999", "altura": 1}])
        with self.assertRaises(ValueError):  # «mide a»: solo paño de muro o acabado
            O.guardar_zonas("Prueba zonas", [{"zona": "X", "palabras": ["X"], "altura": 1, "cara": "eje"}])
        r = O.guardar_zonas("Prueba zonas", [{"zona": "Regadera", "palabras": ["REGADERA"], "altura": 1.8, "cara": "acabado"}])
        self.assertEqual(r["zonas"][0]["cara"], "acabado")
        r = O.guardar_zonas("Prueba zonas", [{"zona": "Regadera", "palabras": ["REGADERA"], "altura": 1.8}])
        self.assertEqual(r["zonas"][0]["cara"], "pano")


def dxf_fase2_v2(ruta: Path, dx: float = 100.0) -> None:
    """Versión 2 del plano de fase 2, movida dx: el cuarto de NIVEL 2 crece de 4 a 5 m de ancho."""
    d = ezdxf.new("R2018")
    d.header["$INSUNITS"] = 6
    m = d.modelspace()
    for capa in ("A-MUROS", "A-TEXTO", "SQ-PRETIL-060", "SQ-CHAFLAN-015"):
        d.layers.add(capa)
    for x0, titulo, ancho in ((0, "PLANTA BAJA", 4), (30, "NIVEL 2", 5)):
        m.add_text(titulo, height=0.65, dxfattribs={"layer": "A-TEXTO", "insert": (x0 + 5 + dx, -3)})
        esq = [(x0 + 2 + dx, 2), (x0 + 2 + ancho + dx, 2), (x0 + 2 + ancho + dx, 5), (x0 + 2 + dx, 5)]
        for i in range(4):
            m.add_line(esq[i], esq[(i + 1) % 4], dxfattribs={"layer": "A-MUROS"})
    m.add_lwpolyline([(0 + dx, 10), (10 + dx, 10)], dxfattribs={"layer": "SQ-PRETIL-060"})
    m.add_lwpolyline([(12 + dx, 10), (16 + dx, 10), (16 + dx, 14), (12 + dx, 14)], close=True, dxfattribs={"layer": "SQ-CHAFLAN-015"})
    m.add_lwpolyline([(20 + dx, 10), (25 + dx, 10)], dxfattribs={"layer": "SQ-PRETIL-060"})  # pretil nuevo
    d.saveas(ruta)


def dxf_bano(ruta: Path) -> None:
    """Baño 3 × 2 con puerta; regadera de 1.2 × 1.0 en la esquina: 3 muros, sardinel doble (0.10) del lado abierto
    y una banca (mobiliario fijo) que la parte; la llave es un bloque «Shower_Faucet» en el muro."""
    d = ezdxf.new("R2018")
    d.header["$INSUNITS"] = 6
    m = d.modelspace()
    for capa in ("A-MUROS", "A- Sardinel", "A- mobiliario fijo", "A-TEXTO"):
        d.layers.add(capa)
    muros = [((0, 0), (2, 0)), ((2.8, 0), (3, 0)), ((3, 0), (3, 2)), ((3, 2), (0, 2)), ((0, 2), (0, 0)),
             ((1.2, 1.0), (1.2, 2.0))]
    for a, b in muros:
        m.add_line(a, b, dxfattribs={"layer": "A-MUROS"})
    for y in (1.0, 1.1):
        m.add_line((0, y), (1.2, y), dxfattribs={"layer": "A- Sardinel"})
    m.add_line((0.9, 1.1), (0.9, 2.0), dxfattribs={"layer": "A- mobiliario fijo"})
    blk = d.blocks.new("Shower_Faucet")
    blk.add_circle((0, 0), 0.04)
    m.add_blockref("Shower_Faucet", (0.05, 1.55), dxfattribs={"layer": "A- mobiliario fijo"})
    m.add_text("PLANTA BAJA", height=0.65, dxfattribs={"layer": "A-TEXTO", "insert": (0.5, -3)})
    d.saveas(ruta)


class Deteccion(unittest.TestCase):
    """Detección por reglas (sin IA): la regadera se mide de muro a muro, cruzando sardinel y banca."""

    @classmethod
    def setUpClass(cls):
        ruta = TMP / "bano.dxf"
        dxf_bano(ruta)
        O.crear("Prueba bano", prefijo="R")
        cls.meta = O.agregar_plano("Prueba bano", "bano.dxf", ruta.read_bytes())

    def test_regadera_muro_a_muro(self):
        self.assertEqual(self.meta["detectadas"], 1)
        a = next(d for d in O.cargar("Prueba bano")["areas"] if "detectada" in d["origen"])
        self.assertAlmostEqual(a["area"], 1.2 * 1.0, delta=1.2 * 0.02)
        self.assertEqual(a["estado"], "pendiente")  # la persona decide
        self.assertEqual(a["zona"], "Regadera")
        self.assertAlmostEqual(a["altura"], 1.80)
        self.assertAlmostEqual(a["perimetro_muro"], a["perimetro"] - 1.2, delta=0.05)  # 3 muros: sin la entrada

    def test_no_en_planos_medidos(self):
        o = {"reglas": {"capas_medidas": ["SQ-IMPER-MEDIDO"]}}
        plano = type("P", (), {"poligonos": [type("Q", (), {"capa": "SQ-IMPER-MEDIDO"})()]})()
        self.assertEqual(O.detectar_en_plano(o, plano, [], "p1"), 0)


class LectorRapido(unittest.TestCase):
    """El lector propio (dxf_rapido) lee lo mismo que ezdxf completo: largo de líneas por capa, contornos, textos
    y bloques. Cubre arcos con el sistema del objeto al revés (espejo), bulges, elipses, splines, inserciones
    giradas/escaladas/en espejo, MINSERT, HATCH con lados y arco en sentido horario, MLINE y cotas."""

    @classmethod
    def setUpClass(cls):
        d = ezdxf.new("R2018", setup=True)
        m = d.modelspace()
        b = d.blocks.new("MUEBLE", base_point=(1, 1))
        b.add_line((0, 0), (2, 0)); b.add_circle((1, 1), 0.5, dxfattribs={"layer": "A-MUEBLE"})
        b.add_text("REGADERA", height=0.2, dxfattribs={"insert": (1, 1.5)})
        b2 = d.blocks.new("DEPTO")
        b2.add_lwpolyline([(0, 0), (5, 0), (5, 4), (0, 4)], close=True, dxfattribs={"layer": "A-MUROS"})
        b2.add_blockref("MUEBLE", (2, 2), dxfattribs={"rotation": 30, "xscale": 1.5, "yscale": 1.5})
        m.add_blockref("DEPTO", (10, 0), dxfattribs={"layer": "DEPTOS"})
        m.add_blockref("DEPTO", (30, 0), dxfattribs={"layer": "DEPTOS", "xscale": -1, "rotation": 90})
        mi = m.add_blockref("MUEBLE", (0, 20)); mi.grid(size=(2, 3), spacing=(3, 4))
        m.add_arc((5, 5), 2, 10, 200, dxfattribs={"layer": "A-ARCOS", "extrusion": (0, 0, -1)})
        m.add_circle((50, 5), 1.2, dxfattribs={"layer": "A-ARCOS"})
        m.add_lwpolyline([(0, 0, 0, 0, 0.5), (4, 0, 0, 0, 0), (4, 3), (0, 3)], format="xyseb", close=True,
                         dxfattribs={"layer": "IMPER"})
        m.add_polyline2d([(60, 0), (64, 0), (64, 2), (60, 2)], close=True, dxfattribs={"layer": "IMPER"})
        m.add_ellipse((70, 5), major_axis=(3, 1), ratio=0.4, dxfattribs={"layer": "A-ARCOS"})
        m.add_spline([(80, 0), (82, 3), (85, 1), (88, 4)], dxfattribs={"layer": "A-ARCOS"})
        m.add_mtext("PLANTA\\PBAJA {\\fArial|b1;N1}", dxfattribs={"layer": "A-TEXTO", "insert": (0, -5), "char_height": 0.6})
        m.add_text("PLANTA TIPO", height=0.6, dxfattribs={"layer": "A-TEXTO", "insert": (40, -5)})
        h = m.add_hatch(dxfattribs={"layer": "SQ-IMPER-RELLENO"})
        h.paths.add_polyline_path([(90, 0, 0), (95, 0, 0.3), (95, 4, 0), (90, 4, 0)], is_closed=True)
        ep = h.paths.add_edge_path()
        ep.add_line((100, 0), (104, 0)); ep.add_arc((104, 2), 2, 270, 90, ccw=True)
        ep.add_line((104, 4), (100, 4)); ep.add_line((100, 4), (100, 0))
        h2 = m.add_hatch(dxfattribs={"layer": "SQ-IMPER-RELLENO"})
        ep2 = h2.paths.add_edge_path()
        ep2.add_line((110, 0), (114, 0)); ep2.add_arc((114, 2), 2, 90, 270, ccw=False)
        ep2.add_line((114, 4), (110, 4)); ep2.add_line((110, 4), (110, 0))
        ml = m.add_mline([(120, 0), (130, 0), (130, 8)], dxfattribs={"layer": "A-MUROS", "scale_factor": 0.15})
        m.add_linear_dim(base=(0, -2), p1=(0, 0), p2=(4, 0), dxfattribs={"layer": "A-COTAS"}).render()
        cls.ruta = TMP / "rapido.dxf"
        d.saveas(cls.ruta)

    def test_igual_que_ezdxf(self):
        import collections
        import numpy as np
        from cuantificador import lector as L

        a = L.leer_rapido(str(self.ruta)); b = L.leer_ezdxf(str(self.ruta))

        def largos(p):
            s = np.frombuffer(bytes(p.seg), dtype=np.float32).reshape(-1, 4).astype(float)
            c = np.frombuffer(bytes(p.seg_capa), dtype=np.uint16)
            ln = np.hypot(s[:, 2] - s[:, 0], s[:, 3] - s[:, 1])
            return {n: float(ln[c == k].sum()) for k, n in enumerate(p.capas_seg)}

        la, lb = largos(a), largos(b)
        for capa in ("A-MUROS", "A-MUEBLE", "DEPTOS", "A-ARCOS", "IMPER"):
            self.assertAlmostEqual(la.get(capa, 0), lb.get(capa, 0), delta=0.01 * max(lb.get(capa, 0), 1), msg=capa)
        # la cota: aquí sus líneas van en la capa de la cota; ezdxf deja en «0» las de su bloque
        cota = lambda d: d.get("A-COTAS", 0) + d.get("0", 0)
        self.assertAlmostEqual(cota(la), cota(lb), delta=0.01 * cota(lb))
        pa = sorted((q.capa, round(q.area, 2)) for q in a.poligonos)
        pb = sorted((q.capa, round(q.area, 2)) for q in b.poligonos)
        self.assertEqual(len(pa), len(pb))
        for (ca, aa), (cb, ab) in zip(pa, pb):
            self.assertEqual(ca, cb); self.assertAlmostEqual(aa, ab, delta=0.01 * max(ab, 1))
        self.assertEqual(sorted((t.texto, round(t.x, 3)) for t in a.textos), sorted((t.texto, round(t.x, 3)) for t in b.textos))
        self.assertEqual(sorted((t.texto, round(t.x, 3), round(t.y, 3)) for t in a.textos_anidados),
                         sorted((t.texto, round(t.x, 3), round(t.y, 3)) for t in b.textos_anidados))
        self.assertEqual(collections.Counter(n for n, *_ in a.bloques), collections.Counter(n for n, *_ in b.bloques))
        self.assertEqual(sorted((n, round(x, 3), round(y, 3)) for n, _, x, y in a.bloques),
                         sorted((n, round(x, 3), round(y, 3)) for n, _, x, y in b.bloques))
        for k in range(4):
            self.assertAlmostEqual(a.caja[k], b.caja[k], delta=0.02)


class CaraInterior(unittest.TestCase):
    """Christopher (11-dic): la regadera cerrada en la proyección del muro llega a la primera cara desde adentro y
    sigue el quiebre de la columna en escalón."""

    def test_escalon_y_cara(self):
        import numpy as np
        from cuantificador import detectar as D
        rect = [(0, 0), (1.5, 0), (1.5, 1.2), (0, 1.2)]  # lados desde esquinas de muro, 3 cm afuera del acabado
        caras = np.array([
            [0.03, 0.03, 1.47, 0.03],      # acabado abajo
            [1.47, 0.03, 1.47, 0.70],      # acabado derecha junto a la columna
            [1.47, 0.70, 1.70, 0.70],      # cara de la columna
            [1.70, 0.70, 1.70, 1.20],      # acabado derecha arriba (más afuera: la columna ya no está)
            [0.03, 0.03, 0.03, 1.20],      # acabado izquierda
        ])
        r = D._escalonar(rect, caras)
        esperado = 1.44 * 1.17 + 0.23 * 0.50  # rectángulo al acabado + el escalón arriba de la columna
        self.assertAlmostEqual(D._area(r), esperado, delta=0.02)
        self.assertEqual(len(r), 6)
        # el lado del cancel (arriba, sin muro) se queda donde estaba
        self.assertAlmostEqual(max(y for _, y in r), 1.2, places=3)


class Versiones(unittest.TestCase):
    """Comparar versiones: lo igual conserva su revisión e ID; lo que cambió vuelve a pendiente; lo nuevo se marca."""

    def test_comparar(self):
        v1, v2 = TMP / "ver-v1.dxf", TMP / "ver-v2.dxf"
        dxf_fase2(v1)
        dxf_fase2_v2(v2)
        O.crear("Prueba versiones", prefijo="W")
        p1 = O.agregar_plano("Prueba versiones", "ver-v1.dxf", v1.read_bytes())
        a = O.nueva_area("Prueba versiones", p1["id"], [[2, 2], [6, 2], [6, 5], [2, 5]], "PLANTA BAJA", "SIS-015")
        b = O.nueva_area("Prueba versiones", p1["id"], [[32, 2], [36, 2], [36, 5], [32, 5]], "NIVEL 2", "SIS-015")
        pretil = next(d for d in O.cargar("Prueba versiones")["areas"] if d.get("lineal") and d["altura"] == 0.6)
        O.actualizar_area("Prueba versiones", pretil["id"], {"estado": "va", "nombre": "Pretil norte"})
        p2 = O.agregar_plano("Prueba versiones", "ver-v2.dxf", v2.read_bytes())
        r = O.comparar_version("Prueba versiones", p1["id"], p2["id"])
        self.assertEqual(r["traslado"], [100.0, 0.0])
        por_id = {d["id"]: d for d in r["areas"]}
        self.assertEqual(por_id[a["id"]]["version"], "igual")
        self.assertEqual(por_id[a["id"]]["estado"], "va")
        self.assertEqual(por_id[a["id"]]["pts"][0], [102, 2])
        self.assertEqual(por_id[b["id"]]["version"], "cambio")
        self.assertEqual(por_id[b["id"]]["estado"], "pendiente")
        self.assertEqual(por_id[pretil["id"]]["estado"], "va")       # el pretil conserva su revisión
        self.assertEqual(por_id[pretil["id"]]["nombre"], "Pretil norte")
        self.assertTrue(all(d["plano"] == "ver-v2.dxf" for d in r["areas"]))
        self.assertEqual(r["cuenta"]["nueva"], 1)                    # solo el pretil nuevo
        self.assertEqual(len([d for d in r["areas"] if d.get("lineal")]), 3)  # sin duplicados


class QuitarPlano(unittest.TestCase):
    def test_quitar(self):
        ruta = TMP / "quitar.dxf"
        dxf_fase2(ruta)
        antes = ruta.read_bytes()
        O.crear("Prueba quitar", prefijo="Q")
        m = O.agregar_plano("Prueba quitar", "quitar.dxf", antes)
        self.assertTrue(O.cargar("Prueba quitar")["areas"])
        r = O.quitar_plano("Prueba quitar", m["id"])
        o = O.cargar("Prueba quitar")
        self.assertEqual((o["planos"], o["areas"]), ([], []))
        self.assertEqual(r["quitadas"], 2)
        self.assertEqual(list((O.carpeta("Prueba quitar") / "cache").iterdir()), [])
        self.assertEqual(ruta.read_bytes(), antes)  # el original no se tocó
        m2 = O.agregar_plano("Prueba quitar", "quitar.dxf", antes)  # se puede volver a agregar
        self.assertEqual(m2["id"], "p1")


class TitulosFueraDelDibujo(unittest.TestCase):
    def test_texto_suelto_lejano_no_tapa_los_titulos(self):
        """Marina Towers B: «REAR DOOR(PB)» de letra gigante a 13 km tapaba las 25 plantas."""
        from cuantificador import lector as L
        p = L.Plano.__new__(L.Plano)
        p.caja = (0.0, 0.0, 100.0, 40.0)
        p.seg = b""
        p.textos = [L.Texto("0", "PLANTA ARQUITECTONICA N01", 10, 5, 1.0),
                    L.Texto("0", "PLANTA ARQUITECTONICA N02", 50, 5, 1.0),
                    L.Texto("DIMM", "REAR DOOR(PB)", 15000, 7000, 40.0)]
        t = [x.texto for x in L.titulos_de_planta(p)]
        self.assertEqual(t, ["PLANTA ARQUITECTONICA N01", "PLANTA ARQUITECTONICA N02"])


class Validacion(unittest.TestCase):
    def fila(self, **k):
        base = {c: "" for c in exportar.COLUMNAS}
        base.update({"Import_ID": "X-1-P", "Nivel": "N1", "Area": "A", "Sistema": "SIS-015", "Largo_m": "1", "Piezas": "1", "Grupo": "Base"})
        base.update(k)
        return base

    def test_reglas_de_la_app(self):
        self.assertEqual(exportar.validar([self.fila()]), [])
        self.assertTrue(exportar.validar([self.fila(Sistema="")]))
        self.assertTrue(exportar.validar([self.fila(Area="x" * 61)]))
        self.assertTrue(exportar.validar([self.fila(Grupo="Otro")]))
        self.assertTrue(exportar.validar([self.fila(), self.fila()]))  # Import_ID repetido


class CasosDorados(unittest.TestCase):
    """Cantidades aprobadas por Christopher (±1 %; en la práctica cuadran a centésimas)."""

    def total(self, ruta: Path, prefijo: str) -> dict:
        plano = lector.leer(str(ruta))
        tot: dict = {}
        for a in A.proponer(plano, REGLAS, prefijo, 1):
            if a.cantidad_plano is None:
                continue
            k = f"{a.sistema} {a.grupo}"
            tot[k] = tot.get(k, 0) + a.cantidad
        return tot

    @unittest.skipUnless((RAIZ / "insumos/bsl/medido.dxf").exists(), "sin insumos/bsl/medido.dxf")
    def test_bsl(self):
        t = self.total(RAIZ / "insumos/bsl/medido.dxf", "BSL")
        for k, v in {"SIS-015 base": 5024.68, "SIS-008 base": 678.47, "SIS-014 base": 607.52}.items():
            self.assertAlmostEqual(t[k], v, delta=v * 0.01, msg=k)

    @unittest.skipUnless((RAIZ / "insumos/lh02/medido.dxf").exists(), "sin insumos/lh02/medido.dxf")
    def test_lh02(self):
        t = self.total(RAIZ / "insumos/lh02/medido.dxf", "LH02")
        self.assertAlmostEqual(t["SIS-014 base"], 790.0, delta=7.9)
        self.assertAlmostEqual(t["SIS-014 por_confirmar"], 56.34, delta=0.6)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class Volumetria(unittest.TestCase):
    """Formato de la volumetría de Kirah y niveles de las plantas tipo (11-dic: «N2-N6» contaba 1 nivel)."""

    def test_niveles(self):
        for t, n in (("PLANTA TIPO N2-N6", 5), ("NIVEL 2 AL 4", 3), ("NIVELES 2 A 5", 4), ("NIVEL 5-8", 4),
                     ("NIVEL 12-16", 4), ("PLANTA BAJA", 1)):
            self.assertEqual(lector.niveles_de(t), n, t)

    def test_tipos(self):
        from cuantificador import exportar as E

        def area(i, nombre, ar, ml, alt=2.3, planta="N2"):
            return A.Area(id=f"X-{i}", plano="p", planta=planta, nombre=nombre, sistema="S", grupo="base", pts=[],
                          area=ar, perimetro=0, perimetro_muro=ml, altura=alt, estado="va")
        ar = [area(1, "Regadera", 1.63, 3.8), area(2, "Regadera", 1.64, 3.82), area(3, "Regadera", 2.05, 3.57),
              area(4, "Terraza tipo 2", 8, 12, 0.1), area(5, "Terraza 3", 9, 13, 0.1), area(6, "Regadera", 1.63, 3.8, planta="PB")]
        t = E.tipos_por_planta(ar)
        self.assertEqual([p for p, _n, _z in t], ["N2", "PB"])
        zonas = dict(t[0][2])
        self.assertEqual([len(g) for g in zonas["Regadera"]], [2, 1])
        self.assertEqual(len(zonas["Terraza"]), 2)
