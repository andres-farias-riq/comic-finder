# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A polite scraper for Whakoom's public comic catalogue (publishers, editions, new releases, one user's own collection), storing into SQLite, plus a read-only local API over that data. Code and comments are in English; the README and some CLI log messages are in Spanish.

## Commands

Requires Python 3.11+.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

.venv/bin/python -m pytest -q                                      # all tests (offline)
.venv/bin/python -m pytest tests/test_parsers.py::test_parse_publisher   # one test

.venv/bin/python -m scraper --help                                 # CLI
.venv/bin/python -m scraper --polite publisher 2 norma_editorial --with-editions --max-editions 200
.venv/bin/python -m scraper api                                    # http://127.0.0.1:8000/docs
.venv/bin/python -m scraper openapi                                # regenerate docs/openapi.json
```

There is no build step and no linter or formatter configured.

Global flags (`--polite`, `--delay`, `--max-requests`, `--db`, `--refresh`, `--no-cache`, ...) go **before** the subcommand; `--image-delay`, `--size` and `--limit` go after it. Defaults come from `COMIC_FINDER_*` environment variables in `scraper/config.py`.

README.md documents every subcommand, the API endpoints, and the verified behaviour of the site (pagination endpoints, required headers, login-only pages). Read its "Hallazgos verificados del sitio" section before changing the fetcher, crawler or parsers.

## Hard constraints

These are the point of the project, not incidental behaviour:

- **Never request `/comics/` pages** (or the edit pages). `robots.txt` disallows them. `/comics/<code>/...` links are parsed out of other pages for their code, title, number and cover, but never followed. `config.BLOCKED_PATH_PREFIXES` enforces this independently of `robots.txt`; don't weaken either gate.
- Every outgoing request, GET or POST, goes through `PoliteFetcher` (HTML/JSON) or `ImageDownloader` (CDN only, `config.IMAGE_HOSTS`), which apply robots, rate limiting and backoff.
- No scraping behind login. `collection` is only for the operator's own profile or one with permission.
- **The API never contacts Whakoom and never returns Whakoom URLs.** `queries.py` builds responses field by field for this reason; don't pass DB rows through, since they carry `url` and `cover_url`.
- `data/` (DB, page cache, covers) is gitignored and must stay unpublished. Test fixtures for profile pages are synthetic; don't commit real collection data.

## Architecture

Scrape path: `cli.py` → `crawler.py` → `fetcher.py` (+ `robots.py`) → `parsers.py` → `db.py`. Cover downloads skip the crawler: `cli.py` takes targets from `Store` and drives `images.py`. Serve path: `api.py` → `queries.py` → `db.py` + files on disk.

**Resumability.** Large crawls run as repeated bounded batches of the same command, so every path must be idempotent:

- `BudgetReached` is a planned stop, not a failure. It subclasses `FetchError`, so catch it first.
- `editions.detail_fetched_at` is what lets a bulk run skip finished editions. It is also set on an unknown layout so the run advances; `--refresh` reopens.
- The page cache (`data/cache/`) never expires; only `--refresh` re-requests.
- Upserts use `COALESCE`, so a sparse stub (from a list page) never erases detail fields, and `NULL` cannot overwrite a value.
- `collection_items` rows are deleted as stale only when that edition's pagination completed.
- Images count as done if the recorded file exists on disk.

**Linking.** Numeric ids are primary keys; slugs can change. Releases from `/newtitles` have no edition id and are attached afterwards by `Store.link_issues_by_slug()` (only when the slug is unambiguous), called at the end of each crawl in `cli.py`.

**Covers.** Files are `data/images/<size>/<code>.<ext>`, `code` being the identifier shared with the DB. Catalogue covers are recorded in `collection_images` under the pseudo-profile `catalog`; the API also finds files on disk that have no row.

## API contract

`docs/openapi.json` is the contract; read it to consume the API. It is generated from `api.py` and `schemas.py`: after changing either (or fields in `queries.py`), regenerate it, or `tests/test_openapi.py` fails. Responses are filtered through the models in `schemas.py`, so a new field in `queries.py` is silently dropped until it is added there.

## Gotchas

- `Store()` is not read-only: the constructor runs the schema script and a migration `UPDATE`. The API opens one per request.
- That migration matches `crawl_log.url` against `/ediciones/<id>/...` paths, so changing what `Crawler._get` logs affects it.
- Schema changes need a step in `Store._migrate()`; `CREATE TABLE IF NOT EXISTS` won't alter existing databases.
- Pacing/budget logic is duplicated between `fetcher.py` and `images.py`, and on-disk cover lookup between `api.py` and `queries.py`. Change both copies.
- Parser selectors are validated against `tests/fixtures/` (real public pages, except the two `profile_*.html`). When the site's markup changes, update the fixture along with the parser.
