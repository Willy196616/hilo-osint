"""Cuentas asociadas a un email que ya es público en cada fuente.

No se prueban registros ni formularios de recuperación: avisan al titular y
suelen incumplir las condiciones de uso.
"""

import hashlib
from urllib.parse import quote, unquote

from .model import Account, Claim, clean
from .sources import Registry, fetch, github_auth
from .usernames import BY_USERNAME

BY_EMAIL = Registry()


def email_account(email, why="dato inicial"):
    raw = email.encode()
    return Account(
        "email", email, emails=[email], found_by=why,
        email_hashes=[hashlib.sha256(raw).hexdigest(), hashlib.md5(raw).hexdigest()],
    )


@BY_EMAIL("gravatar")
def gravatar(client, email):
    account = BY_USERNAME["gravatar"](client, hashlib.sha256(email.encode()).hexdigest())
    return [account] if account else []


@BY_EMAIL("github")
def github_commits(client, email):
    """GitHub solo asocia un commit a una cuenta si esta ha verificado el email."""
    d = fetch(
        client, f"https://api.github.com/search/commits?per_page=5&q=author-email:{quote(email)}",
        secret_headers=github_auth(),
    )
    logins = {
        item["author"]["login"]
        for item in (d or {}).get("items") or []
        if (item.get("author") or {}).get("login")
        and item["commit"]["author"]["email"].lower() == email
    }
    return [
        Claim("github", login, verified=True,
              reason="GitHub asocia commits de este email a la cuenta")
        for login in sorted(logins)
    ]


@BY_EMAIL("pgp")
def pgp(client, email):
    """Cualquiera puede subir una clave a nombre de otro: es solo un indicio."""
    r = client.get(
        "https://keyserver.ubuntu.com/pks/lookup?op=index&options=mr&exact=on&search="
        + quote(email)
    )
    if r.status == 404:
        return []
    r.check()
    keys = {}
    current = None
    for line in r.text.splitlines():
        parts = line.split(":")
        if parts[0] == "pub" and len(parts) > 1:
            current = keys.setdefault(parts[1], {"names": [], "emails": []})
        elif parts[0] == "uid" and current is not None and len(parts) > 1:
            name, _, address = unquote(parts[1]).partition("<")
            current["names"].append(clean(name.split("(")[0]))
            current["emails"].append(address.rstrip("> ").lower())
    return [
        Account(
            "pgp", fingerprint,
            f"https://keyserver.ubuntu.com/pks/lookup?op=vindex&search=0x{fingerprint}",
            next(filter(None, k["names"]), ""), emails=sorted(set(k["emails"])),
        )
        for fingerprint, k in list(keys.items())[:5] if email in k["emails"]
    ]
