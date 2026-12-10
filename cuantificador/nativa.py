"""Proceso de la ventana nativa (pywebview + WebView2). Lo lanza `ventana.nativa()`.

    python -m cuantificador.nativa <url> <carpeta de datos> <icono>

Escribe «mostrada.txt» en la carpeta de datos cuando la ventana aparece; los errores van a registro.txt.
"""
from __future__ import annotations

import faulthandler
import sys
import time
from pathlib import Path


def main() -> int:
    url, almacen, icono = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
    registro = open(almacen.parent / "registro.txt", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    if sys.stdout is None or sys.stderr is None:
        sys.stdout = sys.stderr = registro
    faulthandler.enable(file=registro)  # si Windows tumba el proceso, queda en el registro dónde fue
    print(f"Ventana nativa: abriendo {url}")
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Selloquin.CuantificadorSQ")
        import webview

        w = webview.create_window("Cuantificador SQ", url, width=1500, height=950, min_size=(1000, 650), text_select=True)
        w.events.shown += lambda: (almacen / "mostrada.txt").write_text(time.strftime("%H:%M:%S"), "utf-8")
        webview.start(gui="edgechromium", debug=False, private_mode=False, storage_path=str(almacen), icon=icono)
    except Exception as e:  # noqa: BLE001
        import traceback

        traceback.print_exc(file=registro)
        print(f"Ventana nativa falló: {type(e).__name__}: {e}", file=registro)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
