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

## Estado (9-dic-2026, v0.1.0, construida en la nube)
Ver `docs/revisiones/2026-12-09-reporte-nube.md`.
