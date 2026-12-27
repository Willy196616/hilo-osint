"""Búsqueda por nombre de persona y fichas que se consultan por identificador.

Un nombre no identifica a nadie: cada resultado es un candidato independiente y
solo se une a otras cuentas si hay pruebas (ver correlate.py).
"""

from html.parser import HTMLParser
from urllib.parse import quote

from .correlate import name_words
from .model import Account, Claim, SourceError
from .sources import Registry, claim_from_url, day, fetch, gravatar_hash, mediawiki, split_links

MAX_CANDIDATES = 5
BY_NAME = Registry()
BY_ID = Registry()


def same_person_name(wanted, *candidates):
    """Las palabras buscadas aparecen en ese orden en alguno de los nombres.

    El orden importa: «Ruiz Gil» y «Gil Ruiz» son familias
    distintas. «Apellidos, Nombre» se interpreta como «Nombre Apellidos».
    """
    for candidate in candidates:
        family, comma, given = (candidate or "").partition(",")
        rest = iter(name_words(f"{given} {family}" if comma else family))
        if all(word in rest for word in name_words(wanted)):
            return True
    return False


# --- Por identificador ----------------------------------------------------


@BY_ID("orcid")
def orcid(client, ident):
    d = fetch(
        client, f"https://pub.orcid.org/v3.0/{quote(ident)}/person",
        headers={"Accept": "application/json"},
    )
    if not d:
        return None
    n = d.get("name") or {}
    given = (n.get("given-names") or {}).get("value") or ""
    family = (n.get("family-name") or {}).get("value") or ""
    urls = [
        (u.get("url") or {}).get("value")
        for u in (d.get("researcher-urls") or {}).get("researcher-url") or []
    ]
    claims, sites = split_links(urls)
    return Account(
        "orcid", ident, f"https://orcid.org/{ident}", f"{given} {family}",
        (d.get("biography") or {}).get("content"), websites=sites,
        emails=[e.get("email") for e in (d.get("emails") or {}).get("email") or []],
        claims=claims,
    )


# Propiedad de Wikidata -> plataforma. Solo cuentas públicas: ni familia, ni
# fecha de nacimiento, ni domicilio.
WIKIDATA = {
    "P2037": "github", "P2002": "twitter", "P496": "orcid", "P12361": "bluesky",
    "P2003": "instagram", "P6634": "linkedin", "P2013": "facebook", "P5797": "twitch",
    "P7085": "tiktok", "P3789": "telegram", "P4033": "mastodon",
    "P4012": "semanticscholar", "P648": "openlibrary-autor", "P10283": "openalex",
}


@BY_ID("wikidata")
def wikidata(client, ident):
    d = mediawiki(
        client,
        f"https://www.wikidata.org/w/api.php?action=wbgetentities&ids={quote(ident)}"
        "&props=labels%7Cdescriptions%7Cclaims&languages=es%7Cen&format=json",
    )
    d = ((d or {}).get("entities") or {}).get(ident) or {}

    def values(prop):
        found = [
            ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            for c in (d.get("claims") or {}).get(prop) or []
            if c.get("rank") != "deprecated"
        ]
        return [v for v in found if v]

    if "Q5" not in [v.get("id") for v in values("P31") if isinstance(v, dict)]:
        return None  # No es una persona.
    claims = []
    for prop, platform in WIKIDATA.items():
        for value in values(prop):
            if platform == "mastodon":
                if not value.endswith("@mastodon.social"):
                    continue
                value = value.split("@")[0]
            value = value.removesuffix(".bsky.social") if platform == "bluesky" else value
            claims.append(Claim(platform, value, reason="Wikidata le atribuye la cuenta"))

    def label(key):
        texts = d.get(key) or {}
        return (texts.get("es") or texts.get("en") or {}).get("value")

    return Account(
        "wikidata", ident, f"https://www.wikidata.org/wiki/{ident}", label("labels"),
        label("descriptions"), websites=values("P856"), claims=claims,
    )


@BY_ID("stackoverflow")
def stackoverflow(client, ident):
    d = fetch(client, f"https://api.stackexchange.com/2.3/users/{quote(ident)}?site=stackoverflow")
    items = (d or {}).get("items")
    return stack_account(items[0]) if items else None


def stack_account(d):
    claims, sites = split_links([d.get("website_url")])
    return Account(
        "stackoverflow", str(d["user_id"]), d["link"], d.get("display_name"),
        created=day(d.get("creation_date")), websites=sites,
        email_hashes=gravatar_hash(d.get("profile_image")), claims=claims,
    )


