"""Línea de comandos."""

import argparse
import getpass
import sys
from pathlib import Path

from . import __version__, report, wide
from .breaches import password_count
from .emails import BY_EMAIL
from .engine import investigate
from .http import Client
from .model import SourceError
from .people import BY_NAME
from .usernames import BY_USERNAME


def build_parser():
    parser = argparse.ArgumentParser(
        prog="hilo", description="OSINT unificado de usuarios, emails y nombres"
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("buscar", help="investiga usuarios, emails y nombres a la vez")
    p.set_defaults(run=search)
    p.add_argument("datos", nargs="+", help="usuarios, emails o nombres completos entre comillas")
    p.add_argument("--html", metavar="FICHERO", type=Path, help="guarda el informe en HTML")
    p.add_argument("--json", metavar="FICHERO", type=Path, help="guarda el informe en JSON")
    p.add_argument("--profundidad", type=int, default=2, choices=range(5),
                   help="saltos entre cuentas enlazadas (por defecto 2)")
    p.add_argument("--amplio", action="store_true",
                   help="busca el usuario en unas 2.800 webs (requiere «hilo actualizar»)")
    p.add_argument("--todo", action="store_true",
                   help="como --amplio, con la lista entera: unas 28.000 webs, muy lento")

    p = sub.add_parser("actualizar", help="descarga las listas de webs de WhatsMyName y Maigret")
    p.set_defaults(run=update)
    p = sub.add_parser("password", help="comprueba si una contraseña tuya está filtrada")
    p.set_defaults(run=password)
    p = sub.add_parser("fuentes", help="lista las fuentes disponibles")
    p.set_defaults(run=sources)
    return parser


def search(args, client):
    for path in filter(None, (args.html, args.json)):
        if not path.resolve().parent.is_dir():  # Mejor ahora que después de buscar.
            raise ValueError(f"no existe la carpeta de {path}")
    sites = None
    if args.amplio or args.todo:
        if not wide.ready():
            raise ValueError("faltan las listas de webs. Ejecuta antes: hilo actualizar")
        sites = wide.load(args.todo)
    result = investigate(client, args.datos, args.profundidad, sites)
    print(report.to_text(result))
    for path, render in ((args.html, report.to_html), (args.json, report.to_json)):
        if path:
            path.write_text(render(result), encoding="utf-8")
            print(f"\nGuardado: {path}")


def update(_args, client):
    known, everything = wide.update(client)
    print(f"Listas guardadas en {wide.FOLDER}: --amplio {known}, --todo {everything}")


def password(_args, client):
    count = password_count(client, getpass.getpass("Contraseña (no se muestra): "))
    if count:
        print(f"Filtrada: aparece {count} veces. Cámbiala donde la uses.")
    else:
        print("No aparece en las filtraciones conocidas.")


def sources(_args, _client):
    for title, names in (
        ("Por usuario", BY_USERNAME), ("Por email", BY_EMAIL), ("Por nombre", BY_NAME)
    ):
        print(f"{title} ({len(names)}): {', '.join(sorted(names))}")


def main(argv=None, client=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        args.run(args, client or Client())
    except (SourceError, ValueError, KeyError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Cancelado.", file=sys.stderr)
        return 130
    return 0
