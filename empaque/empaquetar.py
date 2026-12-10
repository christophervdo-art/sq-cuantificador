"""Arma el .zip portátil del Cuantificador SQ para la PC de la oficina (Windows, sin instalar nada).

Se corre en la PC de casa (o en cualquier máquina con Python 3.11+), desde la raíz del repo:

    1. Bajar el Python embebible oficial de python.org (Windows embeddable package 64-bit, 3.13.x) y
       comparar su SHA-256 con el que publica python.org en la página de esa versión.
    2. Bajar las ruedas con sus hashes fijos:
         python -m pip download --require-hashes --no-deps --only-binary=:all: --platform win_amd64 ^
             --python-version 3.13 --implementation cp -d ruedas -r empaque/ruedas-windows.txt
    3. python empaque/empaquetar.py --python python-3.13.X-embed-amd64.zip --ruedas ruedas

Resultado: dist/Cuantificador-SQ-<versión>.zip con esta forma:

    Cuantificador SQ/
      Cuantificador SQ.vbs      ← doble clic (o el icono del escritorio)
      LEEME.txt
      python/                   ← Python embebible + Lib/site-packages (ezdxf, numpy, openpyxl…)
      app/cuantificador/ …      ← el programa
      app/reglas.json

Las obras NO van dentro: se guardan en Documentos\\Cuantificador SQ\\obras, así una versión nueva
del programa se descomprime encima sin tocar el trabajo.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
from cuantificador import __version__  # noqa: E402


def hashes_fijos() -> dict[str, str]:
    fijos = {}
    for linea in (RAIZ / "empaque" / "ruedas-windows.txt").read_text("utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9_.-]+)==([^\s]+)\s+--hash=sha256:([0-9a-f]{64})", linea)
        if m:
            fijos[f"{m.group(1).lower().replace('-', '_')}-{m.group(2)}"] = m.group(3)
    return fijos


def sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--python", required=True, type=Path, help="python-3.13.x-embed-amd64.zip de python.org")
    ap.add_argument("--python-sha256", default="", help="SHA-256 publicado en python.org (recomendado)")
    ap.add_argument("--ruedas", required=True, type=Path, help="carpeta con las ruedas de ruedas-windows.txt")
    ap.add_argument("--salida", type=Path, default=RAIZ / "dist")
    a = ap.parse_args()

    if a.python_sha256 and sha256(a.python) != a.python_sha256.lower():
        sys.exit("El SHA-256 del Python embebible no coincide con el de python.org. No se empaqueta.")
    fijos = hashes_fijos()
    ruedas = sorted(a.ruedas.glob("*.whl"))
    vistas = set()
    for r in ruedas:
        nombre, version = r.name.split("-")[:2]
        clave = f"{nombre.lower()}-{version}"
        if clave not in fijos:
            sys.exit(f"{r.name} no está en empaque/ruedas-windows.txt. No se empaqueta.")
        if sha256(r) != fijos[clave]:
            sys.exit(f"{r.name}: SHA-256 distinto al fijado. No se empaqueta.")
        vistas.add(clave)
    if faltan := set(fijos) - vistas:
        sys.exit(f"Faltan ruedas: {', '.join(sorted(faltan))}")

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "Cuantificador SQ"
        py = base / "python"
        sp = py / "Lib" / "site-packages"
        sp.mkdir(parents=True)
        with zipfile.ZipFile(a.python) as z:
            z.extractall(py)
        pth = next(py.glob("python3*._pth"), None)
        if pth is None or not (py / "python.exe").exists():
            sys.exit("Ese zip no parece el Python embebible de Windows (falta python.exe o python3XX._pth).")
        zipstd = next(py.glob("python3*.zip")).name
        # Solo estas rutas: la biblioteca estándar, las ruedas y el programa. Sin «import site».
        pth.write_text(f"{zipstd}\n.\nLib\\site-packages\n..\\app\n", "utf-8")
        for r in ruedas:  # una rueda es un zip: se descomprime tal cual en site-packages
            with zipfile.ZipFile(r) as z:
                z.extractall(sp)
        # proxy_tools no tiene rueda: copia leída y fijada en el repo.
        shutil.copytree(RAIZ / "empaque" / "vendor" / "proxy_tools", sp / "proxy_tools", ignore=shutil.ignore_patterns("__pycache__"))
        app = base / "app"
        shutil.copytree(RAIZ / "cuantificador", app / "cuantificador", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(RAIZ / "reglas.json", app / "reglas.json")
        for nombre in ("Cuantificador SQ.vbs", "Cuantificador SQ (con consola).bat", "Crear icono en el escritorio.vbs"):
            shutil.copy2(RAIZ / "empaque" / nombre, base / nombre)
        shutil.copy2(RAIZ / "empaque" / "LEEME.txt", base / "LEEME.txt")
        a.salida.mkdir(parents=True, exist_ok=True)
        destino = a.salida / f"Cuantificador-SQ-{__version__}.zip"
        with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for f in sorted(base.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(base.parent))
    print(f"Listo: {destino} ({destino.stat().st_size / 1048576:.1f} MB)  SHA-256 {sha256(destino)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
