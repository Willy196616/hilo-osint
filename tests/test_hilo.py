import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hilo import cli, engine, report, wide
from hilo.breaches import email_breaches, lookup, password_count
from hilo.correlate import correlate
from hilo.engine import investigate, kind_of
from hilo.http import Client, Response, is_public, read_text
from hilo.model import Account, Claim, SourceError, clean
from hilo.people import BY_NAME, same_person_name, web, wikidata
from hilo.sources import claim_from_url, gravatar_hash
from hilo.usernames import BY_USERNAME


class FakeClient:
    """Responde según el primer fragmento de URL que coincida; si no, 404."""

    def __init__(self, routes=None):
        self.routes = routes or {}
        self.calls = []

    def get(self, url, headers=None, secret_headers=None, public_only=False,
            max_bytes=0):
        self.calls.append((url, headers, secret_headers))
        for part, answer in self.routes.items():
            if part in url:
                if isinstance(answer, Response):
                    return answer
                return Response(200, answer if isinstance(answer, str) else json.dumps(answer))
        return Response(404)


GITHUB = {"login": "ana", "html_url": "https://github.com/ana", "name": "Ana Ruiz"}


class Links(unittest.TestCase):
    def test_reconoce_perfiles(self):
        casos = {
            "https://www.github.com/ana/": ("github", "ana"),
            "https://x.com/ana": ("twitter", "ana"),
            "https://bsky.app/profile/ana.bsky.social": ("bluesky", "ana"),
            "https://news.ycombinator.com/user?id=ana": ("hackernews", "ana"),
        }
        for url, key in casos.items():
            self.assertEqual(claim_from_url(url).key, key)

    def test_ignora_lo_que_no_es_perfil(self):
        for url in ("https://github.com/ana/repo", "https://evilgithub.com/ana",
                    "javascript:alert(1)", "https://[mal", "", None):
            self.assertIsNone(claim_from_url(url))

    def test_hash_gravatar(self):
        digest = "a" * 64
        self.assertEqual(gravatar_hash(f"https://gravatar.com/avatar/{digest}?s=80"), [digest])
        self.assertEqual(gravatar_hash("https://otra.com/x.png"), [])


class Correlation(unittest.TestCase):
    def level(self, *accounts):
        return [(g["level"], len(g["members"])) for g in correlate(list(accounts))[1]]

    def test_mismo_nick_no_une(self):
        self.assertEqual(self.level(Account("github", "ana"), Account("gitlab", "ana")),
                         [("aislada", 1), ("aislada", 1)])

    def test_mismo_nombre_no_une_pero_avisa(self):
        a, b = Account("github", "x", name="Ana Ruíz"), Account("gitlab", "y", name="ana ruiz")
        evidence, groups = correlate([a, b])
        self.assertEqual(len(groups), 2)
        self.assertEqual(evidence[0].level, "posible")

    def test_enlace_en_un_sentido_es_probable(self):
        a = Account("github", "ana", claims=[Claim("devto", "ANA")])
        self.assertEqual(self.level(a, Account("devto", "ana")), [("probable", 2)])

    def test_enlace_mutuo_confirma(self):
        a = Account("github", "ana", claims=[Claim("devto", "ana")])
        b = Account("devto", "ana", claims=[Claim("github", "ana")])
        self.assertEqual(self.level(a, b), [("confirmada", 2)])

    def test_verificada_confirma(self):
        a = Account("keybase", "ana", claims=[Claim("github", "ana", verified=True)])
        self.assertEqual(self.level(a, Account("github", "ana")), [("confirmada", 2)])

    def test_grupo_mixto_es_probable(self):
        a = Account("keybase", "a", claims=[Claim("github", "b", verified=True)])
        b = Account("github", "b", claims=[Claim("devto", "c")])
        self.assertEqual(self.level(a, b, Account("devto", "c")), [("probable", 3)])

    def test_hash_de_email_vacio_no_une(self):
        h = hashlib.md5(b"").hexdigest()
        a = Account("gitlab", "a", email_hashes=[h])
        self.assertEqual(len(self.level(a, Account("dockerhub", "b", email_hashes=[h]))), 2)


