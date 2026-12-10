"""Ventana propia de la herramienta (escritorio), sin pestañas ni barra de direcciones.

En Windows se abre con Microsoft Edge en modo aplicación (`--app`), que ya viene en Windows: la herramienta
aparece como un programa más en la barra de tareas. Usa un perfil propio de Edge (dentro de la carpeta del
Cuantificador), así el proceso de la ventana es solo nuestro: al cerrar la ventana se apaga el servidor.
Si no hay Edge (otro sistema), se abre el navegador de siempre.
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
