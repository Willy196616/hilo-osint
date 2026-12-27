"""Comprueba contra internet que cada fuente distingue lo que existe de lo que no.

Las webs cambian: ejecútalo de vez en cuando con  python tests/live_sources.py
Usa cuentas públicas de proyectos o personas conocidas y un nombre inventado.
"""

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hilo.emails import BY_EMAIL
from hilo.http import Client
from hilo.people import BY_ID, BY_NAME
from hilo.usernames import BY_USERNAME

FAKE = "zqxjkvnoexiste91"
KNOWN = {
    "github": "torvalds", "gitlab": "sytses", "codeberg": "earl-warren", "hackernews": "pg",
    "keybase": "chris", "devto": "ben", "lichess": "thibault", "chesscom": "hikaru",
    "bluesky": "pfrazee", "mastodon": "Gargron", "dockerhub": "bitnami", "gravatar": "beau",
    "wikimedia": "Jimbo Wales", "telegram": "durov", "huggingface": "julien-c",
    "rubygems": "tenderlove", "crates": "dtolnay", "npm": "sindresorhus",
    "codeforces": "tourist", "launchpad": "sabdfl", "speedrun": "cheese",
    "steam": "gabelogannewell", "minecraft": "Notch", "gitea": "lunny", "youtube": "mkbhd",
    "soundcloud": "skrillex", "medium": "ev", "wordpress": "matt", "lobsters": "pushcx",
    "openlibrary": "george08", "archive": "brewster", "disqus": "danielha",
    "patreon": "cgpgrey", "hackerone": "jobert",
}
KNOWN_IDS = {
    "orcid": ("0000-0002-1825-0097", "0000-0000-0000-0000"), "wikidata": ("Q34253", "Q64"),
    "stackoverflow": ("22656", "999999999"), "web": ("aaronparecki.com", "www.iana.org"),
}
KNOWN_NAMES = {
    "orcid": "Josiah Carberry", "openlibrary": "Neal Stephenson", "stackoverflow": "Jon Skeet",
}
KNOWN_EMAILS = {
    "gravatar": "torvalds@linux-foundation.org", "pgp": "security@ubuntu.com",
    "github": "torvalds@linux-foundation.org",
}


def main():
    client = Client()
    jobs = [(n, f, KNOWN.get(n), FAKE) for n, f in BY_USERNAME.items()]
    jobs += [(f"id:{n}", f, *KNOWN_IDS[n]) for n, f in BY_ID.items()]
    jobs += [
        (f"nombre:{n}", f, KNOWN_NAMES.get(n, "Linus Torvalds"), "Zqxjkv Noexiste")
        for n, f in BY_NAME.items()
    ]
    jobs += [
        (f"email:{n}", f, KNOWN_EMAILS[n], "zqxjk@noexiste-zq.com")
        for n, f in BY_EMAIL.items()
    ]

    def check(job):
        name, func, good, bad = job
        out = []
        for value in (good, bad):
            try:
                out.append(func(client, value))
            except Exception as e:
                out.append(e)
        ok = out[0] and not out[1] and not any(isinstance(o, Exception) for o in out)
        return ok, name, out

    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(check, jobs))
    for ok, name, out in results:
        detail = "" if ok else f"  existe={out[0]!r:.200}  inventado={out[1]!r:.200}"
        print(("OK    " if ok else "FALLO ") + name + detail)
    failed = sum(not r[0] for r in results)
    print(f"\n{len(results) - failed} de {len(results)} fuentes correctas")
    return bool(failed)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    sys.exit(main())
