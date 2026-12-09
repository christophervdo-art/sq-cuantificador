# Instrucciones para Claude Code: Cuantificador SQ

Herramienta de escritorio, aparte de la app de producción SQ Ecosistema (`christophervdo-art/sq-ecosistema`), que convierte
un plano DXF de un cliente en partidas de impermeabilización **revisadas por una persona** y las exporta al importador de
medidas de la app (CSV). Christopher (dueño del producto, no programador) es el único usuario por ahora. Todo en español.

Contexto y estado: `docs/CONTEXTO.md`. Método de cuantificación: `docs/metodo.md`. Contrato con la app: `docs/contrato-csv.md`.

## Reglas
1. **Los planos y datos de clientes nunca van a git** (`obras/`, `insumos/`, `data/privado/` están en `.gitignore`).
   En pruebas se usa el DXF sintético de `pruebas/`; los casos dorados leen `insumos/` si existe.
2. **El original nunca se modifica:** la herramienta guarda una copia del DXF y escribe resultados solo en la carpeta de la obra.
   `G:\Unidades compartidas\SQ PLANOS OBRAS CLIENTES` es de solo lectura.
3. **La herramienta propone, la persona decide:** ninguna cantidad se exporta sin «Va» o «Por confirmar».
4. **Servidor solo local:** `127.0.0.1`, llave por sesión (`X-Llave`), revisión de `Host`, sin rutas fuera de la carpeta de obras.
5. **Dependencias:** solo las de `empaque/ruedas-windows.txt` (versiones y SHA-256 fijos). Una nueva pasa antes por
   `/extension-safety-audit`, con más de 7 días publicada, y Christopher la aprueba si sale 🟡/🔴.
6. **Contrato CSV:** si cambia `web/lib/importar-medidas.ts` o `app.importar_medidas()` en sq-ecosistema, se actualiza
   `docs/contrato-csv.md` y `exportar.validar()` con su prueba.
7. **Nunca califiques tu propio trabajo:** pruebas (`python -m unittest discover -s pruebas -v`), casos dorados, el
   importador real (`prepararFilas()` de la app) y un revisor sin tu contexto.
8. Git: commits pequeños en español; nunca `--force` sobre `main`.

## Quién decide
- Tú: diseño técnico, código, pruebas, pantallas.
- Christopher: sistema por tipo de zona, alturas por defecto, qué se cuantifica, paquetes 🟡/🔴, todo lo que toque la app de
  producción. Preguntas en lote, formato A/B con recomendación.

## Comandos
- Correr en desarrollo: `python -m cuantificador` (abre el navegador en http://127.0.0.1:8765/).
  Variables: `CUANTIFICADOR_OBRAS` (carpeta de obras), `CUANTIFICADOR_PUERTO`, `CUANTIFICADOR_SIN_NAVEGADOR=1`.
- Pruebas: `python -m unittest discover -s pruebas -v`.
- Paquete para la oficina: ver `empaque/empaquetar.py` (docstring con los 3 pasos).
- Skills de diseño (copiarlas de sq-ecosistema/.claude/skills con su FUENTES.md al usarlas): `impeccable`, `taste-skill`,
  `emil-design-eng`, `break-ui`.
