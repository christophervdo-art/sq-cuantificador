# Contrato del CSV con la app SQ Ecosistema

Origen: `sq-ecosistema/web/lib/importar-medidas.ts` y la función `app.importar_medidas()` (migración `20261201100000`),
leídos en el commit `186f8e9` (9-dic-2026). Si la app cambia, se actualiza este archivo, `cuantificador/exportar.py`
(`COLUMNAS`, `validar`) y su prueba.

| Columna | Obligatoria | Qué pone el Cuantificador |
|---|---|---|
| Import_ID | sí | `<ID del área>-P` (único) |
| Folio | no (pero la carga la liga a la cotización) | folio capturado en la obra |
| Proyecto, Elaboro, Fecha_Medicion | no | datos de la obra; fecha de exportación |
| Nivel | sí, 1–60 caracteres | planta (título del plano), recortada a 60 |
| Area | sí, 1–60 caracteres | nombre del área o su ID, recortado a 60 |
| Sistema | sí | clave del catálogo (SIS-015 cementicio, SIS-008 vehicular, SIS-014 SBS…) |
| Elemento | no | vacío |
| Tipo | no | `Suma` |
| Descripcion | no | ID, grupo, cálculo (área neta + perímetro × altura, niveles) y origen |
| Largo_m | sí, > 0 | **cantidad de un nivel** en m² |
| Ancho_Alto_m | no | `1` |
| Piezas | no | número de niveles (12-16 = 4: no hay piso 13) |
| Grupo | no (vacío = Base) | `Base`, `Opcional` o `Por confirmar` (la app normaliza acentos, mayúsculas y espacios) |

Otras reglas de la app: separador `,` o `;`; máximo 2,000 filas; un Grupo fuera de la lista lo rechaza la base con el
número de fila. El archivo se escribe en UTF-8 con BOM para que Excel lo abra bien.

Comprobado el 9-dic-2026: el CSV de BSL (133 partidas) pasó `prepararFilas()` real con 0 errores y sus totales cuadran
con lo aprobado (ver `docs/revisiones/2026-12-09-reporte-nube.md`).
