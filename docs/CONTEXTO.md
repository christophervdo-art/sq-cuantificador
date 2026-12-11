# Contexto: Cuantificador SQ

- **Para quién:** Christopher (ventas en Selloquin, Monterrey). Cuantifica impermeabilización desde planos de clientes
  (que dibujan los clientes) para cotizar y licitar. Hoy lo hacía con Claude en la nube, con días de ida y vuelta.
- **Meta:** de un DXF recibido a un CSV que la app acepta a la primera, con cada cantidad aprobada por él y marcada en el
  plano, en menos de 2 horas para una obra como Barrio Santa Lucía (BSL).
- **Dónde se usa:** PC de la oficina (Windows, sin Python, sin Docker, sin el repo): zip portátil con Python embebible.
  **Dónde se construye:** PC de casa con Claude Code (tiene Docker y el repo sq-ecosistema).
- **Descartado (9-dic):** hacerla como app de escritorio de Claude (artifact): las páginas no pueden descargar nada y
  Pyodide no arranca. DWG directo: ODA File Converter no (licencia), LibreDWG solo para pruebas; se pide DXF (GUARDARCOMO).
- **Casos dorados:** BSL (cementicio 5,024.68, vehicular 678.47, SBS 607.52 m²), LH02 (SBS 790.0 base + 56.3 por
  confirmar), MOST F1 (pendiente de probar: áreas del sombreado del cliente).

## Estado (11-dic-2026, v0.5.0)
- Detección por reglas (sin IA) de **regaderas**, de muro a muro con sardinel y banca (criterio de Christopher, 10-dic):
  se propone sola en planos sin capa SQ medida, como «pendiente» con nota. BSL: 46 de 49 al 10 % (32 al 2 %);
  MOST: 32 de 37 al 2 %. Terrazas (hasta cancel/barandal) medidas pero apagadas: 6 de 24. Detalle en `detectar.py`.
- «Lados con muro» 2, 3 o 4 en la tabla de zonas y en cada área (2 = regadera en esquina).
- Pendiente: probar con los planos y volumetrías de Kirah (carpeta KIRAH de «SQ PLANOS OBRAS CLIENTES»).

## Estado (10-dic-2026, v0.2.0)
Revisión de la pantalla (impeccable + break-ui + principios de Felix, 21/40) y sus arreglos: límites en el servidor
(altura 0–6 m, niveles 1–60, muro ≤ perímetro), avance «Revisadas X de N», aviso de pendientes y sin nombre al exportar,
V/N/C avanzan solas, Ctrl+Z, lista por planta con «Va a N», filtros planta/difieren/sin nombre, nombres propuestos con el
texto del plano (BSL: 55 de 133; plantas tipo copian el nombre de la rotulada), borrar áreas trazadas a mano, ventana
nativa con pywebview 6.2.1 (auditoría 🟡 aprobada por Christopher; Edge `--app` de respaldo).

## Estado anterior (9-dic-2026, v0.1.0, construida en la nube)
Ver `docs/revisiones/2026-12-09-reporte-nube.md`.

## Estado (10-dic-2026, v0.3.0)
- F2: verticales por capa. Una línea o polilínea en `SQ-PRETIL-060`, `SQ-CHAFLAN-015`, `SQ-ZOCLO-010`, `SQ-MURO-120` o `SQ-VERTICAL-030` (altura en cm en el nombre) sale como área vertical: largo × altura. En el DXF marcado va a `SQ-VERTICAL-<cm>`.
- F5: «Copiar a plantas iguales» (ficha y encabezado de planta): busca las mismas esquinas en las otras plantas; las copias quedan pendientes. BSL (polígonos dorados): desde 5-8, 33 de 41 copias exactas al 1 %.
- Detección automática por textos (`detectar.py`): experimental y desconectada. Contra BSL solo 3 de 133 áreas cuadran (regaderas partidas por sardineles, terrazas hasta el borde de losa). Falta el criterio de Christopher por zona.
- F3 (importador en la app) ya existe; F4 (subir desde la app) lo reemplaza esta herramienta de escritorio.

## Estado (10-dic-2026, v0.4.0, mejoras del consejo, Christopher: «A en todas»)
- Alturas por zona (`reglas.json` → `zonas`, editable por obra en «Alturas por zona…»): el nombre de un área trazada a mano llena altura, muro (3 o 4 lados), sistema y grupo. Valores de BSL, provisionales. Lo editado a mano queda «fijo».
- Comparar versiones (`obra.comparar_version`): compara las líneas del cliente (sin capas SQ-*) a 30 cm del contorno; igual conserva revisión e ID, cambió/no está vuelve a pendiente, lo nuevo se marca. BSL: 133/133 iguales contra sí mismo; con un muro movido, solo esa terraza.
- Lámina PDF (`lamina.py`, PDF escrito a mano, tabloide): una hoja por planta + resumen; logo de Selloquin, sin precios.
- Velocidad: cada bloque se descompone una vez (agregar BSL 11.4 → 7 s en la nube); el DXF marcado se escribe en un hilo aparte.