class Engine(unittest.TestCase):
    def test_email_se_une_por_hash(self):
        digest = hashlib.sha256(b"ana@example.com").hexdigest()
        c = FakeClient({"gitlab.com/api": [{
            "username": "ana", "web_url": "https://gitlab.com/ana",
            "avatar_url": f"https://secure.gravatar.com/avatar/{digest}?s=80"}]})
        r = investigate(c, ["Ana@Example.com"])
        self.assertEqual(r.groups[0]["level"], "confirmada")
        self.assertEqual(
            set(r.groups[0]["members"]), {("email", "ana@example.com"), ("gitlab", "ana")}
        )

    def test_sigue_cuentas_declaradas(self):
        c = FakeClient({
            "url=ana": {"username": "ana", "github_username": "otra"},
            "users/otra/social": [],
            "users/otra": {**GITHUB, "login": "otra"},
        })
        r = investigate(c, ["ana"])
        self.assertIn(("github", "otra"), [a.key for a in r.accounts])

    def test_error_no_es_inexistente(self):
        r = investigate(FakeClient({"lichess.org": Response(429)}), ["ana"])
        self.assertIn({"source": "lichess", "target": "ana", "error": "HTTP 429"}, r.errors)
        self.assertNotIn("lichess", [a.platform for a in r.accounts])

    def test_formato_inesperado_no_rompe(self):
        r = investigate(FakeClient({"api.chess.com": {"nuevo": 1}}), ["ana"])
        self.assertIn("chesscom", [e["source"] for e in r.errors])

    def test_email_generico_no_genera_usuario(self):
        c = FakeClient()
        investigate(c, ["info@example.com"])
        self.assertFalse([u for u, *_ in c.calls if "/info" in u])

    def test_rechaza_entrada_no_valida(self):
        with self.assertRaises(ValueError):
            investigate(FakeClient(), ["ana ruiz/../x"])

    def test_todas_las_fuentes_aceptan_inexistente(self):
        c = FakeClient({
            "hacker-news": "null", "gitlab.com": [], "t.me": "<html>",
            "keybase.io": {"them": [None]}, "getProfile": Response(400, "Profile not found"),
            "globaluserinfo": {"query": {"globaluserinfo": {"missing": ""}}},
            "codeforces.com": Response(400), "npmjs": {"objects": []}, "archive.org": {},
            "steamcommunity": "<error>x</error>",
        })
        for name, func in BY_USERNAME.items():
            self.assertIsNone(func(c, "anaruiz"), name)


class Breaches(unittest.TestCase):
    def test_password_no_sale_del_equipo(self):
        digest = hashlib.sha1(b"secreta").hexdigest().upper()
        c = FakeClient({"range/": f"{'0' * 35}:0\r\n{digest[5:]}:42\r\n"})
        self.assertEqual(password_count(c, "secreta"), 42)
        self.assertTrue(c.calls[0][0].endswith("/range/" + digest[:5]))
        self.assertNotIn(digest[5:], str(c.calls))

    def test_hibp(self):
        c = FakeClient({"breachedaccount": [
            {"Title": "Web", "BreachDate": "2020-01-01", "DataClasses": ["Passwords"],
             "IsVerified": True}]})
        with patch.dict(os.environ, {"HIBP_API_KEY": "k"}):
            self.assertEqual(email_breaches(c, "a+b@example.com")[0]["name"], "Web")
        self.assertIn("a%2Bb%40example.com", c.calls[0][0])

    def test_hibp_sin_clave(self):
        with patch.dict(os.environ, clear=True), self.assertRaises(SourceError):
            email_breaches(FakeClient(), "a@example.com")


