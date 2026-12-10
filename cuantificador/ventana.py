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
    """Abre la ventana nativa en un proceso aparte y espera a que se cierre.

    Va en otro proceso porque si WebView2 o .NET fallan dentro de Windows (no en Python) el proceso muere sin aviso;
    así el servidor sigue vivo y, si la ventana nunca llegó a mostrarse, se abre con Edge. Regresa False en ese caso.
    """
    if os.name != "nt" or os.environ.get("CUANTIFICADOR_SIN_NATIVA") == "1":
        return False
    import sys
    import time

    marca = almacen / "mostrada.txt"
    almacen.mkdir(parents=True, exist_ok=True)
    marca.unlink(missing_ok=True)
    exe = sys.executable  # pythonw.exe (sin consola) o python.exe (con consola)
    t = time.time()
    try:
        proc = subprocess.run([exe, "-I", "-m", "cuantificador.nativa", url, str(almacen), str(icono)], check=False)
    except OSError as e:
        print(f"Ventana nativa no disponible ({e}); se abre con Edge.")
        return False
    if marca.exists():
        return True  # se mostró y la persona la cerró
    print(f"Ventana nativa no se mostró (código {proc.returncode}, {time.time() - t:.1f} s); se abre con Edge.")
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
