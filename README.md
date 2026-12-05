# comic-finder — scraper de catálogo de Whakoom

Scraper educado del catálogo público de [Whakoom](https://www.whakoom.com): editoriales,
series/ediciones, novedades semanales y tu propia colección. Guarda todo en SQLite y exporta a JSON.

**Lo que este scraper NO hace:** no pide `/comics/`, porque `robots.txt` lo prohíbe
(`Disallow: /comics/`). El cliente consulta `robots.txt` al arrancar y se niega a pedir
cualquier ruta bloqueada (`RobotsDenied`), además de una blocklist propia por si el archivo
cambia.

El comando `collection` sí lee un perfil público concreto (el tuyo, o uno para el que tengas
permiso) y guarda las series y los cómics que aparecen en su Comicteca. Aunque los enlaces
visibles apunten a `/comics/`, **esas páginas nunca se descargan**: solo se extrae el enlace,
el título, el número y la portada que el listado del perfil ya muestra.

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

# Tu colección: series de la Comicteca y cada cómic que tienes dentro
# (usa solo tu perfil o uno con permiso explícito)
.venv/bin/python -m scraper collection largowinch
.venv/bin/python -m scraper collection largowinch --max-series-pages 1

# Portadas de tu colección, una por cómic, nombradas con su identificador
.venv/bin/python -m scraper images largowinch --size large
.venv/bin/python -m scraper images largowinch --size medium

# Una editorial completa, por tandas y sin prisa (reanudable)
.venv/bin/python -m scraper --polite publisher 2 norma_editorial --with-editions --max-editions 200
.venv/bin/python -m scraper --polite publisher-covers 2 --size large --limit 500

# Novedades (y meses concretos que aparezcan en la propia página)
.venv/bin/python -m scraper newtitles /newtitles /newtitles/202611 /newtitles/upcoming

# Descubrir ediciones/editoriales desde /explore (56 ediciones por página)
.venv/bin/python -m scraper seed --pages 2
.venv/bin/python -m scraper seed --pages 2 --with-publishers

# Consultar y exportar
.venv/bin/python -m scraper stats
.venv/bin/python -m scraper export data/export.json

# API local de solo lectura (no scrapea; sirve lo que ya está en data/)
.venv/bin/python -m scraper api
.venv/bin/python -m scraper api --port 9000 --api-key mi-clave
.venv/bin/python -m scraper api --cors-origin http://localhost:5173
```

Flags globales: `--polite`, `--delay 3` (segundos entre páginas), `--jitter 2`
(añade 0–2 s aleatorios a cada espera), `--pause-every 50 --pause-seconds 60`
(descanso largo cada N peticiones), `--max-requests 500` / `--max-minutes 30`
(termina la tanda limpiamente), `--db ruta.db`, `--refresh` (ignora caché),
`--no-cache`, `--quiet`.

## Qué se extrae

| Tabla | Campos |
|---|---|
| `publishers` | `id`, `slug`, `name`, `comics_total`, `collections_total` |
| `editions` | `id`, `publisher_id`, `slug`, `title`, `edition_type`, `status`, `issue_count`, `language`, `rating`, `votes`, `owners`, `cover_url`, `about`, `synopsis`, `authors` (JSON), `url`, `detail_fetched_at` (marca de ficha ya parseada) |
| `issues` | `code`, `edition_id`, `edition_slug`, `title`, `number`, `cover_url`, `release_format`, `release_section`, `sources` |
| `collection_editions` | `profile`, `edition_id`, `edition_slug`, `title`, `owned_count` (el "Tiene N"), `fetched_items`, `cover_url`, `url` |
| `collection_items` | `profile`, `code`, `edition_id`, `edition_slug`, `comic_slug`, `series_title`, `title`, `number`, `cover_url`, `url` |
| `collection_images` | `profile`, `code`, `size`, `file`, `bytes`, `image_url` (una fila por cómic y tamaño; `profile='catalog'` para portadas de catálogo) |
| `crawl_log` | última respuesta por URL (ok / not-found / robots-denied / error) |

Los ids numéricos son claves primarias; los slugs son atributos que pueden cambiar.
`issues` se alimenta de las portadas listadas en las ediciones y de `/newtitles`; cuando el
slug de una edición es inequívoco, el release se enlaza automáticamente a su edición.

## Portadas descargadas

`images` baja las portadas al CDN estático (`i1.whakoom.com`), separadas por tamaño y
nombradas con el identificador del cómic:

```
data/images/large/wILO7.jpg        # código Whakoom = nombre del archivo
data/images/large/MAvB7.jpg
data/images/index-large.csv        # code, file, bytes, image_url, serie, título, número, URL
```

- El nombre del archivo es siempre el `code` (el mismo de `/comics/<code>/...`), así que la
  foto se puede cruzar con la base de datos sin ambigüedad.
- `--size` acepta `large` (por defecto), `medium`, `small` y `thumb`. Cada tamaño vive en su
  propia carpeta y en su propia fila de `collection_images`, de modo que puedes generar los
  demás más tarde sin pisar los ya bajados.
- Es reanudable: si un archivo ya está en disco, se omite; `--refresh` fuerza a repetir.
- Se valida que la respuesta sea realmente una imagen (JPEG/PNG/WebP) y que el host sea el
  CDN; las páginas de error HTML de Cloudflare se rechazan.
- `--image-delay` controla la espera entre imágenes (0,5 s por defecto).

## Descargar una editorial completa sin sobrecargar el sitio

Una editorial grande (Norma tiene ~3.100 series y ~12.000 cómics) se baja en
**tandas pequeñas y reanudables**, no de una sola vez. Cada ejecución:

- espera `--delay` segundos entre páginas (5 s con `--polite`) y 0,5–2 s entre
  portadas;
- suma un jitter aleatorio para no parecer un metrónomo;
- descansa `--pause-seconds` cada `--pause-every` peticiones (60 s cada 50 con
  `--polite`);
- se detiene sola al llegar a `--max-requests`, `--max-minutes` o
  `--max-editions`, sin marcar error: es una pausa planificada;
- respeta `Retry-After` y aplica backoff exponencial ante 403/429/5xx;
- reutiliza la caché de páginas y los archivos ya bajados; al repetir el mismo
  comando continúa donde quedó (`--refresh` solo si quieres repetir).

```bash
# 1) Catálogo de la editorial: páginas /all + fichas de series pendientes.
#    Cada corrida abre como máximo 200 series nuevas y para.
.venv/bin/python -m scraper --polite publisher 2 norma_editorial --with-editions --max-editions 200

# Repite comando las veces que haga falta. Es idempotente: las series ya
# abiertas se omiten (se marcan en `editions.detail_fetched_at` al parsear la
# ficha, tengan o no sinopsis) y las páginas /all salen de caché.
# Si mejoras el parser y quieres reabrir fichas ya visitadas, añade --refresh:
# eso sí vuelve a pedirlas al sitio, así que úsalo con pocas series o con
# --max-editions pequeño.

# 2) Portadas de todos los cómics guardados de esa editorial, por tandas.
.venv/bin/python -m scraper --polite publisher-covers 2 --size large --limit 500

# Repite hasta que diga "nothing to do". El índice local queda en
# data/images/publisher-2-large.csv
```

Las portadas de catálogo se registran con el perfil interno `catalog` en
`collection_images` (no pertenecen a tu colección) y la API las sirve igual en
`/api/v1/comics/<code>/cover`.

Preset `--polite`: 5 s entre páginas, 2 s entre imágenes, jitter de 0–2 s,
descanso de 60 s cada 50 peticiones y 500 peticiones por tanda. Cualquier flag
explícito lo sobrescribe, por ejemplo `--polite --delay 8 --max-requests 200`.

**Alcance real:** la ficha pública de una serie solo enlaza una parte de sus
números (p. ej. 11 de 48). Sin sesión no se puede pedir `/todos`, así que
`publisher` guarda las series y los cómics que el HTML público muestra; no
inventa los que faltan. Para el detalle completo haría falta autorización de
Whakoom.

## API local

`api` levanta un servidor HTTP de **solo lectura** sobre `data/comics.db` y las portadas ya
descargadas. No scrapea, no consulta Whakoom y **no devuelve ninguna URL de Whakoom**: la
respuesta solo contiene datos y rutas locales. Si una portada no se ha descargado, la API
responde 404 con los tamaños que sí existen; no redirige al CDN.

```bash
.venv/bin/python -m scraper api                 # http://127.0.0.1:8000
.venv/bin/python -m scraper api --port 9000     # otro puerto
```

Documentación interactiva (OpenAPI): http://127.0.0.1:8000/docs

El contrato completo (campos, tipos, errores y autenticación) está en
[`docs/openapi.json`](docs/openapi.json), legible sin levantar el servidor. Se genera desde
`scraper/api.py` y `scraper/schemas.py`; no lo edites a mano. Tras cambiar la API:

```bash
.venv/bin/python -m scraper openapi
```

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/v1/health` | Estado y conteos de la base |
| GET | `/api/v1/comics/{code}` | Cómic con serie, autoras, release, estado de propiedad y portada |
| GET | `/api/v1/comics` | Lista buscable/paginable: `q`, `edition_id`, `publisher_id`, `profile`, `owned`, `page`, `page_size` |
| POST | `/api/v1/comics/batch` | `{"codes": ["AAA1", "BBB2"]}` → `items` + `missing` (máx. 100) |
| GET | `/api/v1/editions/{id}` | Serie/edición con su lista de cómics |
| GET | `/api/v1/publishers/{id}` | Editorial con sus ediciones |
| GET | `/api/v1/collection?profile=` | Series de una colección guardada |
| GET | `/api/v1/collection/comics?profile=` | Cómics de una colección, paginados |
| GET | `/api/v1/comics/{code}/cover?size=` | Imagen local (`large`, `medium`, `small`, `thumb`) |

Notas de contrato:

- `cover.url` es una ruta relativa de la propia API (`/api/v1/comics/<code>/cover?size=...`);
  `available_sizes` y `bytes` describen lo que hay en disco. Sin `size`, se sirve el tamaño
  mayor disponible.
- Las imágenes se sirven con `ETag` y `Cache-Control`; `If-None-Match` responde 304.
- `GET /api/v1/comics` recorre el catálogo local (`issues`) y lo combina con la colección,
  así que incluye cómics no poseídos con `owned: false` cuando están en la base.
- Por defecto escucha solo en `127.0.0.1`. Para exigir token:
  `--api-key <clave>` o `COMIC_FINDER_API_KEY`; entonces hay que enviar
  `Authorization: Bearer <clave>` (excepto en `/api/v1/health` y `/docs`).
- CORS desactivado por defecto; se habilita con `--cors-origin` (repetible).
- Cada request abre su propia conexión SQLite de solo lectura lógica; no hay escrituras ni
  caché en memoria.

Ejemplo:

```bash
curl -s http://127.0.0.1:8000/api/v1/comics/WM2L7 | python -m json.tool
curl -s -H "Authorization: Bearer mi-clave" \
     "http://127.0.0.1:8000/api/v1/collection?profile=largowinch"
curl -s -o cover.jpg \
     "http://127.0.0.1:8000/api/v1/comics/WM2L7/cover?size=large"
```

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
- La Comicteca de un perfil (`/{usuario}/collection`) enseña 30 series y pagina con
  `POST /pwkws.asmx/PProfilePage` y JSON `{"m": <modo>, "p": <página>}`; `ExtraInfo` es la
  página siguiente (`null` al terminar). Modo inicial `0`.
- Dentro de una serie (`/{usuario}?e=<edition_id>`) los cómics concretos que posee el usuario
  se paginan con `POST /pwkws.asmx/EditionPage` y JSON `{"e": <edition_id>, "p": <página>,
  "m": 2, "o": 0}`; `ExtraInfo` vale `"0"` en la última página. Son 50 por página.
- Esos POST responden **500** si no se envía un `Referer` del mismo sitio; el cliente manda
  la URL del perfil desde la que se pagina.
- Los números de cómic pueden ser decimales (`#22.1`, `#5.5`); el parser los acepta y los
  guarda como número real.
- Las portadas están en `i1.whakoom.com`, cuyo `robots.txt` responde 404 (sin
  restricciones). El cliente lo consulta igualmente y aplica el mismo gate.
- El CDN sirve el mismo archivo en `/thumb/`, `/small/`, `/medium/` y `/large/`; las listas
  enlazan `/small/` (cómics) y `/thumb/` (series).
- `robots.txt` no bloquea `/pwkws.asmx/`, `/largowinch` ni `/largowinch/collection`; el crawl
  pasa igualmente por el gate de robots antes de cada GET y cada POST.
- El servidor responde **406** si el header `Accept` no incluye `*/*`; el cliente ya lo envía.
- Cloudflare delante: UA identificable, 2 s de espera, backoff exponencial y caché en disco.

## Límites legales y éticos

- Revisa los Términos de Uso (enlace del pie de página) antes de un crawl masivo.
- `collection` está pensado para **tu propio perfil** o uno con permiso explícito. No lo uses
  para recolectar colecciones de terceros.
- La colección, la base de datos y las portadas viven en `data/`, que está en `.gitignore`;
  no se publican. Las portadas siguen siendo material con derechos de autor: úsalas solo
  para tu uso personal y no las redistribuyas.
- La API está pensada para tu red local o tu propia app: escucha en `127.0.0.1` por defecto
  y expone únicamente lo que hay en `data/`. Si la abres a internet, usa `--api-key` y un
  proxy con TLS; no redistribuyas las portadas.
- No se scrapea contenido tras login ni se piden páginas `/comics/`.
- Para el detalle por número (ISBN, EAN, fecha) hace falta autorización de Whakoom o una
  API oficial: esa información vive en `/comics/`, la ruta bloqueada. Lo que guarda
  `collection` es solo lo que el listado público del perfil ya muestra.

## Tests

```bash
.venv/bin/python -m pytest -q
```

Los fixtures de `tests/fixtures/` son copias reales de páginas públicas usadas para validar
selectores. Los de perfil (`profile_series.html`, `profile_comics.html`) son sintéticos, con
ids y títulos inventados, para no versionar datos de una colección personal.

## Estructura

```
scraper/
  config.py     # UA, delay, rutas, blocklist
  robots.py     # gate de robots.txt
  fetcher.py    # requests + rate limit + reintentos + caché + robots
  images.py     # descarga de portadas del CDN, reanudable
  parsers.py    # selectores de publisher / edición / novedades / explore / perfil
  db.py         # SQLite (upserts idempotentes, enlace de releases)
  crawler.py    # orquestación
  queries.py    # modelos de lectura de la API (solo datos locales)
  api.py        # FastAPI de solo lectura + portadas locales
  schemas.py    # modelos de respuesta (fuente de docs/openapi.json)
  cli.py        # python -m scraper
tests/
  test_parsers.py
  test_db.py
  test_fetcher.py
  test_images.py
  test_api.py
  test_openapi.py
```
