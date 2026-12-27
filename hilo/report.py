"""Informe en texto, JSON y HTML."""

import json
from dataclasses import asdict
from html import escape

TITLES = {
    "confirmada": "Misma persona, confirmado",
    "probable": "Misma persona, probable",
}


def label(key):
    return f"{key[0]}:{key[1]}"


def split(report):
    """(grupos de 2 o más cuentas, cuentas aisladas)."""
    by_key = {a.key: a for a in report.accounts}
    groups = [
        (g["level"], [by_key[k] for k in g["members"]])
        for g in report.groups if len(g["members"]) > 1
    ]
    alone = [by_key[g["members"][0]] for g in report.groups if len(g["members"]) == 1]
    return groups, [a for a in alone if a.platform != "email"]


def inside(report, members):
    """Las pruebas más fuertes que bastan para unir el grupo. El JSON las trae todas."""
    root = {a.key: a.key for a in members}

    def find(k):
        while root[k] != k:
            k = root[k]
        return k

    chosen = []
    for level in ("confirmada", "probable"):
        for e in report.evidence:
            if e.level == level and e.a in root and e.b in root and find(e.a) != find(e.b):
                root[find(e.a)] = find(e.b)
                chosen.append(e)
    return chosen


def loose(report):
    """Coincidencias de nombre entre cuentas que no se han unido."""
    where = {k: i for i, g in enumerate(report.groups) for k in g["members"]}
    return [e for e in report.evidence if where[e.a] != where[e.b]]


def to_json(report):
    return json.dumps(asdict(report), ensure_ascii=False, indent=2)


def best_known(sites, limit=40):
    names = ", ".join(h["site"] for h in sites[:limit])
    return f"{names}..." if len(sites) > limit else names


def to_text(report):
    out = [f"Hilo · {', '.join(report.seeds)}", f"{report.checked} consultas a perfiles", ""]
    groups, alone = split(report)

    def show(a):
        name = f" · {a.name}" if a.name else ""
        out.append(f"  {a.platform:<18}{a.username}{name}")
        if a.url:
            out.append(f"  {'':<18}{a.url}")
        if a.platform != "email":
            out.append(f"  {'':<18}origen: {a.found_by}")
        if a.note:
            out.append(f"  {'':<18}{a.note}")
        extra = [f"{c.platform}:{c.username}" for c in a.claims] + a.websites
        if a.platform != "email":
            extra += a.emails
        if extra:
            out.append(f"  {'':<18}declara: {', '.join(extra)}")

    for level, members in groups:
        out.append(f"== {TITLES[level]} ({len(members)}) ==")
        for a in members:
            show(a)
        out.append("  Pruebas:")
        for e in inside(report, members):
            out.append(f"   [{e.level}] {label(e.a)} <-> {label(e.b)}: {e.reason}")
        out.append("")
    if alone:
        out.append(f"== Sin pruebas de que sean la misma persona ({len(alone)}) ==")
        for a in alone:
            show(a)
        out.append("")
    if not groups and not alone:
        out += ["No se ha encontrado ninguna cuenta en las fuentes consultadas.", ""]
    if loose(report):
        out.append("== Posibles relaciones, a revisar ==")
        for e in loose(report):
            out.append(f"  {label(e.a)} <-> {label(e.b)}: {e.reason}")
        out.append("")
    for email, found in report.breaches.items():
        out.append(f"== Filtraciones de {email}: {len(found)} ==")
        for b in found:
            note = "" if b["verified"] else " (sin verificar)"
            out.append(f"  {b['date']} {b['name']}{note}: {', '.join(b['data'])}")
        out.append("")
    if report.username_only:
        out.append(f"== Nombre ocupado en otras webs ({len(report.username_only)}) ==")
        out += [f"  {h['site']}: {h['url']}" for h in report.username_only]
        out.append("")
    if report.absent:
        out += [f"== Comprobado y no existe ({len(report.absent)} webs) ==",
                f"  {best_known(report.absent)}", ""]
    if report.unclear:
        out += [f"== Sin respuesta clara ({len(report.unclear)} webs, enlaces en el HTML) ==",
                f"  {best_known(report.unclear)}", ""]
    if report.errors:
        out.append("== No se pudo comprobar ==")
        out += [f"  {e['source']} ({e['target']}): {e['error']}" for e in report.errors]
    return "\n".join(out).rstrip()


CSS = """
:root{--bg:#f7f8f7;--card:#fff;--ink:#1c2421;--soft:#5d6b65;--line:#dbe1de;
  --ok:#176b4d;--mid:#8a5a00}
@media(prefers-color-scheme:dark){
  :root{--bg:#141a18;--card:#1c2421;--ink:#e8edea;--soft:#9caaa4;--line:#33403b;
    --ok:#6fcfa5;--mid:#e5b45c}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:900px;margin:0 auto;padding:32px 16px}
h1{font-size:28px;margin:0;overflow-wrap:anywhere}
h2{font-size:20px;margin:32px 0 12px}
p{margin:4px 0}
.soft{color:var(--soft);font-size:14px}
.confirmada{color:var(--ok)}
.probable{color:var(--mid)}
.box{background:var(--card);border:1px solid var(--line);border-radius:8px;overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:15px}
th,td{text-align:left;vertical-align:top;padding:10px 14px;overflow-wrap:break-word;
  border-bottom:1px solid var(--line)}
th{color:var(--soft);font-size:13px;font-weight:600}
tr:last-child td{border-bottom:0}
a{color:inherit}
ul{margin:12px 0;padding-left:20px}
"""


