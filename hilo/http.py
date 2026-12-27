"""Cliente HTTP mínimo. Los tests lo sustituyen por uno falso."""

import ipaddress
import json
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

from . import __version__
from .model import SourceError

MAX_BYTES = 5_000_000


@dataclass
class Response:
    status: int
    text: str = ""

    def json(self):
        return json.loads(self.text)

    def check(self):
        """Lanza SourceError si la respuesta no es un 200."""
        if self.status != 200:
            reason = f"HTTP {self.status}" if self.status else f"sin respuesta ({self.text})"
            raise SourceError(reason)


def is_public(url):
    """False si la URL apunta a este equipo o a una red privada."""
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        found = socket.getaddrinfo(parts.hostname, None)
        return all(ipaddress.ip_address(f[4][0].split("%")[0]).is_global for f in found)
    except (OSError, ValueError):
        return False


def read_text(response, max_bytes, seconds):
    """Lee con un límite de tamaño y de tiempo total.

    El timeout de urllib solo cuenta el silencio: una web que envíe un byte cada
    pocos segundos bloquearía la búsqueda sin este límite.
    """
    deadline = time.monotonic() + seconds
    data = bytearray()
    while len(data) < max_bytes:
        chunk = response.read1(min(65536, max_bytes - len(data)))
        if not chunk:
            break
        data += chunk
        if time.monotonic() > deadline:
            raise TimeoutError
    return data.decode("utf-8", "replace")


class PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_public(newurl):
            raise urllib.error.URLError("redirección a una dirección no pública")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Client:
    def __init__(self, timeout=12):
        self.timeout = timeout
        self.open = urllib.request.build_opener().open
        self.open_public = urllib.request.build_opener(PublicRedirects).open

    def get(self, url, headers=None, secret_headers=None, public_only=False,
            max_bytes=MAX_BYTES):
        """status 0 significa que no hubo respuesta (red caída, tiempo agotado...).

        public_only se usa con URLs que ha escrito un tercero (webs de perfiles).
        """
        if not url.startswith(("https://", "http://")):
            return Response(0, "esquema de URL no permitido")
        if public_only and not is_public(url):
            return Response(0, "dirección no pública o inexistente")
        response = self._request(url, headers, secret_headers, public_only, max_bytes)
        if response.status == 429 and not public_only:
            time.sleep(3)  # Un solo reintento; si sigue saturada, se informa.
            response = self._request(url, headers, secret_headers, public_only, max_bytes)
        return response

    def _request(self, url, headers, secret_headers, public_only, max_bytes):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": f"hilo-osint/{__version__}", **(headers or {})}
            )
            # Las claves no se reenvían si el servidor redirige a otro sitio.
            for key, value in (secret_headers or {}).items():
                req.add_unredirected_header(key, value)
            opener = self.open_public if public_only else self.open
            with opener(req, timeout=self.timeout) as r:
                return Response(r.status, read_text(r, max_bytes, self.timeout * 3))
        except urllib.error.HTTPError as e:
            try:
                body = read_text(e, max_bytes, self.timeout)
            except Exception:
                body = ""
            return Response(e.code, body)
        except Exception as e:
            return Response(0, type(e).__name__)