class RelMe(HTMLParser):
    """Enlaces rel="me": la forma estándar de decir «este perfil es mío»."""

    def __init__(self):
        super().__init__()
        self.links, self.title, self.in_title = [], "", False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.in_title = tag == "title"
        if tag in ("a", "link") and "me" in (a.get("rel") or "").lower().split():
            self.links.append(a.get("href") or "")

    def handle_endtag(self, tag):
        self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data


@BY_ID("web")
def web(client, ident):
    """Web personal declarada en un perfil. Solo se lee esa página."""
    r = client.get("https://" + ident, public_only=True)
    if r.status in (404, 410):
        return None
    r.check()
    parser = RelMe()
    parser.feed(r.text)
    claims = [c for c in map(claim_from_url, parser.links) if c]
    emails = [u[7:].split("?")[0] for u in parser.links if u.lower().startswith("mailto:")]
    if not claims and not emails:
        return None
    return Account(
        "web", ident, "https://" + ident, bio=parser.title, emails=emails, claims=claims
    )


# --- Por nombre: devuelven Accounts o Claims (que el motor consulta después) ----


@BY_NAME("orcid")
def orcid_search(client, name):
    query = quote(f'given-and-family-names:"{name}"')
    d = fetch(
        client, f"https://pub.orcid.org/v3.0/expanded-search/?q={query}&rows=20",
        headers={"Accept": "application/json"},
    )
    return [
        Claim("orcid", p["orcid-id"])
        for p in (d or {}).get("expanded-result") or []
        if same_person_name(
            name, f"{p.get('given-names')} {p.get('family-names')}", *(p.get("other-name") or [])
        )
    ]


@BY_NAME("wikidata")
def wikidata_search(client, name):
    d = mediawiki(
        client,
        "https://www.wikidata.org/w/api.php?action=wbsearchentities&language=es&uselang=es"
        f"&type=item&limit=10&format=json&search={quote(name)}",
    )
    if "search" not in d:
        raise SourceError("respuesta no válida")
    return [
        Claim("wikidata", x["id"]) for x in d["search"]
        if same_person_name(name, x.get("label"), (x.get("match") or {}).get("text"))
    ]


@BY_NAME("github")
def github_search(client, name):
    query = quote(f'fullname:"{name}" type:user')
    d = fetch(client, f"https://api.github.com/search/users?q={query}&per_page={MAX_CANDIDATES}")
    return [Claim("github", x["login"]) for x in (d or {}).get("items") or []]


@BY_NAME("openalex")
def openalex_search(client, name):
    d = fetch(
        client, f"https://api.openalex.org/authors?search={quote(name)}&per-page=10"
        "&select=id,display_name,orcid,last_known_institutions,works_count",
    )
    out = []
    for a in (d or {}).get("results") or []:
        if not same_person_name(name, a.get("display_name")):
            continue
        places = [i.get("display_name") or "" for i in a.get("last_known_institutions") or []]
        ident = a["id"].rsplit("/", 1)[-1]
        out.append(Account(
            "openalex", ident, a["id"], a["display_name"],
            f"{a.get('works_count') or 0} publicaciones. {', '.join(places)}",
            claims=[Claim("orcid", a["orcid"].rsplit("/", 1)[-1],
                          reason="OpenAlex le atribuye el ORCID")] if a.get("orcid") else [],
        ))
    return out


@BY_NAME("semanticscholar")
def semantic_search(client, name):
    d = fetch(
        client, f"https://api.semanticscholar.org/graph/v1/author/search?query={quote(name)}"
        "&limit=10&fields=name,affiliations,url,homepage,paperCount",
    )
    return [
        Account(
            "semanticscholar", a["authorId"], a["url"], a["name"],
            f"{a.get('paperCount') or 0} publicaciones. {', '.join(a.get('affiliations') or [])}",
            websites=[a.get("homepage")],
        )
        for a in (d or {}).get("data") or [] if same_person_name(name, a["name"])
    ]


@BY_NAME("openlibrary")
def openlibrary_search(client, name):
    d = fetch(client, f"https://openlibrary.org/search/authors.json?limit=10&q={quote(name)}")
    return [
        Account(
            "openlibrary-autor", a["key"], f"https://openlibrary.org/authors/{a['key']}",
            a["name"], f"{a.get('work_count') or 0} obras. {a.get('top_work') or ''}",
        )
        for a in (d or {}).get("docs") or [] if same_person_name(name, a["name"])
    ]


@BY_NAME("stackoverflow")
def stackoverflow_search(client, name):
    d = fetch(
        client, "https://api.stackexchange.com/2.3/users?site=stackoverflow&pagesize=10"
        f"&order=desc&sort=reputation&inname={quote(name)}",
    )
    return [
        stack_account(x) for x in (d or {}).get("items") or []
        if same_person_name(name, x.get("display_name"))
    ]
