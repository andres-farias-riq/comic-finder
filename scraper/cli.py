"""Command line entry point: python -m scraper <command> ..."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import config
from .crawler import Crawler
from .db import Store
from .fetcher import BudgetReached, FetchError, NotFound, PoliteFetcher, RobotsDenied
from .images import ImageDownloader, with_size

# `--polite` preset. Any explicit flag overrides its value.
POLITE_PRESET = {
    "delay": config.POLITE_DELAY_SECONDS,
    "jitter": config.POLITE_JITTER_SECONDS,
    "pause_every": config.POLITE_PAUSE_EVERY_REQUESTS,
    "pause_seconds": config.POLITE_PAUSE_SECONDS,
    "max_requests": config.POLITE_MAX_REQUESTS_PER_RUN,
    "max_minutes": 0.0,
    "image_delay": config.POLITE_IMAGE_DELAY_SECONDS,
}


def _setting(args, name: str, default):
    """Resolve a politeness setting: explicit flag > --polite preset > default."""
    value = getattr(args, name, None)
    if value is not None:
        return value
    if getattr(args, "polite", False):
        return POLITE_PRESET[name]
    return default


def _add_pacing_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--polite", action="store_true",
        help="conservative preset: 5 s between pages (2 s images), jitter, "
             "60 s rest every 50 requests, 500 requests per run",
    )
    parser.add_argument("--delay", type=float, default=None,
                        help=f"seconds between page requests (default: {config.RATE_LIMIT_SECONDS})")
    parser.add_argument("--jitter", type=float, default=None,
                        help="add a random 0..N seconds to every wait (default: 0)")
    parser.add_argument("--pause-every", type=int, default=None,
                        help="rest --pause-seconds every N requests (default: off)")
    parser.add_argument("--pause-seconds", type=float, default=None,
                        help=f"length of the periodic rest (default: {config.PAUSE_SECONDS:g})")
    parser.add_argument("--max-requests", type=int, default=None,
                        help="stop cleanly after N HTTP requests; run again to continue")
    parser.add_argument("--max-minutes", type=float, default=None,
                        help="stop cleanly after N minutes; run again to continue")



def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scraper",
        description="Scraper for Whakoom's public, robots-allowed catalogue pages.",
    )
    parser.add_argument("--db", default=str(config.DB_PATH), help="SQLite file (default: data/comics.db)")
    parser.add_argument("--refresh", action="store_true", help="ignore the disk cache")
    parser.add_argument("--no-cache", action="store_true", help="do not read or write the disk cache")
    parser.add_argument("--quiet", action="store_true")
    _add_pacing_flags(parser)

    sub = parser.add_subparsers(dest="command", required=True)

    publisher = sub.add_parser("publisher", help="crawl one publisher and its edition list")
    publisher.add_argument("id", type=int)
    publisher.add_argument("slug")
    publisher.add_argument("--with-editions", action="store_true",
                           help="also fetch every edition detail page")
    publisher.add_argument("--max-pages", type=int, default=None,
                           help="limit /all pagination (default: until the last page)")
    publisher.add_argument("--max-editions", type=int, default=None,
                           help="open at most N edition pages this run (default: all pending)")

    cover_publisher = sub.add_parser(
        "publisher-covers",
        help="download covers for every stored comic of a publisher",
    )
    cover_publisher.add_argument("publisher_id", type=int)
    cover_publisher.add_argument("--size", choices=config.IMAGE_SIZES, default="large",
                                 help="cover size (default: large)")
    cover_publisher.add_argument("--image-delay", type=float, default=None,
                                 help=f"seconds between images (default: {config.IMAGE_DELAY_SECONDS:g})")
    cover_publisher.add_argument("--limit", type=int, default=None,
                                 help="download at most N images this run")

    edition = sub.add_parser("edition", help="crawl one edition/series page")
    edition.add_argument("id", type=int)
    edition.add_argument("slug")

    newtitles = sub.add_parser("newtitles", help="crawl /newtitles (and optional month pages)")
    newtitles.add_argument("paths", nargs="*", default=["/newtitles"],
                           help="e.g. /newtitles /newtitles/202611 /newtitles/upcoming")

    collection = sub.add_parser(
        "collection",
        help="export a public profile's collection (only your own, or with permission)",
    )
    collection.add_argument("username", help="profile slug, e.g. 'largowinch'")
    collection.add_argument("--max-series-pages", type=int, default=None,
                            help="limit the series list (default: all pages)")

    images = sub.add_parser(
        "images",
        help="download cover images for a stored collection (named by comic code)",
    )
    images.add_argument("username", help="profile slug, e.g. 'largowinch'")
    images.add_argument("--size", choices=config.IMAGE_SIZES, default="large",
                        help="cover size to download (default: large)")
    images.add_argument("--image-delay", type=float, default=None,
                        help=f"seconds between image requests (default: {config.IMAGE_DELAY_SECONDS:g})")

    seed = sub.add_parser("seed", help="discover editions and publishers from /explore")
    seed.add_argument("--pages", type=int, default=1)
    seed.add_argument("--no-editions", action="store_true",
                      help="only store edition stubs, do not open each edition page")
    seed.add_argument("--with-publishers", action="store_true",
                      help="crawl the publishers discovered along the way")

    sub.add_parser("stats", help="row counts")
    sub.add_parser("robots-check", help="print whether given paths are allowed").add_argument(
        "paths", nargs="+"
    )

    export = sub.add_parser("export", help="dump the database to JSON")
    export.add_argument("output", nargs="?", default="data/export.json")

    openapi = sub.add_parser("openapi", help="write the API's OpenAPI document")
    openapi.add_argument("output", nargs="?", default="docs/openapi.json")

    api = sub.add_parser("api", help="serve the read-only local API (no scraping)")
    api.add_argument("--host", default=config.API_HOST,
                     help=f"bind address (default: {config.API_HOST})")
    api.add_argument("--port", type=int, default=config.API_PORT,
                     help=f"port (default: {config.API_PORT})")
    api.add_argument("--api-key", default=config.API_KEY,
                     help="require 'Authorization: Bearer <key>' (default: env COMIC_FINDER_API_KEY)")
    api.add_argument("--cors-origin", action="append", default=[],
                     help="allowed CORS origin (repeatable), e.g. http://localhost:5173")
    return parser


def _make_downloader(args) -> ImageDownloader:
    return ImageDownloader(
        delay=_setting(args, "image_delay", config.IMAGE_DELAY_SECONDS),
        jitter=_setting(args, "jitter", config.JITTER_SECONDS),
        pause_every=_setting(args, "pause_every", config.PAUSE_EVERY_REQUESTS),
        pause_seconds=_setting(args, "pause_seconds", config.PAUSE_SECONDS),
        max_requests=_setting(args, "max_requests", config.MAX_REQUESTS_PER_RUN),
        max_minutes=_setting(args, "max_minutes", config.MAX_MINUTES_PER_RUN),
    )


def _download_images(args, store: Store, log) -> int:
    """Fetch the collection covers at one size, skipping files already on disk."""
    downloader = _make_downloader(args)
    targets = store.collection_image_targets(args.username, args.size)
    pending = [
        row for row in targets
        if args.refresh or not row["image_file"] or not Path(row["image_file"]).is_file()
    ]
    skipped = len(targets) - len(pending)
    log(
        f"profile {args.username}: {len(targets)} comics with cover, "
        f"{skipped} already on disk, {len(pending)} to download ({args.size})"
    )

    directory = config.IMAGES_DIR / args.size
    downloaded = failed = 0
    paused = False
    for index, row in enumerate(pending, 1):
        url = with_size(row["cover_url"], args.size)
        try:
            path, nbytes, final_url = downloader.download(url, directory, row["code"])
        except BudgetReached as exc:
            paused = True
            log(f"pausa planificada tras {index - 1} imágenes: {exc}")
            break
        except (RobotsDenied, NotFound, FetchError, ValueError) as exc:
            failed += 1
            log(f"[{index}/{len(pending)}] {row['code']}: {exc}")
            continue
        store.record_collection_image(
            args.username, row["code"], args.size, str(path), nbytes, final_url
        )
        downloaded += 1
        if index % 50 == 0 or index == len(pending):
            log(f"[{index}/{len(pending)}] downloaded={downloaded} failed={failed}")

    index_path = config.IMAGES_DIR / f"index-{args.size}.csv"
    indexed = store.export_image_index(args.username, args.size, index_path)
    log(f"images stored in {directory} ({downloaded} downloaded, {failed} failed)")
    log(f"index: {index_path} ({indexed} rows)")
    if paused:
        log("tanda incompleta: vuelve a ejecutar el mismo comando para continuar")
    return 0 if failed == 0 else 1


def _download_publisher_covers(args, store: Store, log) -> int:
    """Fetch covers for every stored comic of a publisher, resumably."""
    publisher = store.publisher(args.publisher_id)
    name = publisher["name"] if publisher else f"publisher {args.publisher_id}"
    downloader = _make_downloader(args)
    targets = store.catalog_image_targets(args.publisher_id, args.size)
    pending = [
        row for row in targets
        if args.refresh or not row["image_file"] or not Path(row["image_file"]).is_file()
    ]
    if args.limit is not None:
        pending = pending[: args.limit]
    skipped = len(targets) - len(pending)
    log(
        f"{name}: {len(targets)} comics with cover, {skipped} already on disk, "
        f"{len(pending)} to download ({args.size})"
    )
    if not pending:
        log("nothing to do")
        return 0

    directory = config.IMAGES_DIR / args.size
    downloaded = failed = 0
    paused = False
    for index, row in enumerate(pending, 1):
        url = with_size(row["cover_url"], args.size)
        try:
            path, nbytes, final_url = downloader.download(url, directory, row["code"])
        except BudgetReached as exc:
            paused = True
            log(f"pausa planificada tras {index - 1} imágenes: {exc}")
            break
        except (RobotsDenied, NotFound, FetchError, ValueError) as exc:
            failed += 1
            log(f"[{index}/{len(pending)}] {row['code']}: {exc}")
            continue
        store.record_catalog_image(row["code"], args.size, str(path), nbytes, final_url)
        downloaded += 1
        if index % 50 == 0 or index == len(pending):
            log(f"[{index}/{len(pending)}] downloaded={downloaded} failed={failed}")

    index_path = config.IMAGES_DIR / f"publisher-{args.publisher_id}-{args.size}.csv"
    indexed = store.export_catalog_image_index(
        args.publisher_id, args.size, index_path
    )
    log(f"images stored in {directory} ({downloaded} downloaded, {failed} failed)")
    log(f"index: {index_path} ({indexed} rows)")
    if paused:
        log("tanda incompleta: vuelve a ejecutar el mismo comando para continuar")
    return 0 if failed == 0 else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    log = (lambda _msg: None) if args.quiet else print

    if args.command == "api":
        # Imported lazily so the scraper still works without the API extra.
        import uvicorn

        from .api import create_app

        app = create_app(
            db_path=args.db,
            api_key=args.api_key,
            cors_origins=args.cors_origin or None,
        )
        log(f"serving local API on http://{args.host}:{args.port} (docs at /docs)")
        uvicorn.run(
            app,
            host=args.host,
            port=args.port,
            log_level="warning" if args.quiet else "info",
        )
        return 0

    if args.command == "openapi":
        from .api import openapi_document

        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(openapi_document(), encoding="utf-8")
        log(f"wrote {output}")
        return 0

    store = Store(args.db)

    if args.command == "stats":
        for table, count in store.stats().items():
            log(f"{table}: {count}")
        return 0

    if args.command == "export":
        store.export(args.output)
        log(f"exported to {args.output}")
        return 0

    if args.command == "images":
        try:
            return _download_images(args, store, log)
        finally:
            store.close()

    if args.command == "publisher-covers":
        try:
            return _download_publisher_covers(args, store, log)
        finally:
            store.close()

    fetcher = PoliteFetcher(
        delay=_setting(args, "delay", config.RATE_LIMIT_SECONDS),
        jitter=_setting(args, "jitter", config.JITTER_SECONDS),
        pause_every=_setting(args, "pause_every", config.PAUSE_EVERY_REQUESTS),
        pause_seconds=_setting(args, "pause_seconds", config.PAUSE_SECONDS),
        max_requests=_setting(args, "max_requests", config.MAX_REQUESTS_PER_RUN),
        max_minutes=_setting(args, "max_minutes", config.MAX_MINUTES_PER_RUN),
        use_cache=not args.no_cache,
        refresh=args.refresh,
    )

    if args.command == "robots-check":
        for path in args.paths:
            url = fetcher.url_for(path)
            verdict = "ALLOWED" if fetcher.allowed(url) else "DENIED by robots.txt"
            log(f"{verdict}: {path}")
        return 0

    crawler = Crawler(fetcher, store, log=log)
    try:
        if args.command == "publisher":
            log(f"publisher {args.id} ({args.slug})")
            crawler.crawl_publisher(args.id, args.slug, with_editions=args.with_editions,
                                    max_pages=args.max_pages,
                                    max_editions=args.max_editions)
        elif args.command == "edition":
            log(f"edition {args.id} ({args.slug})")
            crawler.crawl_edition(args.id, args.slug)
        elif args.command == "newtitles":
            crawler.crawl_newtitles(args.paths)
        elif args.command == "collection":
            log(f"collection of {args.username}")
            crawler.crawl_collection(args.username, max_series_pages=args.max_series_pages)
        elif args.command == "seed":
            log(f"seeding from /explore ({args.pages} page(s))")
            crawler.seed_from_explore(
                pages=args.pages,
                with_editions=not args.no_editions,
                with_publishers=args.with_publishers,
            )
    finally:
        linked = store.link_issues_by_slug()
        if linked:
            log(f"linked {linked} releases to known editions by slug")
        counts = store.stats()
        log("stored: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
        log(f"requests this run: {fetcher.requests_made}")
        if fetcher.exhausted:
            log("presupuesto agotado: la tanda termina aquí; vuelve a ejecutar para continuar")
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
