# Hilo

Herramienta OSINT que une usuarios, emails, nombres y filtraciones en un solo
informe, y explica **por qué** cree que dos cuentas son de la misma persona.

Que dos cuentas compartan nombre de usuario, o que dos personas se llamen igual,
no demuestra nada. Hilo solo une si hay pruebas; el resto aparece aparte.

## Uso

Necesita Python 3.10 o posterior y ninguna otra dependencia.

```
pip install .
hilo buscar usuario
hilo buscar "Josiah Carberry"
hilo buscar usuario "Nombre Apellido" persona@example.com --html informe.html --json informe.json
hilo actualizar
hilo buscar usuario --amplio
hilo password
hilo fuentes
```

Sin instalar: `python -m hilo buscar usuario`.

| Opción | Para qué |
|---|---|
| `--html`, `--json` | Guardar el informe |
| `--profundidad N` | Saltos entre cuentas enlazadas, de 0 a 4 (2 por defecto) |
| `--amplio` | Buscar el usuario en unas 2.800 webs: las más conocidas y las españolas |
| `--todo` | Lo mismo con la lista entera, unas 28.000. Es lento y consulta muchos foros pequeños |

Las dos últimas necesitan ejecutar antes `hilo actualizar`, que descarga en
`~/.hilo` las listas de [WhatsMyName](https://github.com/WebBreacher/WhatsMyName)
(CC BY-SA 4.0) y [Maigret](https://github.com/soxoj/maigret) (MIT), unos 11 MB.

| Variable de entorno | Para qué |
|---|---|
| `GITHUB_TOKEN` | Opcional: más consultas a GitHub, que sin token limita a 60 por hora |
| `HIBP_API_KEY` | Opcional: añade Have I Been Pwned (clave de pago) a las filtraciones |

## Fuentes

- **Usuario (34):** GitHub, GitLab, Codeberg, Gitea, Keybase, Hacker News,
  Lobsters, dev.to, Medium, Hugging Face, npm, RubyGems, crates.io, Docker Hub,
  Launchpad, Codeforces, HackerOne, WordPress.org, Wikimedia, Internet Archive,
  Open Library, Gravatar, Disqus, Bluesky, Mastodon, Telegram, YouTube,
  SoundCloud, Patreon, Steam, Minecraft, Speedrun, Lichess y Chess.com.
- **Nombre (7):** ORCID, OpenAlex, Semantic Scholar, Wikidata, Open Library,
  GitHub y Stack Overflow. Hasta 5 candidatos de cada una.
- **Email (3):** Gravatar, commits de GitHub y claves PGP.
- **Filtraciones:** XposedOrNot, sin clave, y Have I Been Pwned.
- **Webs personales** enlazadas en los perfiles: solo sus enlaces `rel="me"`.
- **A mano:** el informe HTML y el JSON incluyen búsquedas preparadas para las
  redes que no admiten consultas automáticas, como LinkedIn, X o Instagram.

## Cómo decide

| Nivel | Prueba | ¿Une cuentas? |
|---|---|---|
| Confirmada | Verificada por la plataforma, enlace mutuo o mismo email (hash de Gravatar) | Sí |
| Probable | Un perfil declara al otro, Wikidata los relaciona, o comparten web, email visible o cuenta declarada | Sí |
| Posible | Mismo nombre completo | No, solo avisa |

«Probable» puede fallar: cualquiera puede enlazar el perfil de otra persona.
Revisa las pruebas antes de sacar conclusiones.

Si se da un email, la parte anterior a la `@` se prueba como nombre de usuario,
pero solo como hipótesis. Si una fuente falla, el informe lo dice en vez de dar la
cuenta por inexistente.

En el barrido amplio, cada acierto se repite con un nombre inventado y cada «no»
con una cuenta que sí existe. Las webs que fallan esa prueba salen como «sin
respuesta clara», con enlace para abrirlas a mano.

Ningún informe es completo: hay redes cerradas, perfiles privados y datos que
nunca se publicaron. Cada búsqueda se detiene a las 400 consultas.

## Qué no hace

- No busca ni muestra contraseñas de otras personas. `hilo password` comprueba
  una tuya y solo envía los 5 primeros caracteres de su hash SHA-1.
- No busca domicilios, ubicaciones, teléfonos ni familiares, ni usa
  reconocimiento facial.
- No inicia sesión, no esquiva bloqueos y no usa formularios de registro ni de
  recuperación de contraseña, que además avisarían al titular.
- El barrido amplio omite webs de citas, contenido adulto, salud, religión y
  política, y las usadas sobre todo por menores.

## Uso responsable

Úsalo con tu propia huella, con permiso o con otra base legítima. Reunir datos
públicos de una persona también es tratar datos personales y puede estar sujeto
al RGPD. No lo uses para acosar, suplantar o localizar a nadie.

Los datos que buscas se envían a las fuentes consultadas. El email va como hash a
Gravatar y completo a GitHub, al servidor de claves de Ubuntu, a XposedOrNot y, si
pones la clave, a Have I Been Pwned.

## Añadir una fuente

Escribe una función en `hilo/usernames.py`:

```python
@BY_USERNAME("ejemplo")
def ejemplo(client, user):
    d = fetch(client, f"https://ejemplo.com/api/{quote(user)}")
    if not d:
        return None
    return Account("ejemplo", d["user"], d["url"], d.get("name"))
```

Devuelve `None` solo si la cuenta no existe. Si no se puede saber, lanza
`SourceError`. Añade una cuenta conocida a `tests/live_sources.py` y ejecuta:

```
python -m unittest discover tests
python tests/live_sources.py
```

El segundo consulta internet y comprueba que cada fuente distingue una cuenta
real de una inventada.

## Licencia

MIT
