"""Utilidades comunes de las fuentes."""

import os
import re
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit

from .model import Claim, SourceError

USERNAME = re.compile(r"[A-Za-z0-9_.\-]{1,64}")


class Registry(dict):
    """Fuentes por nombre. Se añaden con el decorador @REGISTRO("nombre")."""

    def __call__(self, name):
        def register(func):
            self[name] = func
            return func

        return register


PROFILE_URLS = [
    ("github", r"github\.com/([\w-]+)"),
    ("gitlab", r"gitlab\.com/([\w.-]+)"),
    ("codeberg", r"codeberg\.org/([\w.-]+)"),
    ("keybase", r"keybase\.io/(\w+)"),
    ("devto", r"dev\.to/(\w+)"),
    ("lichess", r"lichess\.org/@/([\w-]+)"),
    ("chesscom", r"chess\.com/member/([\w-]+)"),
    ("bluesky", r"bsky\.app/profile/([\w.-]+)"),
    ("mastodon", r"mastodon\.social/@(\w+)"),
    ("dockerhub", r"hub\.docker\.com/u/(\w+)"),
    ("gravatar", r"gravatar\.com/(\w+)"),
    ("telegram", r"t\.me/(\w+)"),
    ("twitter", r"(?:twitter|x)\.com/(\w+)"),
    ("reddit", r"reddit\.com/u(?:ser)?/([\w-]+)"),
    ("instagram", r"instagram\.com/([\w.]+)"),
    ("linkedin", r"linkedin\.com/in/([^/]+)"),
    ("facebook", r"facebook\.com/([\w.]+)"),
    ("youtube", r"youtube\.com/@([\w.-]+)"),
    ("twitch", r"twitch\.tv/(\w+)"),
    ("tiktok", r"tiktok\.com/@([\w.]+)"),
    ("orcid", r"orcid\.org/(\d{4}-\d{4}-\d{4}-\d{3}[\dX])"),
    ("wikidata", r"wikidata\.org/wiki/(Q\d+)"),
    ("stackoverflow", r"stackoverflow\.com/users/(\d+)(?:/[^/]*)?"),
    ("huggingface", r"huggingface\.co/([\w.-]+)"),
    ("npm", r"npmjs\.com/~([\w.-]+)"),
    ("crates", r"crates\.io/users/([\w-]+)"),
    ("rubygems", r"rubygems\.org/profiles/([\w-]+)"),
    ("launchpad", r"launchpad\.net/~([\w.+-]+)"),
    ("medium", r"medium\.com/@([\w.-]+)"),
    ("soundcloud", r"soundcloud\.com/([\w-]+)"),
    ("patreon", r"patreon\.com/([\w-]+)"),
    ("steam", r"steamcommunity\.com/id/([\w-]+)"),
    ("wordpress", r"profiles\.wordpress\.org/([\w-]+)"),
    ("hackerone", r"hackerone\.com/([\w-]+)"),
    ("lobsters", r"lobste\.rs/[~u]/?([\w-]+)"),
    ("codeforces", r"codeforces\.com/profile/([\w.-]+)"),
    ("disqus", r"disqus\.com/by/([\w-]+)"),
    ("gitea", r"gitea\.com/([\w.-]+)"),
]


def claim_from_url(url, verified=False):
    """Convierte la URL de un perfil conocido en un Claim; si no lo es, None."""
    try:
        parts = urlsplit((url or "").strip())
        host = (parts.hostname or "").removeprefix("www.")
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    if host == "news.ycombinator.com":
        match = re.fullmatch(r"id=([\w-]+)", parts.query)
        if parts.path == "/user" and match:
            return Claim("hackernews", match[1], url, verified)
        return None
    target = host + unquote(parts.path).rstrip("/")
    for platform, pattern in PROFILE_URLS:
        match = re.fullmatch(pattern, target, re.I)
        if match:
            return Claim(platform, bsky_short(platform, match[1]), url, verified)
    return None


def bsky_short(platform, username):
    return username.removesuffix(".bsky.social") if platform == "bluesky" else username


def split_links(urls):
    """Separa enlaces en (cuentas declaradas, webs propias)."""
    claims, sites = [], []
    for url in filter(None, urls):
        claim = claim_from_url(url)
        if claim:
            claims.append(claim)
        else:
            sites.append(url)
    return claims, sites


def gravatar_hash(url):
    """Hash del email incluido en una URL de Gravatar (MD5 o SHA-256)."""
    match = re.search(
        r"gravatar\.com/avatar/([0-9a-f]{64}|[0-9a-f]{32})(?![0-9a-f])", url or ""
    )
    return [match[1]] if match else []


def day(epoch, millis=False):
    if not epoch:
        return ""
    seconds = epoch / 1000 if millis else epoch
    return datetime.fromtimestamp(seconds, timezone.utc).date().isoformat()


def fetch(client, url, missing=(404,), **kwargs):
    """JSON de la respuesta, None si no existe, SourceError en cualquier otro caso."""
    r = client.get(url, **kwargs)
    if r.status in missing:
        return None
    if r.status in (403, 429) and url.startswith("https://api.github.com/"):
        raise SourceError("límite de consultas de GitHub; espera o define GITHUB_TOKEN")
    r.check()
    try:
        return r.json()
    except ValueError:
        raise SourceError("respuesta no válida") from None


def mediawiki(client, url):
    """Wikimedia responde 200 también cuando falla: el error va dentro del JSON."""
    d = fetch(client, url, missing=())
    error = d.get("error") or {}
    if error.get("code") == "no-such-entity":
        return {}
    if error:
        raise SourceError(f"error de Wikimedia ({error.get('code')})")
    return d


def github_auth():
    token = os.environ.get("GITHUB_TOKEN")
    return {"Authorization": f"Bearer {token}"} if token else None
