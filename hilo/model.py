"""Datos que comparten todos los módulos."""

import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import urlsplit


class SourceError(Exception):
    """La fuente no ha dado una respuesta fiable. No equivale a «no existe»."""


def clean(value, limit=500):
    """Texto remoto seguro para la terminal: sin HTML ni caracteres de control."""
    text = re.sub(r"<[^>]*>", " ", str(value or ""))
    text = "".join(c if unicodedata.category(c)[0] != "C" else " " for c in text)
    return " ".join(text.split())[:limit]


def site_id(url):
    """Identificador de una web: dominio y ruta, sin esquema. Vacío si no es válida."""
    try:
        parts = urlsplit(url if "://" in url else "https://" + url)
        host = (parts.hostname or "").removeprefix("www.")
    except ValueError:
        return ""
    return host + parts.path.rstrip("/") if "." in host else ""


@dataclass(frozen=True)
class Claim:
    """Un perfil dice que otra cuenta es suya. verified: lo comprobó la plataforma."""

    platform: str
    username: str
    url: str = ""
    verified: bool = False
    reason: str = ""

    @property
    def key(self):
        return (self.platform, self.username.lower())


@dataclass
class Account:
    platform: str
    username: str
    url: str = ""
    name: str = ""
    bio: str = ""
    created: str = ""
    websites: list = field(default_factory=list)
    emails: list = field(default_factory=list)
    email_hashes: list = field(default_factory=list)
    claims: list = field(default_factory=list)
    found_by: str = ""
    note: str = ""

    def __post_init__(self):
        for attr in ("username", "url", "name", "bio", "created"):
            setattr(self, attr, clean(getattr(self, attr)))
        self.websites = list(dict.fromkeys(clean(w) for w in self.websites if w))
        # Sin repetidos; si una declaración está verificada, prevalece esa.
        unique = {}
        for claim in sorted(self.claims, key=lambda c: not c.verified):
            unique.setdefault(claim.key, claim)
        self.claims = list(unique.values())
        self.emails = [
            clean(e).lower() for e in self.emails if e and "noreply" not in e.lower()
        ]

    @property
    def key(self):
        return (self.platform, self.username.lower())

    @property
    def label(self):
        return f"{self.platform}:{self.username}"


@dataclass
class Evidence:
    a: tuple
    b: tuple
    level: str  # confirmada | probable | posible
    reason: str


@dataclass
class Report:
    seeds: list
    accounts: list = field(default_factory=list)
    evidence: list = field(default_factory=list)
    groups: list = field(default_factory=list)
    breaches: dict = field(default_factory=dict)
    username_only: list = field(default_factory=list)
    absent: list = field(default_factory=list)
    unclear: list = field(default_factory=list)
    manual: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    checked: int = 0
    generated: str = ""
