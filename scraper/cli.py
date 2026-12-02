"""Command line entry point: python -m scraper <command> ..."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import config
from .crawler import Crawler
from .db import Store
from .fetcher import PoliteFetcher


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scraper",
        description="Scraper for Whakoom's public, robots-allowed catalogue pages.",
    )
    parser.add_argument("--db", default=str(config.DB_PATH), help="SQLite file (default: data/comics.db)")
    parser.add_argument("--delay", type=float, default=config.RATE_LIMIT_SECONDS,
                        help="seconds between requests (default: 2.0)")
    parser.add_argument("--refresh", action="store_true", help="ignore the disk cache")
    parser.add_argument("--no-cache", action="store_true", help="do not read or write the disk cache")
    parser.add_argument("--quiet", action="store_true")

    sub = parser.add_subparsers(dest="command", required=True)

    publisher = sub.add_parser("publisher", help="crawl one publisher and its edition list")
    publisher.add_argument("id", type=int)
    publisher.add_argument("slug")
    publisher.add_argument("--with-editions", action="store_true",
                           help="also fetch every edition detail page")
    publisher.add_argument("--max-pages", type=int, default=None,
                           help="limit /all pagination (default: until the last page)")

    edition = sub.add_parser("edition", help="crawl one edition/series page")
    edition.add_argument("id", type=int)
    edition.add_argument("slug")

    newtitles = sub.add_parser("newtitles", help="crawl /newtitles (and optional month pages)")
    newtitles.add_argument("paths", nargs="*", default=["/newtitles"],
                           help="e.g. /newtitles /newtitles/202611 /newtitles/upcoming")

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
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    log = (lambda _msg: None) if args.quiet else print

    store = Store(args.db)

    if args.command == "stats":
        for table, count in store.stats().items():
            log(f"{table}: {count}")
        return 0

    if args.command == "export":
        store.export(args.output)
        log(f"exported to {args.output}")
        return 0

    fetcher = PoliteFetcher(
        delay=args.delay,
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
                                    max_pages=args.max_pages)
        elif args.command == "edition":
            log(f"edition {args.id} ({args.slug})")
            crawler.crawl_edition(args.id, args.slug)
        elif args.command == "newtitles":
            crawler.crawl_newtitles(args.paths)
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
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
