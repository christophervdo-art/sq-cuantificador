"""Ventana propia de la herramienta (escritorio).

1. Ventana nativa (v0.2): pywebview con el motor WebView2 que ya trae Windows 11. Es un programa propio con su icono
   en la barra de tareas; al cerrarla se apaga todo. Sin herramientas de desarrollador ni servidor de pywebview:
   solo muestra la página local 127.0.0.1 que sirve `servidor.py`.
2. Si pywebview o WebView2 no están: Microsoft Edge en modo aplicación (`--app`) con un perfil propio.
3. Fuera de Windows: el navegador de siempre.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import webbrowser
from pathlib import Path


def _edge() -> str | None:
    if os.name != "nt":
        return None
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if p.exists():
                return str(p)
    return shutil.which("msedge")


def abrir(url: str, perfil: Path) -> subprocess.Popen | None:
    """Abre la ventana y regresa su proceso (para esperar a que se cierre) o None si se usó el navegador."""
    edge = _edge()
    if edge:
        perfil.mkdir(parents=True, exist_ok=True)
        return subprocess.Popen([
            edge, f"--app={url}", f"--user-data-dir={perfil}", "--no-first-run", "--no-default-browser-check",
            "--disable-background-mode", "--window-size=1500,950",
        ])
    webbrowser.open(url)
    return None


def nativa(url: str, almacen: Path, icono: Path) -> bool:
    """Abre la ventana nativa y espera a que se cierre. Regresa False si no se pudo abrir (se usa Edge)."""
    if os.name != "nt" or os.environ.get("CUANTIFICADOR_SIN_NATIVA") == "1":
        return False
    try:
        import ctypes

        # Icono y agrupación propios en la barra de tareas (no la de Python).
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Selloquin.CuantificadorSQ")
        import webview

        almacen.mkdir(parents=True, exist_ok=True)
        webview.create_window("Cuantificador SQ", url, width=1500, height=950, min_size=(1000, 650), text_select=True)
        webview.start(gui="edgechromium", debug=False, private_mode=False, storage_path=str(almacen), icon=str(icono))
        return True
    except Exception as e:  # noqa: BLE001 (sin WebView2 o sin pywebview: se usa Edge)
        print(f"Ventana nativa no disponible ({type(e).__name__}: {e}); se abre con Edge.")
        return False


def aviso(texto: str) -> None:
    """Mensaje visible aunque no haya consola (pythonw)."""
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, texto, "Cuantificador SQ", 0x40)
            return
        except Exception:  # noqa: BLE001
            pass
    print(texto)
