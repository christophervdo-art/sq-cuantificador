# Método de cuantificación (lo que la herramienta aplica)

Tomado de las cuantificaciones aprobadas de BSL, LH02 y MOST F1 (bitácora completa:
`insumos/barrio-santa-lucia/metodo-cuantificacion.md`). Cada corrección nueva de Christopher se anota aquí.

1. **Cantidad de una partida** = (área de piso − áreas interiores ya medidas + perímetro con muro × altura) × niveles.
2. **Alturas por defecto** (`reglas.json`): zoclo 0.10 m (cementicio y vehicular), pretil 0.30 m (SBS en azoteas),
   regadera 1.80 m de muro a muro, cuarto de máquinas 0.40 m. Se cambian por área en la ficha.
3. **Perímetro con muro:** por defecto todo el perímetro; se reduce en la ficha cuando un lado no tiene muro.
4. **Niveles:** salen del título de la planta («PLANTA TIPO NIVEL 5-8» = 4). En México no hay piso 13: «12-16» = 4.
5. **Sistemas por color** de la capa `SQ-IMPER-MEDIDO`: 4 cian = cementicio SIS-015, 200 morado = vehicular SIS-008,
   6 magenta = SBS SIS-014, 40 naranja = Por confirmar (toma el sistema más usado del plano, con nota).
6. **Áreas dentro de áreas** (cuarto de máquinas sobre la azotea): la interior es su propia partida y se descuenta de la
   que la contiene, para no contar dos veces.
7. **Sin nichos** (BSL, 27-nov). Regaderas de muro a muro.
8. **Etiquetas existentes** «ID cantidad» se respetan: el ID se conserva y la altura se deduce para que la cantidad
   cuadre con la etiqueta. Si el contorno no cuadra, la ficha dice «difiere».
9. **Nada se exporta** sin «Va» o «Por confirmar». Lo «Por confirmar» va con Grupo = Por confirmar (no suma a Base).
10. **Plano del cliente sin capas SQ:** se usa «Clic en el cuarto» (toma el contorno cerrado alrededor del clic; líneas
    sueltas como canceles no le quitan área) o «Trazar área». Las esquinas se pegan a los extremos de línea del plano.
