"""Barrido amplio con las listas de WhatsMyName (CC BY-SA 4.0) y Maigret (MIT).

Solo demuestra que el nombre está ocupado en cada web, no de quién es.
"""

import json
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import quote, urlsplit

from .model import SourceError

FOLDER = Path.home() / ".hilo"
LISTS = {
    "wmn-data.json":
        "https://raw.githubusercontent.com/WebBreacher/WhatsMyName/main/wmn-data.json",
    "maigret-data.json":
        "https://raw.githubusercontent.com/soxoj/maigret/main/maigret/resources/data.json",
}
# Tener cuenta aquí puede revelar datos especialmente protegidos.
EXCLUDED = {
    "xx nsfw xx", "porn", "erotic", "webcam", "dating", "political", "politics", "health",
    "medicine", "psychology", "religion", "lgbt",
}
EXCLUDED_NAMES = re.compile(
    r"^(scratch|roblox|hudsonrock)|porn|xxx|xvideo|xhamster|sex|escort|onlyfans|fansly"
    r"|chaturbate|hentai|nsfw|fetish|nude|erotic|dating|tinder|grindr|swinger|camgirl",
    re.I,
)
UNRANKED = 10**9


@dataclass
class Site:
    name: str
    probe: str
    pretty: str
    headers: dict = field(default_factory=dict)
    rank: int = UNRANKED
    tags: tuple = ()
    regex: str = ""
    strip: str = ""
    known: str = ""  # Una cuenta que sí existe, para comprobar los «no».
    # WhatsMyName: (código, texto) si existe y (código, texto) si no.
    exists: tuple = ()
    missing: tuple = ()
    # Maigret: textos de un perfil real y de uno inexistente. None = decide el código.
    present: tuple = None
    absent: tuple = ()
    errors: tuple = ()

    @property
    def host(self):
        return (urlsplit(self.pretty.replace("{u}", "u")).hostname or "").removeprefix("www.")

    def verdict(self, r):
        """True si existe, False si no, None si no está claro."""
        if self.exists:
            return self._whatsmyname(r)
        if any(text in r.text for text in self.errors):
            return None
        if r.status in (404, 410):
            return False
        if r.status != 200:
            return None
        if self.present is None:
            return True
        if any(text in r.text for text in self.absent):
            return False
        if self.present:
            if any(text in r.text for text in self.present):
                return True
            return None if self.absent else False
        return True

    def _whatsmyname(self, r):
        if r.status == self.exists[0] and self.exists[1] in r.text:
            return True
        if r.status in (404, 410):
            return False
        if r.status == self.missing[0] and (
            self.missing[0] != self.exists[0] or self.missing[1] in r.text
        ):
            return False
        # Redirige cuando no existe, y aquí ya se ha seguido la redirección.
        if r.status == 200 and 300 <= self.missing[0] < 400:
            return False
        return None


def allowed(name, tags, url=""):
    return not (
        EXCLUDED & {t.lower() for t in tags}
        or EXCLUDED_NAMES.search(name)
        or EXCLUDED_NAMES.search(urlsplit(url).hostname or "")
    )


def parse_whatsmyname(text):
    out = []
    for s in json.loads(text)["sites"]:
        if not s.get("valid", True) or s.get("post_body"):
            continue
        if not allowed(s["name"], [s.get("cat", "")], s["uri_check"]):
            continue
        probe = s["uri_check"].replace("{account}", "{u}")
        pretty = (s.get("uri_pretty") or s["uri_check"]).replace("{account}", "{u}")
        out.append(Site(
            s["name"], probe, pretty, s.get("headers") or {},
            known=(s.get("known") or [""])[0], strip=s.get("strip_bad_char", ""),
            exists=(s["e_code"], s["e_string"]), missing=(s["m_code"], s.get("m_string", "")),
        ))
    return out


def fill(url, site):
    """Completa las plantillas de dirección de Maigret."""
    return (
        url.replace("{urlMain}", (site.get("urlMain") or "").rstrip("/"))
        .replace("{urlSubpath}", site.get("urlSubpath") or "")
        .replace("{username}", "{u}")
    )


