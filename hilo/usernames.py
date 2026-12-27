"""Fuentes por nombre de usuario.

Cada función devuelve un Account, None si la cuenta no existe, o lanza SourceError
si no se puede saber.
"""

import contextlib
import html
import json
import re
from datetime import datetime
from urllib.parse import quote

from .model import Account, Claim, SourceError
from .sources import (
    Registry,
    bsky_short,
    claim_from_url,
    day,
    fetch,
    github_auth,
    gravatar_hash,
    mediawiki,
    split_links,
)

BY_USERNAME = Registry()


def page(client, url, missing=(404,)):
    """HTML de una página, None si no existe."""
    r = client.get(url)
    if r.status in missing:
        return None
    r.check()
    return r.text


def og_title(text):
    match = re.search(r'<meta[^>]*property="og:title"[^>]*content="([^"]*)"', text)
    if not match:
        raise SourceError("la página no muestra el perfil")
    return html.unescape(match[1])


@BY_USERNAME("huggingface")
def huggingface(client, user):
    d = fetch(client, f"https://huggingface.co/api/users/{quote(user)}/overview")
    if not d:
        return None
    return Account(
        "huggingface", d["user"], f"https://huggingface.co/{d['user']}", d.get("fullname"),
        d.get("details"), (d.get("createdAt") or "")[:10],
    )


@BY_USERNAME("rubygems")
def rubygems(client, user):
    d = fetch(client, f"https://rubygems.org/api/v1/profiles/{quote(user)}.json")
    if not d:
        return None
    return Account("rubygems", d["handle"], f"https://rubygems.org/profiles/{d['handle']}")


@BY_USERNAME("crates")
def crates(client, user):
    d = fetch(client, f"https://crates.io/api/v1/users/{quote(user)}")
    if not d:
        return None
    d = d["user"]
    # En crates.io solo se entra con GitHub, así que la relación es segura.
    claim = claim_from_url(d.get("url"), verified=True)
    return Account(
        "crates", d["login"], f"https://crates.io/users/{d['login']}", d.get("name"),
        created=(d.get("created_at") or "")[:10], claims=[claim] if claim else [],
    )


@BY_USERNAME("npm")
def npm(client, user):
    """Solo detecta a quien ha publicado algún paquete."""
    d = fetch(
        client, f"https://registry.npmjs.org/-/v1/search?text=maintainer:{quote(user)}&size=1"
    )
    for item in (d or {}).get("objects") or []:
        for m in item["package"].get("maintainers") or []:
            if m.get("username", "").lower() == user.lower():
                return Account(
                    "npm", m["username"], f"https://www.npmjs.com/~{m['username']}",
                    emails=[m.get("email")],
                )
    return None


@BY_USERNAME("codeforces")
def codeforces(client, user):
    d = fetch(
        client, f"https://codeforces.com/api/user.info?handles={quote(user)}", missing=(400,)
    )
    if not d:
        return None
    d = d["result"][0]
    return Account(
        "codeforces", d["handle"], f"https://codeforces.com/profile/{d['handle']}",
        f"{d.get('firstName') or ''} {d.get('lastName') or ''}",
        d.get("organization"), day(d.get("registrationTimeSeconds")),
    )


@BY_USERNAME("launchpad")
def launchpad(client, user):
    d = fetch(client, f"https://api.launchpad.net/1.0/~{quote(user.lower())}")
    if not d or d.get("is_team"):
        return None
    return Account(
        "launchpad", d["name"], d["web_link"], d.get("display_name"), d.get("description"),
        (d.get("date_created") or "")[:10],
    )


@BY_USERNAME("speedrun")
def speedrun(client, user):
    d = fetch(client, f"https://www.speedrun.com/api/v1/users/{quote(user)}")
    if not d:
        return None
    d = d["data"]
    links = [(d.get(k) or {}).get("uri") for k in ("twitch", "youtube", "twitter")]
    return Account(
        "speedrun", d["names"]["international"], d["weblink"],
        created=(d.get("signup") or "")[:10], claims=split_links(links)[0],
    )


@BY_USERNAME("steam")
def steam(client, user):
    text = page(client, f"https://steamcommunity.com/id/{quote(user)}?xml=1")
    if text is None or "<error>" in text:
        return None
    if "<steamID64>" not in text:
        raise SourceError("respuesta no válida")

    def tag(name):
        match = re.search(rf"<{name}>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</{name}>", text, re.S)
        return html.unescape(match[1]) if match else ""

    return Account(
        "steam", user, f"https://steamcommunity.com/id/{user}",
        tag("realname") or tag("steamID"), tag("summary"),
    )


