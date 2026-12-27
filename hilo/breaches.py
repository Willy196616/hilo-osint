"""Filtraciones, con XposedOrNot (gratis) y Have I Been Pwned (con clave).

Límite del proyecto: se informa de en qué filtraciones aparece un email y de qué
tipo de datos contenían. Nunca se buscan, guardan ni muestran contraseñas ajenas.
"""

import hashlib
import os
from urllib.parse import quote

from .model import SourceError, clean


def lookup(client, email):
    """Une todas las fuentes: (filtraciones o None si ninguna respondió, errores)."""
    sources = [("xposedornot", xposed_breaches)]
    if os.environ.get("HIBP_API_KEY"):
        sources.append(("haveibeenpwned", email_breaches))
    merged, errors, answered = {}, [], False
    for name, func in sources:
        try:
            found = func(client, email)
        except SourceError as e:
            errors.append({"source": name, "target": email, "error": str(e)})
            continue
        except Exception as e:
            error = f"formato inesperado ({type(e).__name__})"
            errors.append({"source": name, "target": email, "error": error})
            continue
        answered = True
        for b in found:
            key = "".join(c for c in b["name"].lower() if c.isalnum())
            if key in merged:
                old = merged[key]
                old["data"] = sorted(set(old["data"]) | set(b["data"]))
                old["verified"] = old["verified"] or b["verified"]
                old["date"] = max(old["date"], b["date"], key=len)
            else:
                merged[key] = b
    if not answered:
        return None, errors
    return sorted(merged.values(), key=lambda b: b["date"], reverse=True), errors


def xposed_breaches(client, email):
    r = client.get(
        "https://api.xposedornot.com/v1/breach-analytics?email=" + quote(email, safe="")
    )
    if r.status == 404:
        return []
    r.check()
    details = (r.json().get("ExposedBreaches") or {}).get("breaches_details") or []
    return [
        {
            "name": clean(b.get("breach")),
            "date": clean(b.get("xposed_date")),
            "data": [clean(c) for c in (b.get("xposed_data") or "").split(";") if c],
            "verified": b.get("verified") == "Yes",
        }
        for b in details if b.get("searchable", "Yes") == "Yes"
    ]


def email_breaches(client, email):
    key = os.environ.get("HIBP_API_KEY")
    if not key:
        raise SourceError("falta HIBP_API_KEY (clave de pago de haveibeenpwned.com)")
    r = client.get(
        "https://haveibeenpwned.com/api/v3/breachedaccount/"
        f"{quote(email, safe='')}?truncateResponse=false",
        secret_headers={"hibp-api-key": key},
    )
    if r.status == 404:
        return []
    if r.status == 401:
        raise SourceError("HIBP_API_KEY no válida")
    if r.status == 429:
        raise SourceError("límite de consultas alcanzado; espera y repite")
    r.check()
    return [
        {
            "name": clean(b.get("Title") or b.get("Name")),
            "date": clean(b.get("BreachDate")),
            "data": [clean(c) for c in b.get("DataClasses") or []],
            "verified": bool(b.get("IsVerified")),
        }
        for b in r.json()
    ]


def password_count(client, password):
    """Veces que aparece una contraseña. Solo salen 5 caracteres de su hash."""
    digest = hashlib.sha1(password.encode()).hexdigest().upper()
    r = client.get(
        "https://api.pwnedpasswords.com/range/" + digest[:5], headers={"Add-Padding": "true"}
    )
    r.check()
    for line in r.text.splitlines():
        suffix, _, count = line.partition(":")
        if suffix.strip() == digest[5:]:
            return int(count)
    return 0
