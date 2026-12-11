"""Servidor local de la herramienta: solo escucha en 127.0.0.1 y solo responde a su propia pantalla.

- Cada arranque genera una llave al azar que va dentro de la pantalla; toda llamada a /api la exige
  (otra página abierta en el navegador no puede usar la herramienta).
- Revisa el encabezado Host para evitar ataques de "DNS rebinding".
- Solo lee y escribe dentro de la carpeta de obras.
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from . import obra as O

WEB = Path(__file__).resolve().parent / "web"
PUERTO = int(os.environ.get("CUANTIFICADOR_PUERTO", "8765"))
LLAVE = secrets.token_urlsafe(24)
MAX_DXF = 200 * 1024 * 1024


class Manejador(BaseHTTPRequestHandler):
    server_version = "CuantificadorSQ"

    def log_message(self, fmt, *args):  # silencioso
        pass

    def _host_ok(self) -> bool:
        p = self.server.server_address[1]
        return self.headers.get("Host", "") in (f"127.0.0.1:{p}", f"localhost:{p}")

    def _enviar(self, codigo: int, cuerpo: bytes, tipo: str) -> None:
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(cuerpo)

    def _json(self, datos, codigo: int = 200) -> None:
        self._enviar(codigo, json.dumps(datos, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, codigo: int, mensaje: str) -> None:
        self._json({"error": mensaje}, codigo)

    def _cuerpo(self, maximo: int = 5 * 1024 * 1024) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n > maximo:
            raise ValueError("Archivo demasiado grande.")
        return self.rfile.read(n)

    def _api_ok(self) -> bool:
        if not self._host_ok():
            self._error(403, "Host no permitido.")
            return False
        if not secrets.compare_digest(self.headers.get("X-Llave", ""), LLAVE):
            self._error(403, "Llave no válida: vuelve a abrir la herramienta.")
            return False
        return True

    def do_GET(self):
        if not self._host_ok():
            return self._error(403, "Host no permitido.")
        u = urlparse(self.path)
        partes = [unquote(p) for p in u.path.strip("/").split("/") if p]
        try:
            if not partes or partes == ["index.html"]:
                html = (WEB / "index.html").read_text("utf-8").replace("__LLAVE__", LLAVE).replace("__VERSION__", __version__)
                return self._enviar(200, html.encode("utf-8"), "text/html; charset=utf-8")
            if partes in (["icono.ico"], ["favicon.ico"]):
                return self._enviar(200, (WEB / "icono.ico").read_bytes(), "image/x-icon")
            if partes[0] != "api" or not self._api_ok():
                return None if partes[0] == "api" else self._error(404, "No existe.")
            if partes[1:] == ["obras"]:
                return self._json({"obras": O.listar(), "version": __version__, "raiz": str(O.RAIZ)})
            if len(partes) == 3 and partes[1] == "obras":
                o = O.cargar(partes[2])
                o["reglas"]["zonas"] = O.zonas_de(o)
                return self._json(o)
            if len(partes) == 5 and partes[1] == "obras" and partes[3] == "seg":
                return self._enviar(200, O.segmentos(partes[2], partes[4]), "application/octet-stream")
            return self._error(404, "No existe.")
        except FileNotFoundError:
            return self._error(404, "No existe.")
        except (ValueError, KeyError) as e:
            return self._error(400, str(e))
        except Exception:
            traceback.print_exc()
            return self._error(500, "Error interno: quedó anotado en registro.txt (carpeta Cuantificador SQ).")

    def do_POST(self):
        if not self._api_ok():
            return None
        u = urlparse(self.path)
        q = parse_qs(u.query)
        partes = [unquote(p) for p in u.path.strip("/").split("/") if p]
        try:
            if partes == ["api", "obras"]:
                d = json.loads(self._cuerpo() or b"{}")
                return self._json(O.crear(d.get("nombre", ""), d.get("proyecto", ""), d.get("prefijo", "")))
            if len(partes) == 4 and partes[:2] == ["api", "obras"] and partes[3] == "planos":
                datos = self._cuerpo(MAX_DXF)
                return self._json(O.agregar_plano(partes[2], q.get("nombre", ["plano.dxf"])[0], datos))
            if len(partes) == 4 and partes[:2] == ["api", "obras"] and partes[3] == "partes":
                datos = self._cuerpo(O.PARTE_MAX)
                return self._json(O.recibir_parte(partes[2], q.get("nombre", ["plano.dxf"])[0],
                                                  int(q.get("parte", ["-1"])[0]), int(q.get("total", ["0"])[0]), datos))
            if len(partes) == 4 and partes[:2] == ["api", "obras"] and partes[3] == "areas":
                d = json.loads(self._cuerpo())
                return self._json(O.nueva_area(partes[2], d["plano"], d["pts"], d.get("planta", ""), d.get("sistema", "")))
            if len(partes) == 5 and partes[:2] == ["api", "obras"] and partes[3] == "areas":
                return self._json(O.actualizar_area(partes[2], partes[4], json.loads(self._cuerpo())))
            if len(partes) == 6 and partes[:2] == ["api", "obras"] and partes[3] == "planos" and partes[5] == "quitar":
                return self._json(O.quitar_plano(partes[2], partes[4]))
            if len(partes) == 4 and partes[:2] == ["api", "obras"] and partes[3] == "version":
                d = json.loads(self._cuerpo())
                return self._json(O.comparar_version(partes[2], str(d.get("viejo", "")), str(d.get("nuevo", ""))))
            if len(partes) == 4 and partes[:2] == ["api", "obras"] and partes[3] == "zonas":
                d = json.loads(self._cuerpo())
                return self._json(O.guardar_zonas(partes[2], d.get("zonas"), bool(d.get("predeterminar"))))
            if len(partes) == 4 and partes[:2] == ["api", "obras"] and partes[3] == "copiar":
                d = json.loads(self._cuerpo())
                return self._json(O.copiar_a_plantas(partes[2], [str(i) for i in d.get("ids", [])][:2000]))
            if len(partes) == 6 and partes[:2] == ["api", "obras"] and partes[3] == "areas" and partes[5] == "borrar":
                return self._json(O.borrar_area(partes[2], partes[4]))
            if len(partes) == 4 and partes[:2] == ["api", "obras"] and partes[3] == "datos":
                d = json.loads(self._cuerpo())
                o = O.cargar(partes[2])
                for k in ("proyecto", "folio", "elaboro"):
                    if k in d:
                        o[k] = str(d[k])[:120]
                O.guardar(o)
                return self._json({"ok": True})
            if len(partes) == 4 and partes[:2] == ["api", "obras"] and partes[3] == "exportar":
                return self._json(O.exportar_todo(partes[2], en_fondo=True))
            if len(partes) == 4 and partes[:2] == ["api", "obras"] and partes[3] == "abrir-carpeta":
                c = O.carpeta(partes[2]) / "exportaciones"
                if sys.platform == "win32":
                    os.startfile(str(c))  # noqa: S606 (abre el Explorador en la carpeta de la obra)
                return self._json({"carpeta": str(c)})
            return self._error(404, "No existe.")
        except FileNotFoundError:
            return self._error(404, "No existe esa obra.")
        except KeyError as e:
            return self._error(404, f"No existe: {e}")
        except ValueError as e:
            return self._error(400, str(e))
        except Exception:
            traceback.print_exc()
            return self._error(500, "Error interno: quedó anotado en registro.txt (carpeta Cuantificador SQ).")


def _registro() -> None:
    """Con pythonw (sin ventana negra) no hay consola: lo que se imprima va a un registro junto a las obras."""
    if sys.stdout is None or sys.stderr is None:
        f = open(O.RAIZ.parent / "registro.txt", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stderr = f
        print(f"\n--- {__import__('time').strftime('%Y-%m-%d %H:%M')} ---")


def main() -> None:
    from . import ventana

    O.RAIZ.mkdir(parents=True, exist_ok=True)
    _registro()
    perfil = O.RAIZ.parent / ".ventana"
    almacen = O.RAIZ.parent / ".ventana-nativa"
    icono = Path(__file__).resolve().parent / "web" / "icono.ico"
    sin_ventana = os.environ.get("CUANTIFICADOR_SIN_NAVEGADOR") == "1"
    srv = None
    for puerto in range(PUERTO, PUERTO + 10):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", puerto), Manejador)
            break
        except OSError:
            # ¿Ya está abierta la herramienta en ese puerto? Entonces solo se abre otra ventana.
            try:
                import urllib.request

                with urllib.request.urlopen(f"http://127.0.0.1:{puerto}/", timeout=2) as r:
                    if b"Cuantificador SQ" in r.read(4000):
                        print("La herramienta ya estaba abierta; se abre su ventana.")
                        if not sin_ventana and not ventana.nativa(f"http://127.0.0.1:{puerto}/", almacen, icono):
                            ventana.abrir(f"http://127.0.0.1:{puerto}/", perfil)
                        return
            except Exception:  # noqa: BLE001
                pass
    if srv is None:
        ventana.aviso("No se encontró un puerto libre (8765-8774). Cierra otras ventanas del Cuantificador y vuelve a abrirlo.")
        return
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"Cuantificador SQ {__version__} listo en {url}")
    print(f"Obras en: {O.RAIZ}")
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    try:
        if sin_ventana:
            hilo.join()
        elif ventana.nativa(url, almacen, icono):
            pass  # la ventana nativa ya se cerró
        else:
            proceso = ventana.abrir(url, perfil)
            if proceso is not None:
                proceso.wait()  # al cerrar la ventana de Edge se apaga el programa
            else:
                print("Para cerrar la herramienta, cierra esta ventana.")
                hilo.join()
    except KeyboardInterrupt:
        pass
    srv.shutdown()
    print("Cuantificador cerrado.")


if __name__ == "__main__":
    main()