@BY_USERNAME("minecraft")
def minecraft(client, user):
    if not re.fullmatch(r"\w{2,16}", user):
        return None
    d = fetch(
        client, f"https://api.mojang.com/users/profiles/minecraft/{quote(user)}",
        missing=(204, 404),
    )
    return Account("minecraft", d["name"], f"https://namemc.com/profile/{d['id']}") if d else None


@BY_USERNAME("gitea")
def gitea(client, user):
    d = fetch(client, f"https://gitea.com/api/v1/users/{quote(user)}")
    if not d:
        return None
    claims, sites = split_links([d.get("website")])
    return Account(
        "gitea", d["login"], d["html_url"], d.get("full_name"), d.get("description"),
        (d.get("created") or "")[:10], sites, [d.get("email")], claims=claims,
    )


@BY_USERNAME("youtube")
def youtube(client, user):
    text = page(client, f"https://www.youtube.com/@{quote(user)}")
    if text is None:
        return None
    return Account("youtube", user, f"https://www.youtube.com/@{user}", og_title(text))


@BY_USERNAME("soundcloud")
def soundcloud(client, user):
    if "." in user:
        return None
    url = f"https://soundcloud.com/{quote(user.lower())}"
    d = fetch(client, f"https://soundcloud.com/oembed?format=json&url={url}")
    if not d:
        return None
    return Account("soundcloud", user.lower(), url, d.get("title"), d.get("description"))


@BY_USERNAME("medium")
def medium(client, user):
    text = page(client, f"https://medium.com/feed/@{quote(user)}")
    if text is None:
        return None
    match = re.search(r"Stories by (.*?) on Medium", text)
    if not match:
        raise SourceError("respuesta no válida")
    return Account("medium", user, f"https://medium.com/@{user}", html.unescape(match[1]))


@BY_USERNAME("wordpress")
def wordpress(client, user):
    text = page(client, f"https://profiles.wordpress.org/{quote(user.lower())}/")
    if text is None:
        return None
    person = {}
    for block in re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", text, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack += node
            elif isinstance(node, dict):
                if node.get("@type") == "Person" and "name" in node:
                    person = person or node
                stack += [v for v in node.values() if isinstance(v, (dict, list))]
    if not person:
        raise SourceError("respuesta no válida")
    claims, sites = split_links(person.get("sameAs") or [])
    return Account(
        "wordpress", user.lower(), f"https://profiles.wordpress.org/{user.lower()}/",
        html.unescape(person["name"]), websites=sites,
        email_hashes=gravatar_hash(person.get("image")), claims=claims,
    )


@BY_USERNAME("lobsters")
def lobsters(client, user):
    d = fetch(client, f"https://lobste.rs/~{quote(user)}.json")
    if not d:
        return None
    claims = [
        Claim(p, d[f"{p}_username"]) for p in ("github", "twitter") if d.get(f"{p}_username")
    ]
    return Account(
        "lobsters", d["username"], f"https://lobste.rs/~{d['username']}",
        bio=html.unescape(re.sub(r"<[^>]*>", " ", d.get("about") or "")),
        created=(d.get("created_at") or "")[:10], claims=claims,
    )


@BY_USERNAME("openlibrary")
def openlibrary(client, user):
    d = fetch(client, f"https://openlibrary.org/people/{quote(user)}.json")
    if not d or not d.get("displayname"):
        return None
    sites = d.get("website") or []
    claims, sites = split_links([sites] if isinstance(sites, str) else sites)
    return Account(
        "openlibrary", user, f"https://openlibrary.org/people/{user}", d["displayname"],
        created=((d.get("created") or {}).get("value") or "")[:10], websites=sites, claims=claims,
    )


@BY_USERNAME("archive")
def archive(client, user):
    d = (fetch(client, f"https://archive.org/metadata/@{quote(user)}") or {}).get("metadata")
    if not d:
        return None
    bio = d.get("description")
    return Account(
        "archive", user, f"https://archive.org/details/@{user}",
        bio=" ".join(bio) if isinstance(bio, list) else bio,
        created=(d.get("publicdate") or "")[:10],
    )


@BY_USERNAME("disqus")
def disqus(client, user):
    text = page(client, f"https://disqus.com/by/{quote(user)}/")
    if text is None:
        return None
    name = og_title(text).removeprefix("Disqus Profile - ")
    return Account("disqus", user, f"https://disqus.com/by/{user}/", name)


@BY_USERNAME("patreon")
def patreon(client, user):
    text = page(client, f"https://www.patreon.com/{quote(user)}")
    if text is None:
        return None
    return Account("patreon", user, f"https://www.patreon.com/{user}", og_title(text))