class Wide(unittest.TestCase):
    def names(self, items):
        return [h["site"] for h in items]

    def test_whatsmyname(self):
        base = {"e_code": 200, "e_string": "perfil", "m_code": 404, "m_string": "",
                "cat": "coding", "known": ["real"]}

        def site(name, **extra):
            return {**base, "name": name, "uri_check": f"https://{name}.test/{{account}}", **extra}

        sites = wide.parse_whatsmyname(json.dumps({"sites": [
            site("si"), site("no"), site("duda"), site("miente"), site("ciega"),
            site("citas", cat="dating"), site("Scratch"), site("post", post_body="x"),
        ]}))
        self.assertEqual([s.name for s in sites], ["si", "no", "duda", "miente", "ciega"])
        c = FakeClient({"si.test/ana": "perfil", "no.test/real": "perfil",
                        "duda.test": Response(403), "miente.test": "perfil"})
        r = wide.sweep(c, sites, "ana")
        self.assertEqual(r["found"], [{"site": "si", "url": "https://si.test/ana"}])
        self.assertEqual(self.names(r["absent"]), ["no"])
        self.assertEqual(self.names(r["unclear"]), ["duda", "miente", "ciega"])

    def maigret(self):
        def site(host, **extra):
            return {"urlMain": f"https://{host}.test/", "url": f"https://{host}.test/{{username}}",
                    "checkType": "status_code", "alexaRank": 5, **extra}
        return wide.parse_maigret(json.dumps({
            "engines": {"Foro": {"site": {
                "checkType": "message", "url": "{urlMain}{urlSubpath}/u/{username}",
                "presenseStrs": ['"id":"{username}"'], "absenceStrs": ["nadie"]}}},
            "sites": {
                "codigo": site("codigo"),
                "foro": {"urlMain": "https://foro.test/", "engine": "Foro", "urlSubpath": "/f",
                         "tags": ["es"]},
                "raro": {"urlMain": "https://raro.test", "engine": "Foro"},
                "adulto": site("adulto", tags=["porn"]), "pornalgo": site("x"),
                "apagada": site("apagada", disabled=True),
                "robada": site("robada", headers={"Authorization": "Bearer x"}),
            }}))

    def test_maigret(self):
        sites = self.maigret()
        self.assertEqual([s.name for s in sites], ["codigo", "foro", "raro"])
        c = FakeClient({"codigo.test/ana": "x", "foro.test/f/u/ana": '"id":"ana"',
                        "raro.test": "Comprobando el navegador"})
        r = wide.sweep(c, sites, "ana")
        self.assertEqual(self.names(r["found"]), ["codigo", "foro"])
        self.assertEqual(r["found"][1]["url"], "https://foro.test/f/u/ana")
        self.assertEqual(self.names(r["unclear"]), ["raro"])

    def test_seleccion(self):
        self.assertEqual([s.name for s in wide.choose([], self.maigret())], ["codigo", "foro"])
        self.assertEqual(len(wide.choose([], self.maigret(), everything=True)), 3)


class People(unittest.TestCase):
    def test_tipo_de_dato(self):
        self.assertEqual(kind_of("Ana Ruiz López"), "name")
        self.assertEqual(kind_of("ana_ruiz"), "username")
        self.assertEqual(kind_of("a@example.com"), "email")

    def test_coincidencia_de_nombre(self):
        self.assertTrue(same_person_name("ana ruiz", "Ruiz López, Ana"))
        self.assertTrue(same_person_name("Ana Ruiz", "Ana María Ruiz López"))
        self.assertFalse(same_person_name("Ana Ruiz", "Ana López", None))
        self.assertFalse(same_person_name("Ana Ruiz Gil", "Ana Gil Ruiz"))

    def test_homonimos_no_se_unen(self):
        c = FakeClient({"search/authors": {"docs": [
            {"key": "OL1A", "name": "Ana Ruiz"}, {"key": "OL2A", "name": "Ana Ruiz"},
            {"key": "OL3A", "name": "Eva Gil"}]}})
        r = investigate(c, ["Ana Ruiz"])
        self.assertEqual([len(g["members"]) for g in r.groups], [1, 1])
        self.assertEqual(r.evidence, [])

    def test_nombre_sin_resultados(self):
        c = FakeClient({"wbsearchentities": {"search": []}})
        for name, func in BY_NAME.items():
            self.assertEqual(func(c, "Ana Ruiz"), [], name)

    def test_error_de_wikimedia_no_es_inexistente(self):
        c = FakeClient({"wikidata.org": {"error": {"code": "ratelimited"}}})
        for func, value in ((wikidata, "Q1"), (BY_NAME["wikidata"], "Ana Ruiz")):
            with self.assertRaises(SourceError):
                func(c, value)

    def entity(self, kind):
        def claim(value):
            return [{"mainsnak": {"datavalue": {"value": value}}}]
        return FakeClient({"wbgetentities": {"entities": {"Q1": {
            "labels": {"es": {"value": "Ana"}},
            "claims": {"P31": claim({"id": kind}), "P2037": claim("ana"),
                       "P569": claim("1990")}}}}})

    def test_wikidata_solo_personas(self):
        self.assertIsNone(wikidata(self.entity("Q515"), "Q1"))
        a = wikidata(self.entity("Q5"), "Q1")
        self.assertEqual([c.key for c in a.claims], [("github", "ana")])
        self.assertNotIn("1990", str(a))

    def test_web_solo_rel_me(self):
        c = FakeClient({"ana.example": '<a rel="me" href="https://github.com/ana">yo</a>'
                                       '<a href="https://github.com/otra">amiga</a>'})
        self.assertEqual([x.username for x in web(c, "ana.example").claims], ["ana"])

    def test_web_y_perfil_se_confirman(self):
        c = FakeClient({
            "users/ana/social": [], "github.com/users/ana": {**GITHUB, "blog": "ana.example"},
            "//ana.example": '<link href="https://github.com/ana" rel="me">',
        })
        r = investigate(c, ["ana"])
        self.assertEqual((r.groups[0]["level"], len(r.groups[0]["members"])), ("confirmada", 2))


