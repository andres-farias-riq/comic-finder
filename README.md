# comic-finder — scraper de catálogo de Whakoom

Scraper educado del catálogo público de [Whakoom](https://www.whakoom.com): editoriales,
series/ediciones, novedades semanales y listas populares. Guarda todo en SQLite y exporta a JSON.

**Lo que este scraper NO hace:** no pide `/comics/`, porque `robots.txt` lo prohíbe
(`Disallow: /comics/`). Tampoco toca colecciones ni listas personales de usuarios. El cliente
consulta `robots.txt` al arrancar y se niega a pedir cualquier ruta bloqueada (`RobotsDenied`),
además de una blocklist propia por si el archivo cambia.

## Requisitos

- Python 3.11+ (probado con 3.15)
- Conexión a internet

## Instalación

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Uso

```bash
# ¿Qué está permitido? (consulta robots.txt real)
.venv/bin/python -m scraper robots-check /comics/abc/serie/1 /ediciones/399983/attack_on_titan

# Una edición/serie concreta
.venv/bin/python -m scraper edition 399983 attack_on_titan-rustica_con_solapas

# Una editorial: ficha + listado completo paginado (?_p=2, ?_p=3, ...)
.venv/bin/python -m scraper publisher 15389 ovni_press
.venv/bin/python -m scraper publisher 15389 ovni_press --max-pages 3 --with-editions

# Novedades (y meses concretos que aparezcan en la propia página)
.venv/bin/python -m scraper newtitles /newtitles /newtitles/202611 /newtitles/upcoming

# Descubrir ediciones/editoriales desde /explore (56 ediciones por página)
.venv/bin/python -m scraper seed --pages 2
.venv/bin/python -m scraper seed --pages 2 --with-publishers

# Consultar y exportar
.venv/bin/python -m scraper stats
.venv/bin/python -m scraper export data/export.json
```

Flags globales: `--delay 3` (segundos entre requests), `--db ruta.db`, `--refresh`
(ignora caché), `--no-cache`, `--quiet`.

## Qué se extrae

| Tabla | Campos |
|---|---|
| `publishers` | `id`, `slug`, `name`, `comics_total`, `collections_total` |
| `editions` | `id`, `publisher_id`, `slug`, `title`, `edition_type`, `status`, `issue_count`, `language`, `rating`, `votes`, `owners`, `cover_url`, `about`, `synopsis`, `authors` (JSON), `url` |
| `issues` | `code`, `edition_id`, `edition_slug`, `title`, `number`, `cover_url`, `release_format`, `release_section`, `sources` |
| `crawl_log` | última respuesta por URL (ok / not-found / robots-denied / error) |

Los ids numéricos son claves primarias; los slugs son atributos que pueden cambiar.
`issues` se alimenta de las portadas listadas en las ediciones y de `/newtitles`; cuando el
slug de una edición es inequívoco, el release se enlaza automáticamente a su edición.

## Hallazgos verificados del sitio (2026-12-02)

- `robots.txt`: `Disallow: /comics/`, `/editcomic.aspx`, `/editedition.aspx`, `/p/tos`,
  `/p/privacy`, `/p/cookies`, `/p/ncopyright`, `/p/conditions_raffle`.
- HTML server-rendered (ASP.NET); no hace falta navegador headless.
- No hay `sitemap.xml` (404), ni buscador público (`/search` → 302 a login), ni
  directorio `/publishers` público (302 a login). Los ids de editorial se descubren
  desde las páginas de edición (`/explore`, `/newtitles`).
- `/ediciones/{id}/{slug}/todos` (todos los números) exige sesión: redirige a `/login`.
  La ficha pública solo muestra un resumen truncado de las portadas
  (p. ej. 11 de 34 en *Attack on Titan*), así que `issue_count` es exacto pero
  `issues` puede quedar incompleto sin login.
- Paginación de editorial: `/publisher/{id}/{slug}/all?_p=N` (30 ediciones por página).
- `/explore?page=N` (56 por página).
- El servidor responde **406** si el header `Accept` no incluye `*/*`; el cliente ya lo envía.
- Cloudflare delante: UA identificable, 2 s de espera, backoff exponencial y caché en disco.

## Límites legales y éticos

- Revisa los Términos de Uso (enlace del pie de página) antes de un crawl masivo.
- No se almacenan datos personales (`/{usuario}/collection`, `/{usuario}/wanted`).
- No se scrapea contenido tras login.
- Para el detalle por número (ISBN, EAN, fecha) hace falta autorización de Whakoom o una
  API oficial: esa información vive en `/comics/`, la ruta bloqueada.

## Tests

```bash
.venv/bin/python -m pytest -q
```

Los fixtures de `tests/fixtures/` son copias reales de las páginas usadas para validar selectores.

## Estructura

```
scraper/
  config.py     # UA, delay, rutas, blocklist
  robots.py     # gate de robots.txt
  fetcher.py    # requests + rate limit + reintentos + caché + robots
  parsers.py    # selectores de publisher / edición / novedades / explore
  db.py         # SQLite (upserts idempotentes, enlace de releases)
  crawler.py    # orquestación
  cli.py        # python -m scraper
tests/
  test_parsers.py
  test_db.py
```