@BY_USERNAME("hackerone")
def hackerone(client, user):
    text = page(client, f"https://hackerone.com/{quote(user)}")
    if text is None:
        return None
    # Las empresas también tienen página; solo interesan las personas.
    if not og_title(text).startswith("HackerOne profile - "):
        return None
    return Account("hackerone", user, f"https://hackerone.com/{user}")


@BY_USERNAME("github")
def github(client, user):
    base = f"https://api.github.com/users/{quote(user)}"
    d = fetch(client, base, secret_headers=github_auth())
    if not d:
        return None
    links = [d.get("blog")]
    if links[0] and "://" not in links[0]:
        links[0] = "https://" + links[0]
    note = ""
    try:
        social = fetch(client, base + "/social_accounts", secret_headers=github_auth()) or []
        links += [s.get("url") for s in social]
    except SourceError:
        note = "No se pudieron consultar las redes que enlaza."
    claims, sites = split_links(links)
    if d.get("twitter_username"):
        claims.append(Claim("twitter", d["twitter_username"]))
    return Account(
        "github", d["login"], d["html_url"], d.get("name"), d.get("bio"),
        (d.get("created_at") or "")[:10], sites, [d.get("email")], claims=claims, note=note,
    )


@BY_USERNAME("gitlab")
def gitlab(client, user):
    data = fetch(client, f"https://gitlab.com/api/v4/users?username={quote(user)}")
    if not data:
        return None
    d = data[0]
    return Account(
        "gitlab", d["username"], d["web_url"], d.get("name"),
        emails=[d.get("public_email")], email_hashes=gravatar_hash(d.get("avatar_url")),
    )


@BY_USERNAME("codeberg")
def codeberg(client, user):
    d = fetch(client, f"https://codeberg.org/api/v1/users/{quote(user)}")
    if not d:
        return None
    claims, sites = split_links([d.get("website")])
    return Account(
        "codeberg", d["login"], d["html_url"], d.get("full_name"), d.get("description"),
        (d.get("created") or "")[:10], sites, [d.get("email")], claims=claims,
    )


@BY_USERNAME("hackernews")
def hackernews(client, user):
    d = fetch(client, f"https://hacker-news.firebaseio.com/v0/user/{quote(user)}.json")
    if not d:
        return None
    return Account(
        "hackernews", d["id"], f"https://news.ycombinator.com/user?id={quote(d['id'])}",
        bio=html.unescape(d.get("about") or ""), created=day(d.get("created")),
    )


@BY_USERNAME("keybase")
def keybase(client, user):
    d = fetch(
        client,
        "https://keybase.io/_/api/1.0/user/lookup.json"
        f"?usernames={quote(user)}&fields=basics,profile,proofs_summary",
    )
    # Con nombres que Keybase no admite devuelve un código de error en vez de null.
    them = (d or {}).get("them") or [None]
    if not them[0]:
        return None
    d = them[0]
    claims, sites = [], []
    for proof in (d.get("proofs_summary") or {}).get("all") or []:
        if proof.get("state") != 1:
            continue
        kind, tag = proof.get("proof_type"), proof.get("nametag") or ""
        if kind in ("twitter", "github", "reddit", "hackernews", "facebook"):
            claims.append(Claim(kind, tag, proof.get("service_url") or "", True))
        elif kind in ("generic_web_site", "dns"):
            sites.append("https://" + tag)
        elif kind == "mastodon.social":
            claims.append(Claim("mastodon", tag, "", True))
    profile, basics = d.get("profile") or {}, d["basics"]
    return Account(
        "keybase", basics["username"], f"https://keybase.io/{basics['username']}",
        profile.get("full_name"), profile.get("bio"), day(basics.get("ctime")),
        sites, claims=claims,
    )


@BY_USERNAME("devto")
def devto(client, user):
    d = fetch(client, f"https://dev.to/api/users/by_username?url={quote(user)}")
    if not d:
        return None
    claims, sites = split_links([d.get("website_url")])
    for platform in ("twitter", "github"):
        if d.get(f"{platform}_username"):
            claims.append(Claim(platform, d[f"{platform}_username"]))
    joined = d.get("joined_at") or ""
    with contextlib.suppress(ValueError):  # Si cambia el formato, se deja como venga.
        joined = datetime.strptime(joined, "%b %d, %Y").date().isoformat()
    return Account(
        "devto", d["username"], f"https://dev.to/{d['username']}", d.get("name"),
        d.get("summary"), joined, sites, claims=claims,
    )