def parse_maigret(text):
    data = json.loads(text)
    out = []
    for name, own in data["sites"].items():
        engine = (data["engines"].get(own.get("engine")) or {}).get("site") or {}
        s = {**engine, **own}
        for key in ("absenceStrs", "presenseStrs"):
            s[key] = (own.get(key) or []) + (engine.get(key) or [])
        headers = s.get("headers") or {}
        if (
            s.get("disabled") or s.get("protection") or s.get("similarSearch")
            or s.get("requestMethod", "GET").upper() != "GET" or "url" not in s
            or s.get("checkType") not in ("message", "status_code")
            # Nada de credenciales prestadas.
            or {"authorization", "cookie", "x-guest-token"} & {h.lower() for h in headers}
            or not allowed(name, s.get("tags") or [], s.get("urlMain") or s["url"])
        ):
            continue

        by_text = s["checkType"] == "message"
        out.append(Site(
            name, fill(s.get("urlProbe") or s["url"], s), fill(s["url"], s), headers,
            rank=s.get("alexaRank") or UNRANKED, tags=tuple(s.get("tags") or ()),
            regex=s.get("regexCheck") or "", known=s.get("usernameClaimed") or "",
            present=tuple(s["presenseStrs"]) if by_text else None,
            absent=tuple(s["absenceStrs"]), errors=tuple(s.get("errors") or ()),
        ))
    return out


def choose(whatsmyname, maigret, everything=False):
    """Webs que se consultan. Sin everything: las conocidas y las españolas."""
    if not everything:
        maigret = [s for s in maigret if s.rank != UNRANKED or "es" in s.tags]
    ranks = {}
    for s in maigret:
        ranks[s.host] = min(s.rank, ranks.get(s.host, UNRANKED))
    for s in whatsmyname:
        s.rank = ranks.get(s.host, UNRANKED)
    return sorted(whatsmyname + maigret, key=lambda s: s.rank)


def load(everything=False):
    texts = [(FOLDER / name).read_text(encoding="utf-8") for name in LISTS]
    return choose(parse_whatsmyname(texts[0]), parse_maigret(texts[1]), everything)


def ready():
    return all((FOLDER / name).exists() for name in LISTS)


def download(client):
    """Las dos listas, comprobadas, como {fichero: texto}."""
    out = {}
    for name, url in LISTS.items():
        r = client.get(url, max_bytes=50_000_000)
        if r.status != 200:
            raise SourceError(f"{name}: HTTP {r.status}")
        out[name] = r.text
    parse_whatsmyname(out["wmn-data.json"])
    parse_maigret(out["maigret-data.json"])
    return out


def update(client):
    texts = download(client)
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        # Se escribe aparte y se cambia de golpe: nunca queda una lista a medias.
        partial = FOLDER / (name + ".tmp")
        partial.write_text(text, encoding="utf-8")
        partial.replace(FOLDER / name)
    return len(load()), len(load(everything=True))


def check(client, site, user):
    if site.regex and not re.search(site.regex, user):
        return False
    name = "".join(c for c in user if c not in site.strip)
    r = client.get(
        site.probe.replace("{u}", quote(name)), headers=site.headers,
        public_only=True, max_bytes=2_000_000,
    )
    if site.present:
        texts = tuple(t.replace("{username}", name) for t in site.present)
        site = replace(site, present=texts)
    return site.verdict(r)


def sweep(client, sites, user, workers=120):
    """{"found", "absent", "unclear"}: listas de {site, url}, de más a menos conocida.

    Cada acierto se repite con un nombre inventado y cada «no» con una cuenta que
    sí existe. Si la web falla esa prueba, pasa a «sin respuesta clara».
    """
    fake = "zq" + secrets.token_hex(5)  # Nombre que no existe en ninguna parte.

    def safe(site, name):
        try:
            return check(client, site, name)
        except Exception:  # Una entrada mal formada no detiene el barrido.
            return None

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(lambda s: safe(s, user), sites))
        hits = [i for i, ok in enumerate(results) if ok]
        control = pool.map(lambda i: safe(sites[i], fake), hits)
        for i, ok in zip(hits, control, strict=True):
            if ok is not False:
                results[i] = None
        misses = [i for i, ok in enumerate(results) if ok is False]
        control = pool.map(
            lambda i: bool(sites[i].known) and safe(sites[i], sites[i].known), misses
        )
        for i, ok in zip(misses, control, strict=True):
            if not ok:
                results[i] = None

    # Varias entradas pueden ser la misma web: manda el acierto y luego el «no».
    best = {}
    for site, ok in zip(sites, results, strict=True):
        order = {True: 0, False: 1, None: 2}[ok]
        if site.host not in best or order < best[site.host][0]:
            best[site.host] = (order, site)
    out = {"found": [], "absent": [], "unclear": []}
    for order, site in best.values():
        out[("found", "absent", "unclear")[order]].append(
            {"site": site.name, "url": site.pretty.replace("{u}", quote(user))}
        )
    return out
