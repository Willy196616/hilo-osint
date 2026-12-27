"""Une todas las piezas: busca, sigue enlaces declarados y correlaciona."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import NamedTuple
from urllib.parse import quote

from . import breaches, wide
from .correlate import correlate, name_words
from .emails import BY_EMAIL, email_account
from .model import Account, Report, SourceError, site_id
from .people import BY_ID, BY_NAME, MAX_CANDIDATES
from .sources import USERNAME
from .usernames import BY_USERNAME

EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s.]+")
NAME = re.compile(r"[^\W\d_][\w.'’\-]*(?: [\w.'’\-]+)+")
MAX_JOBS = 400
WORKERS = 16
GENERIC = {
    "admin", "contact", "contacto", "hello", "hola", "info", "mail", "office",
    "sales", "soporte", "support", "ventas", "webmaster",
}
ENGINES = {
    "Google": "https://www.google.com/search?q=",
    "Bing": "https://www.bing.com/search?q=",
    "DuckDuckGo": "https://duckduckgo.com/?q=",
    "Google Académico": "https://scholar.google.com/scholar?q=",
}
CLOSED = {
    "LinkedIn": "linkedin.com/in", "X": "x.com", "Instagram": "instagram.com",
    "Facebook": "facebook.com", "TikTok": "tiktok.com", "Reddit": "reddit.com",
}
SOURCES = {
    "account": {**BY_USERNAME, **BY_ID},
    "email": BY_EMAIL,
    "name": BY_NAME,
}


class Job(NamedTuple):
    kind: str  # account | email | name
    source: str
    value: str
    why: str

    @property
    def key(self):
        return (self.kind, self.source, self.value.lower())


def kind_of(seed):
    if EMAIL.fullmatch(seed):
        return "email"
    if USERNAME.fullmatch(seed):
        return "username"
    if NAME.fullmatch(seed) and len(name_words(seed)) >= 2:
        return "name"
    raise ValueError(f"no parece un usuario, un email ni un nombre completo: {seed!r}")


def manual_searches(seed):
    """Búsquedas ya preparadas para las webs que no admiten consultas automáticas."""
    exact = f'"{seed}"'
    links = [(name, url + quote(exact)) for name, url in ENGINES.items()]
    links += [
        (name, ENGINES["Google"] + quote(f"{exact} site:{site}")) for name, site in CLOSED.items()
    ]
    return [{"seed": seed, "site": name, "url": url} for name, url in links]


def investigate(client, seeds, depth=2, sites=None):
    seeds = [" ".join(s.split()) for s in seeds]
    kinds = {s: kind_of(s) for s in seeds}  # Valida todo antes de consultar nada.
    search = Search(client, depth)
    for seed, kind in kinds.items():
        search.add_seed(seed, kind)
    search.run()
    if sites:
        search.sweep(sites)
    return search.finish([s for s, kind in kinds.items() if kind == "name"])


class Search:
    def __init__(self, client, depth):
        self.client = client
        self.depth = depth
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.report = Report(seeds=[], generated=now)
        self.accounts = {}
        self.pending = {}
        self.done = set()
        self.usernames = []
        self.failed = set()  # Cuentas cuya fuente falló.
        self.vouched = {}  # Cuentas que acredita otra fuente: (Claim, motivo).

    # --- Qué consultar ---

    def plan(self, *job):
        job = Job(*job)
        self.pending.setdefault(job.key, job)

    def add_seed(self, seed, kind):
        self.report.seeds.append(seed)
        self.report.manual += manual_searches(seed)
        if kind == "username":
            self.add_username(seed, "dato inicial")
        elif kind == "email":
            self.add_main_email(seed.lower())
        else:
            for source in BY_NAME:
                self.plan("name", source, seed, f"candidata por el nombre «{seed}»")

    def add_username(self, user, why):
        self.usernames.append(user)
        for platform in BY_USERNAME:
            self.plan("account", platform, user, why)

    def add_main_email(self, email):
        self.add_email(email, "dato inicial")
        local = email.split("@")[0].split("+")[0]
        if local not in GENERIC and USERNAME.fullmatch(local):
            self.add_username(local, f"hipótesis: parte inicial de {email}")
        found, errors = breaches.lookup(self.client, email)
        if found is not None:
            self.report.breaches[email] = found
        self.report.errors += errors

    def add_email(self, email, why):
        node = email_account(email, why)
        if node.key not in self.accounts:
            self.accounts[node.key] = node
            for source in BY_EMAIL:
                self.plan("email", source, email, f"asociada a {email}")

    def follow(self, account):
        """Solo se sigue lo que el propio perfil declara como suyo."""
        why = f"enlazada por {account.label}"
        for c in account.claims:
            if c.platform in SOURCES["account"] and USERNAME.fullmatch(c.username):
                self.plan("account", c.platform, c.username, why)
        for url in account.websites:
            if site_id(url):
                self.plan("account", "web", site_id(url), why)
        for email in account.emails:
            if EMAIL.fullmatch(email):
                self.add_email(email, f"publicado en {account.label}")

    # --- Consultas ---

    def run(self):
        level = 0
        with ThreadPoolExecutor(WORKERS) as pool:
            while jobs := self.next_jobs():
                new = []
                for job, (found, error) in zip(jobs, pool.map(self.fetch, jobs), strict=True):
                    new += self.store(job, found, error)
                if new and level < self.depth:
                    level += 1
                    for account in new:
                        self.follow(account)

    def next_jobs(self):
        jobs = [
            j for j in self.pending.values()
            if j.key not in self.done and j.key[1:] not in self.accounts
        ]
        self.pending = {}
        room = MAX_JOBS - self.report.checked
        if len(jobs) > room:
            self.error("hilo", f"{len(jobs) - room} consultas",
                       f"no se hicieron: límite de {MAX_JOBS} por búsqueda")
            jobs = jobs[:room]
        self.done.update(j.key for j in jobs)
        self.report.checked += len(jobs)
        return jobs

    def fetch(self, job):
        """([Account o Claim], error)."""
        try:
            found = SOURCES[job.kind][job.source](self.client, job.value)
        except SourceError as e:
            return [], str(e)
        except Exception as e:  # Una fuente que cambia de formato no tumba el resto.
            return [], f"formato inesperado ({type(e).__name__})"
        if job.kind == "account":
            return [found] if found else [], None
        return found[:MAX_CANDIDATES], None

    def store(self, job, found, error):
        """Guarda los resultados y devuelve las cuentas nuevas."""
        if error:
            self.error(job.source, job.value, error)
            if job.kind == "account":
                self.failed.add(job.key[1:])
        new = []
        for item in found:
            if isinstance(item, Account):
                if item.key not in self.accounts:
                    item.found_by = job.why
                    self.accounts[item.key] = item
                    new.append(item)
                continue
            # Es un Claim: falta consultar la ficha.
            if job.kind == "email":
                self.accounts[("email", job.value)].claims.append(item)
            self.vouched.setdefault(item.key, (item, job.why))
            self.plan("account", item.platform, item.username, job.why)
        return new

    def error(self, source, target, message):
        self.report.errors.append({"source": source, "target": target, "error": message})

    def sweep(self, sites):
        for user in dict.fromkeys(u.lower() for u in self.usernames):
            result = wide.sweep(self.client, sites, user)
            self.report.username_only += result["found"]
            self.report.absent += result["absent"]
            self.report.unclear += result["unclear"]

    # --- Resultado ---

    def finish(self, names):
        self.keep_vouched()
        self.report.accounts = list(self.accounts.values())
        self.report.evidence, self.report.groups = correlate(self.report.accounts, names)
        return self.report

    def keep_vouched(self):
        """Si una fuente falló pero otra acredita la cuenta, no se pierde: se marca."""
        for account in self.accounts.values():
            for c in account.claims:
                self.vouched.setdefault(c.key, (c, f"enlazada por {account.label}"))
        for key in sorted(self.failed & set(self.vouched) - set(self.accounts)):
            claim, why = self.vouched[key]
            url = f"https://github.com/{claim.username}" if claim.platform == "github" else ""
            self.accounts[key] = Account(
                claim.platform, claim.username, claim.url or url, found_by=why,
                note="Ficha sin consultar: la fuente falló.",
            )