@BY_USERNAME("lichess")
def lichess(client, user):
    d = fetch(client, f"https://lichess.org/api/user/{quote(user)}")
    if not d or d.get("disabled"):
        return None
    p = d.get("profile") or {}
    claims, sites = split_links((p.get("links") or "").split())
    return Account(
        "lichess", d["username"], f"https://lichess.org/@/{d['username']}",
        p.get("realName") or f"{p.get('firstName') or ''} {p.get('lastName') or ''}",
        p.get("bio"), day(d.get("createdAt"), millis=True), sites, claims=claims,
    )


@BY_USERNAME("chesscom")
def chesscom(client, user):
    d = fetch(client, f"https://api.chess.com/pub/player/{quote(user.lower())}")
    if not d:
        return None
    return Account(
        "chesscom", d["username"], d["url"], d.get("name"), created=day(d.get("joined"))
    )


@BY_USERNAME("bluesky")
def bluesky(client, user):
    handle = user if "." in user else f"{user}.bsky.social"
    r = client.get(
        "https://public.api.bsky.app/xrpc/app.bsky.actor.getProfile?actor=" + quote(handle)
    )
    if r.status == 400 and re.search("not found|valid", r.text, re.I):
        return None
    r.check()
    d = r.json()
    return Account(
        "bluesky", bsky_short("bluesky", d["handle"]),
        f"https://bsky.app/profile/{d['handle']}", d.get("displayName"),
        d.get("description"), (d.get("createdAt") or "")[:10],
    )


@BY_USERNAME("mastodon")
def mastodon(client, user):
    d = fetch(
        client, f"https://mastodon.social/api/v1/accounts/lookup?acct={quote(user)}"
    )
    if not d:
        return None
    claims, sites = [], []
    for f in d.get("fields") or []:
        match = re.search(r'href="([^"]+)"', f.get("value") or "")
        if not match:
            continue
        url = html.unescape(match[1])
        # verified_at: la web enlazada devuelve el enlace con rel="me".
        claim = claim_from_url(url, bool(f.get("verified_at")))
        if claim:
            claims.append(claim)
        else:
            sites.append(url)
    return Account(
        "mastodon", d["username"], d["url"], d.get("display_name"),
        html.unescape(re.sub(r"<[^>]*>", " ", d.get("note") or "")),
        (d.get("created_at") or "")[:10], sites, claims=claims,
    )


@BY_USERNAME("dockerhub")
def dockerhub(client, user):
    d = fetch(client, f"https://hub.docker.com/v2/users/{quote(user.lower())}/")
    if not d:
        return None
    claims, sites = split_links([d.get("profile_url")])
    name = d.get("username") or d.get("orgname") or user
    return Account(
        "dockerhub", name, f"https://hub.docker.com/u/{name}", d.get("full_name"),
        created=(d.get("date_joined") or "")[:10], websites=sites,
        email_hashes=gravatar_hash(d.get("gravatar_url")), claims=claims,
    )


@BY_USERNAME("gravatar")
def gravatar(client, user):
    """Acepta un nombre de usuario o el SHA-256 de un email."""
    d = fetch(client, f"https://api.gravatar.com/v3/profiles/{quote(user)}")
    if not d:
        return None
    claims, sites = [], []
    for a in d.get("verified_accounts") or []:
        claim = claim_from_url(a.get("url"), verified=True)
        if claim:
            claims.append(claim)
        elif a.get("url"):
            sites.append(a["url"])
    url = d.get("profile_url") or ""
    return Account(
        "gravatar", url.rstrip("/").rsplit("/", 1)[-1] or user, url,
        d.get("display_name"), d.get("description"),
        (d.get("registration_date") or "")[:10], sites,
        email_hashes=[d["hash"]] if d.get("hash") else [], claims=claims,
    )


@BY_USERNAME("wikimedia")
def wikimedia(client, user):
    """Cuenta única de Wikipedia, Commons, Wikidata..."""
    d = mediawiki(
        client,
        "https://meta.wikimedia.org/w/api.php?action=query&meta=globaluserinfo"
        f"&guiuser={quote(user)}&format=json",
    )
    info = (d.get("query") or {}).get("globaluserinfo")
    if info is None:
        raise SourceError("respuesta no válida")
    if "missing" in info:
        return None
    name = info["name"]
    return Account(
        "wikimedia", name, "https://meta.wikimedia.org/wiki/Special:CentralAuth/" + quote(name),
        created=(info.get("registration") or "")[:10],
    )


@BY_USERNAME("telegram")
def telegram(client, user):
    if not re.fullmatch(r"[A-Za-z]\w{3,31}", user):
        return None
    r = client.get(f"https://t.me/{quote(user)}")
    r.check()
    if "tgme_page_title" not in r.text:
        return None
    title = re.search(r'property="og:title" content="([^"]*)"', r.text)
    return Account(
        "telegram", user, f"https://t.me/{user}", html.unescape(title[1]) if title else ""
    )
