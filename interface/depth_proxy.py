#!/usr/bin/env python3
"""Relais local de la caméra de profondeur pour l'interface.

La sandbox n'envoie pas d'en-tête CORS : la page peut afficher ses images dans
une balise <img>, mais pas lire les octets du PNG 16 bits de /image/top/depth.
Ce relais récupère ce PNG et le renvoie tel quel, avec les en-têtes CORS.
L'interface le décode ensuite elle-même (interface/png16.js).

    python3 interface/depth_proxy.py                 # adresse lue dans config.local.js
    python3 interface/depth_proxy.py --sandbox http://hote:port --port 8790

Bibliothèque standard uniquement. Écoute sur 127.0.0.1 seulement.
"""

import argparse
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

ROUTE = "/image/top/depth"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
CONFIG = Path(__file__).with_name("config.local.js")
DEFAULT_PORT = 8790
TIMEOUT_S = 5


def sandbox_from_config(path: Path = CONFIG) -> str:
    """Adresse window.SANDBOX_API_URL de config.local.js, ou chaîne vide."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    match = re.search(r"SANDBOX_API_URL\s*=\s*[\"']([^\"']+)[\"']", text)
    return match.group(1) if match else ""


class DepthProxy(BaseHTTPRequestHandler):
    server_version = "DepthProxy"

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET")
        self.send_header("Access-Control-Allow-Headers", "*")
        # Page publique (GitHub Pages) vers 127.0.0.1 : Chrome le demande.
        self.send_header("Access-Control-Allow-Private-Network", "true")

    def _reply(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self.log_error("%s", message)
        self._reply(status, message.encode("utf-8"), "text/plain; charset=utf-8")

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        if self.path.split("?", 1)[0] != ROUTE:
            self._error(404, f"route inconnue : seule {ROUTE} est relayée")
            return
        try:
            with urlopen(self.server.sandbox + ROUTE, timeout=TIMEOUT_S) as response:
                body = response.read()
        except HTTPError as error:
            self._error(502, f"sandbox : HTTP {error.code}")
            return
        except (URLError, OSError) as error:
            self._error(502, f"sandbox injoignable : {error}")
            return
        if not body.startswith(PNG_SIGNATURE):
            self._error(502, f"réponse de la sandbox non PNG ({len(body)} octets)")
            return
        self._reply(200, body, "image/png")

    def log_message(self, format: str, *args) -> None:
        # Pas de ligne par image (plusieurs par seconde) : erreurs seulement.
        pass

    def log_error(self, format: str, *args) -> None:
        sys.stderr.write("[depth_proxy] " + (format % args) + "\n")


def make_server(sandbox: str, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), DepthProxy)
    server.sandbox = sandbox.rstrip("/")
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sandbox", help="adresse de la sandbox (défaut : config.local.js, puis $SANDBOX_API_URL)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()

    sandbox = (args.sandbox or sandbox_from_config() or os.environ.get("SANDBOX_API_URL", "")).strip()
    if not sandbox:
        parser.error("adresse de la sandbox introuvable : --sandbox, config.local.js ou $SANDBOX_API_URL")

    try:
        server = make_server(sandbox, args.port)
    except OSError as error:
        sys.exit(f"Port {args.port} indisponible ({error.strerror}) : essayer --port, "
                 f"et le reporter dans window.DEPTH_PROXY_URL ou ?depth_proxy=")
    print(f"Relais profondeur : http://127.0.0.1:{args.port}{ROUTE} (Ctrl+C pour arrêter)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
