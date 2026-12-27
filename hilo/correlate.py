"""Decide qué cuentas son de la misma persona y explica por qué.

confirmada  verificado por una plataforma, enlace mutuo o mismo email
probable    un perfil declara al otro, o comparten web o cuenta declarada
posible     mismo nombre completo: se muestra, pero no une cuentas

Compartir solo el nombre de usuario no cuenta como prueba.
"""

import unicodedata
from itertools import combinations

from .model import Claim, Evidence, site_id

# Hashes de un email vacío (MD5 y SHA-256): no identifican a nadie.
EMPTY_HASHES = {
    "d41d8cd98f00b204e9800998ecf8427e",
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
}


def name_words(name):
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return "".join(c if c.isalnum() else " " for c in text).split()


def norm_name(name):
    words = name_words(name)
    return " ".join(words) if len(words) >= 2 else ""


def norm_site(url):
    return site_id(url).lower()


def claims_to(owner, other):
    """Declaraciones de owner sobre other, incluidas sus webs."""
    found = [c for c in owner.claims if c.key == other.key]
    if other.platform == "web":
        sites = {norm_site(w) for w in owner.websites}
        if other.username.lower() in sites:
            found.append(Claim("web", other.username))
    return found


def compare(a, b):
    """Todas las pruebas que relacionan dos cuentas."""
    found = []

    def add(level, reason):
        found.append(Evidence(a.key, b.key, level, reason))

    a_to_b = claims_to(a, b)
    b_to_a = claims_to(b, a)
    for owner, other, claims in ((a, b, a_to_b), (b, a, b_to_a)):
        for c in [c for c in claims if c.verified][:1]:
            add("confirmada", c.reason or f"{owner.label} tiene verificada la cuenta {other.label}")
    if a_to_b and b_to_a:
        add("confirmada", "los dos perfiles se enlazan mutuamente")
    elif a_to_b or b_to_a:
        owner, other = (a, b) if a_to_b else (b, a)
        if not any(c.verified for c in a_to_b + b_to_a):
            reason = (a_to_b + b_to_a)[0].reason
            add("probable", reason or f"{owner.label} dice que {other.label} es suya")

    if (set(a.email_hashes) & set(b.email_hashes)) - EMPTY_HASHES:
        add("confirmada", "usan el mismo email (coincide el hash de Gravatar)")
    for email in sorted(set(a.emails) & set(b.emails)):
        add("probable", f"muestran el mismo email ({email})")

    b_claims = {c.key: c for c in b.claims}
    for claim in a.claims:
        twin = b_claims.get(claim.key)
        if twin:
            both = claim.verified and twin.verified
            add(
                "confirmada" if both else "probable",
                f"declaran la misma cuenta {claim.platform}:{claim.username}",
            )
    for site in sorted({norm_site(w) for w in a.websites} & {norm_site(w) for w in b.websites}):
        if site:
            add("probable", f"enlazan la misma web ({site})")

    if norm_name(a.name) and norm_name(a.name) == norm_name(b.name):
        add("posible", f"mismo nombre completo ({a.name})")
    return found


def correlate(accounts, searched_names=()):
    """Devuelve (pruebas, grupos). Cada grupo es {level, members}.

    Si se ha buscado un nombre, que dos cuentas lo compartan no aporta nada.
    """
    ignored = {norm_name(n) for n in searched_names}
    names = {a.key: norm_name(a.name) for a in accounts}
    evidence = [
        e for a, b in combinations(accounts, 2) for e in compare(a, b)
        if e.level != "posible" or names[a.key] not in ignored
    ]
    keys = [a.key for a in accounts]
    joined = components(keys, evidence, ("confirmada", "probable"))
    strict = components(keys, evidence, ("confirmada",))
    groups = []
    for members in joined:
        if len(members) == 1:
            level = "aislada"
        else:
            level = "confirmada" if members in strict else "probable"
        groups.append({"level": level, "members": members})
    groups.sort(key=lambda g: -len(g["members"]))
    return evidence, groups


def components(keys, evidence, levels):
    parent = {k: k for k in keys}

    def root(k):
        while parent[k] != k:
            k = parent[k]
        return k

    for e in evidence:
        if e.level in levels:
            parent[root(e.a)] = root(e.b)
    out = {}
    for k in keys:
        out.setdefault(root(k), []).append(k)
    return list(out.values())