class EmailLookup(unittest.TestCase):
    def test_cuenta_acreditada_no_se_pierde_si_falla(self):
        c = FakeClient({
            "search/commits": {"items": [{"author": {"login": "ana"},
                                          "commit": {"author": {"email": "ana@example.com"}}}]},
            "github.com/users/ana": Response(403),
        })
        r = investigate(c, ["ana@example.com"])
        self.assertEqual(
            set(r.groups[0]["members"]), {("email", "ana@example.com"), ("github", "ana")}
        )
        self.assertIn("Ficha sin consultar", report.to_text(r))
        self.assertIn("github", [e["source"] for e in r.errors])

    def test_cuenta_no_acreditada_no_se_inventa(self):
        r = investigate(FakeClient({"github.com/users/ana": Response(403)}), ["ana"])
        self.assertNotIn(("github", "ana"), [a.key for a in r.accounts])

    def test_commits_de_github(self):
        def item(login, email):
            return {"author": {"login": login}, "commit": {"author": {"email": email}}}
        c = FakeClient({
            "search/commits": {
                "items": [item("ana", "a@example.com"), item("otro", "b@example.com")]},
            "users/ana/social": [], "github.com/users/ana": GITHUB,
        })
        r = investigate(c, ["a@example.com"], depth=0)
        self.assertEqual(r.groups[0], {"level": "confirmada",
                                       "members": [("email", "a@example.com"), ("github", "ana")]})

    def test_filtraciones_de_varias_fuentes(self):
        c = FakeClient({
            "xposedornot": {"ExposedBreaches": {"breaches_details": [
                {"breach": "Web-Uno", "xposed_date": "2020",
                 "xposed_data": "Names;Passwords", "verified": "Yes"},
                {"breach": "Oculta", "searchable": "No"}]}},
            "haveibeenpwned": [{"Title": "Web Uno", "BreachDate": "2020-02-03",
                                "DataClasses": ["Names", "Phone numbers"], "IsVerified": True}]})
        with patch.dict(os.environ, {"HIBP_API_KEY": "k"}):
            found, errors = lookup(c, "a@example.com")
        self.assertEqual(errors, [])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["date"], "2020-02-03")
        self.assertEqual(found[0]["data"], ["Names", "Passwords", "Phone numbers"])

    def test_fallo_no_es_cero_filtraciones(self):
        with patch.dict(os.environ, clear=True):
            self.assertIsNone(lookup(FakeClient({"xposed": Response(500)}), "a@example.com")[0])