def link(url, text):
    if url.startswith(("https://", "http://")):
        return f'<a href="{escape(url)}" rel="noreferrer noopener">{escape(text)}</a>'
    return escape(text)


def table(headers, rows):
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="box"><table><tr>{head}</tr>{body}</table></div>'


def account_rows(members):
    rows = []
    for a in members:
        declared = [link(c.url, f"{c.platform}:{c.username}") for c in a.claims]
        declared += [link(w, w) for w in a.websites]
        if a.platform != "email":
            declared += [escape(e) for e in a.emails]
        who = link(a.url, a.username) + (f"<br>{escape(a.name)}" if a.name else "")
        for text in filter(None, (a.bio, a.note)):
            who += f'<p class="soft">{escape(text)}</p>'
        rows.append([
            escape(a.platform), who, "<br>".join(declared), escape(a.created),
            escape(a.found_by),
        ])
    return table(["Plataforma", "Cuenta", "Declara", "Alta", "Origen"], rows)


def to_html(report):
    groups, alone = split(report)
    parts = [
        f"<h1>{escape(', '.join(report.seeds))}</h1>",
        f'<p class="soft">Generado {escape(report.generated)} con {report.checked} consultas '
        "a perfiles. Contiene datos personales: guárdalo solo mientras lo necesites.</p>",
    ]
    for level, members in groups:
        parts.append(f'<h2 class="{level}">{TITLES[level]} ({len(members)} cuentas)</h2>')
        parts.append(account_rows(members))
        items = "".join(
            f'<li><strong class="{e.level}">{e.level}</strong>: {escape(label(e.a))} y '
            f"{escape(label(e.b))}, {escape(e.reason)}</li>"
            for e in inside(report, members)
        )
        parts.append(f"<ul>{items}</ul>")
    if alone:
        parts.append(f"<h2>Sin pruebas de que sean la misma persona ({len(alone)})</h2>")
        parts.append(account_rows(alone))
    if not groups and not alone:
        parts.append("<p>No se ha encontrado ninguna cuenta en las fuentes consultadas.</p>")
    if loose(report):
        items = "".join(
            f"<li>{escape(label(e.a))} y {escape(label(e.b))}: {escape(e.reason)}</li>"
            for e in loose(report)
        )
        parts.append(f"<h2>Posibles relaciones, a revisar</h2><ul>{items}</ul>")
    for email, found in report.breaches.items():
        parts.append(f"<h2>Filtraciones de {escape(email)} ({len(found)})</h2>")
        if found:
            parts.append(table(["Fecha", "Servicio", "Datos expuestos", "Verificada"], [
                [escape(b["date"]), escape(b["name"]), escape(", ".join(b["data"])),
                 "sí" if b["verified"] else "no"] for b in found
            ]))
    if report.username_only:
        parts.append(f"<h2>Nombre ocupado en otras webs ({len(report.username_only)})</h2>")
        parts.append(table(["Web", "Enlace"], [
            [escape(h["site"]), link(h["url"], h["url"])] for h in report.username_only
        ]))
    for title, items in (
        ("Sin respuesta clara: ábrelas a mano", report.unclear),
        ("Comprobado y no existe", report.absent),
    ):
        if items:
            links = ", ".join(link(h["url"], h["site"]) for h in items)
            parts.append(f"<h2>{title} ({len(items)} webs)</h2>")
            parts.append(f"<details><summary>Ver la lista</summary><p>{links}</p></details>")
    if report.manual:
        parts.append("<h2>Para seguir a mano</h2>")
        parts.append('<p class="soft">Búsquedas preparadas para abrir en el navegador.</p>')
        for seed in report.seeds:
            links = [link(m["url"], m["site"]) for m in report.manual if m["seed"] == seed]
            parts.append(f"<p>{escape(seed)}: {', '.join(links)}</p>")
    if report.errors:
        parts.append("<h2>No se pudo comprobar</h2>")
        parts.append(table(["Fuente", "Dato", "Motivo"], [
            [escape(e["source"]), escape(e["target"]), escape(e["error"])]
            for e in report.errors
        ]))
    return (
        '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        # El informe muestra textos de terceros: sin scripts ni peticiones externas.
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        '<meta name="referrer" content="no-referrer">'
        f"<title>Informe de Hilo</title><style>{CSS}</style></head>"
        f"<body><main>{''.join(parts)}</main></body></html>"
    )
