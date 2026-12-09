# Reporte 9-dic-2026: Cuantificador SQ v0.1.0 construido en la nube

Christopher pidió «avanza hasta donde puedas y luego se lo paso al Code». Esto es lo que quedó y lo que falta.

## Qué cambió para Christopher
- Hay una herramienta que abre en el navegador (solo en su PC, `127.0.0.1`) y:
  - carga uno o varios DXF **encimados** con interruptor por plano (original del cliente y medido anterior);
  - recupera las áreas ya medidas (capa `SQ-IMPER-MEDIDO` con su etiqueta «ID cantidad») y propone otras de capas
    candidatas; reconoce las plantas y sus niveles (12-16 = 4, sin piso 13);
  - en un plano del cliente sin capas SQ: **«Clic en el cuarto»** toma el contorno cerrado alrededor del clic, o
    «Trazar área» con imán a las líneas; los vértices se arrastran;
  - revisión con **Va / No va / Por confirmar** (teclas V, N, C y flechas), ficha con cantidad, cálculo, etiqueta del plano
    y campos editables; totales por sistema y grupo;
  - **Exportar para la app:** CSV del importador de medidas (revisado con las mismas reglas), Excel sobrio con fórmulas
    (Resumen con SUMIFS, Cantidades) y DXF con las áreas marcadas (`SQ-IMPER-MEDIDO` + achurado 50 % en
    `SQ-IMPER-RELLENO`). El original nunca se toca.

## Evidencia
| Prueba | Resultado |
|---|---|
| BSL medido (2026-12-03h), 133 áreas, todas «Va», exportado | CSV pasó `prepararFilas()` **real** de la app (Node, commit 186f8e9) con 0 errores. Totales: cementicio 5,024.66 (aprobado 5,024.68), vehicular 678.48 (678.47), SBS 607.52 (607.52) m² |
| LH02 medido | SBS 790.00 base (aprobado 790.0) + 56.34 por confirmar (56.3) |
| Excel recalculado con LibreOffice | Resumen = CSV (LH02 790.00 / 56.34) |
| BSL original del cliente, «Clic en el cuarto» en una regadera | rectángulo de 4 vértices, 2.49 m², en < 1 s, línea suelta interior ignorada |
| Pruebas `python -m unittest discover -s pruebas -v` | 11 pruebas OK (sintéticas + doradas BSL/LH02 cuando hay `insumos/`) |
| Seguridad | sin llave → 403; `Host` ajeno → 403; nombres con `..` no salen de la carpeta de obras; DXF dañado se rechaza y no deja copia |
| Velocidad (nube, Linux) | BSL 21–26 MB: lectura + propuestas 11–13 s; meta oficina < 15 s (falta medir en Windows) |

Hallazgos que corregí en el camino: el área que contiene otras medidas (BSL-001 azotea con dos cuartos) contaba doble →
ahora se descuentan las interiores; IDs nuevos chocaban con los de las etiquetas → numeración después del mayor; el
naranja «Por confirmar» salía sin sistema → toma el más usado del plano con nota; Excel redondeaba entradas y no cuadraba
con el CSV → precisión completa.

## Lo que falta (para Claude Code en la PC de casa)
1. **Paquete:** bajar el Python embebible 3.13.x de python.org (desde la nube está bloqueado), comparar SHA-256, bajar las
   ruedas con hashes fijos y correr `empaque/empaquetar.py`. Probar el zip en Windows limpio: doble clic, BSL < 15 s.
2. **MOST F1** como tercer caso dorado (ruta a: sombreado del cliente) y guardar las cantidades esperadas en `data/privado/`.
3. **Pantalla:** pasar `impeccable` (critique/audit), `taste-skill` y `break-ui` (300 áreas, nombres de 60, plano de 30 MB);
   `prompt()` de «Nueva obra» → formulario propio; deshacer (Ctrl+Z) con el historial que ya se guarda; filtro por planta.
4. **«Clic en el cuarto»:** apagar capas de mobiliario para que no corten el relleno (hoy usa todas las líneas visibles);
   descontar ductos interiores; cerrar puertas con un umbral.
5. **Equipo rojo** sin contexto (DXF en mm, bloques anidados, MTEXT, acentos, separador `;`), `/code-review`, `/security-review`.
6. **Sesión cronometrada con Christopher** en una obra nueva real y fricciones a `docs/metodo.md`.

## Provisional (Claude, 9-dic) — cambiable
- Capas candidatas: `IMPER`, `A- Medición`, `A-DETL-GENF`; área mínima 0.25 m².
- Lo exportado va en Largo_m como cantidad de un nivel y Piezas = niveles (como el CSV de BSL que aceptó la app).
- Áreas trazadas a mano entran como «Va»; las propuestas como «Pendiente».

## Preguntas para Christopher (A/B)
1. Un área propuesta que nadie revisó: A) no se exporta (hoy) · B) se exporta como Por confirmar. Recomiendo A.