class Network(unittest.TestCase):
    def test_no_consulta_redes_privadas(self):
        for url in ("http://127.0.0.1/", "http://192.168.1.1/", "http://[::1]/",
                    "http://169.254.169.254/", "file:///c:/x"):
            self.assertFalse(is_public(url), url)
        self.assertEqual(Client().get("http://127.0.0.1:1/", public_only=True).status, 0)

    def test_corta_respuestas_interminables(self):
        class Drip:
            def read1(self, _size):
                return b"x"
        self.assertEqual(len(read_text(Drip(), 10, 60)), 10)
        with self.assertRaises(TimeoutError):
            read_text(Drip(), 10**9, 0)


class Limits(unittest.TestCase):
    def test_limite_de_consultas(self):
        c = FakeClient()
        with patch.object(engine, "MAX_JOBS", 3):
            r = investigate(c, ["ana"])
        self.assertEqual((r.checked, len(c.calls)), (3, 3))
        self.assertIn("hilo", [e["source"] for e in r.errors])

    def test_profundidad_cero_no_sigue_enlaces(self):
        c = FakeClient({"url=ana": {"username": "ana", "github_username": "otra"}})
        investigate(c, ["ana"], depth=0)
        self.assertFalse([u for u, *_ in c.calls if "otra" in u])

    def test_listas_no_quedan_a_medias(self):
        with tempfile.TemporaryDirectory() as d, patch.object(wide, "FOLDER", Path(d)):
            with self.assertRaises(SourceError):
                wide.update(FakeClient({"WhatsMyName": {"sites": []}, "maigret": Response(500)}))
            self.assertFalse(wide.ready())
            wide.update(FakeClient({"WhatsMyName": {"sites": []},
                                    "maigret": {"sites": {}, "engines": {}}}))
            self.assertTrue(wide.ready())
            self.assertEqual(len(list(Path(d).iterdir())), 2)


class CommandLine(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        client = FakeClient()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args), client)
        return code, out.getvalue(), err.getvalue(), client

    def test_guarda_informes(self):
        with tempfile.TemporaryDirectory() as d:
            page, data = Path(d, "a.html"), Path(d, "a.json")
            args = ("--html", str(page), "--json", str(data))
            code, out, _, _ = self.run_cli("buscar", "ana", *args)
            self.assertEqual(code, 0)
            self.assertIn("ana", out)
            self.assertIn("Content-Security-Policy", page.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(data.read_text(encoding="utf-8"))["seeds"], ["ana"])

    def test_carpeta_inexistente_falla_antes_de_buscar(self):
        code, _, err, client = self.run_cli("buscar", "ana", "--html", "no/existe/a.html")
        self.assertEqual((code, client.calls), (1, []))
        self.assertIn("no existe la carpeta", err)

    def test_amplio_sin_listas(self):
        with tempfile.TemporaryDirectory() as d, patch.object(wide, "FOLDER", Path(d)):
            code, _, err, _ = self.run_cli("buscar", "ana", "--amplio")
        self.assertEqual(code, 1)
        self.assertIn("hilo actualizar", err)


class Output(unittest.TestCase):
    def test_muestra_solo_pruebas_necesarias(self):
        c = FakeClient({
            "users/ana/social": [], "github.com/users/ana": {**GITHUB, "blog": "https://dev.to/ana"},
            "url=ana": {"username": "ana", "name": "Ana Ruiz", "github_username": "ana"},
        })
        r = investigate(c, ["ana"])
        self.assertEqual(len(r.evidence), 2)
        _, members = report.split(r)[0][0]
        self.assertEqual([e.level for e in report.inside(r, members)], ["confirmada"])

    def test_limpia_texto_remoto(self):
        self.assertEqual(clean("a\x1b[31m<b>b</b>\u202ec"), "a [31m b c")

    def test_html_escapa(self):
        bad = {**GITHUB, "name": 'Ana & "x" < y', "blog": "javascript://alert(1)"}
        r = investigate(FakeClient({"users/ana/social": [], "github.com/users/ana": bad}), ["ana"])
        page = report.to_html(r)
        self.assertIn("Ana &amp; &quot;x&quot; &lt; y", page)
        self.assertNotIn('href="javascript', page)
        json.loads(report.to_json(r))
        self.assertIn("github", report.to_text(r))


if __name__ == "__main__":
    unittest.main()
