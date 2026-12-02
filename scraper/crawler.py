"""Crawl orchestration for the robots-allowed slices of the catalogue."""

from __future__ import annotations

from typing import Any, Callable

from . import parsers
from .db import Store
from .fetcher import FetchError, NotFound, PoliteFetcher, RobotsDenied


class Crawler:
    def __init__(self, fetcher: PoliteFetcher, store: Store, log: Callable[[str], None] = print):
        self.fetcher = fetcher
        self.store = store
        self.log = log

    # ------------------------------------------------------------------ fetch
    def _get(self, path: str) -> str | None:
        """Fetch a page, recording the outcome. Never raises for a single page."""
        try:
            html = self.fetcher.get(path)
        except RobotsDenied as exc:
            self.store.log(path, "robots-denied", str(exc))
            self.log(f"  skipped (robots.txt): {path}")
            return None
        except NotFound:
            self.store.log(path, "not-found")
            self.log(f"  not found: {path}")
            return None
        except FetchError as exc:
            self.store.log(path, "error", str(exc))
            self.log(f"  error: {path} ({exc})")
            return None
        self.store.log(path, "ok")
        return html

    # ------------------------------------------------------------- publishers
    def crawl_publisher(
        self,
        publisher_id: int,
        slug: str,
        with_editions: bool = False,
        max_pages: int | None = None,
    ) -> None:
        detail_path = f"/publisher/{publisher_id}/{slug}"
        html = self._get(detail_path)
        if html is None:
            return
        publisher = parsers.parse_publisher(html, self.fetcher.url_for(detail_path))
        if publisher is None:
            self.log(f"  unexpected layout: {detail_path}")
            return
        self.store.upsert_publisher(publisher)
        self.log(
            f"publisher {publisher['id']} {publisher['name']}: "
            f"{publisher['comics_total']} comics / {publisher['collections_total']} colecciones"
        )

        page_path: str | None = f"/publisher/{publisher_id}/{slug}/all"
        pages = 0
        while page_path and (max_pages is None or pages < max_pages):
            html = self._get(page_path)
            if html is None:
                break
            parsed = parsers.parse_edition_list(html)
            self.log(f"  {page_path}: {len(parsed['editions'])} editions")
            for stub in parsed["editions"]:
                self.store.upsert_edition({**stub, "publisher_id": publisher_id})
                if with_editions and not self.store.edition_is_fetched(stub["id"]):
                    self.crawl_edition(stub["id"], stub["slug"])
            page_path = parsed["next"]
            pages += 1

    # --------------------------------------------------------------- editions
    def crawl_edition(self, edition_id: int, slug: str) -> dict[str, Any] | None:
        path = f"/ediciones/{edition_id}/{slug}"
        html = self._get(path)
        if html is None:
            return None
        edition = parsers.parse_edition(html, self.fetcher.url_for(path))
        if edition is None:
            self.log(f"  unexpected layout: {path}")
            return None

        if edition["publisher_id"]:
            self.store.upsert_publisher(
                {
                    "id": edition["publisher_id"],
                    "slug": edition["publisher_slug"],
                    "name": edition["publisher_name"],
                    "comics_total": None,
                    "collections_total": None,
                    "url": f"/publisher/{edition['publisher_id']}/{edition['publisher_slug']}",
                }
            )
        edition.pop("publisher_slug", None)
        edition.pop("publisher_name", None)
        self.store.upsert_edition(edition)
        self.store.upsert_issues(edition_id, edition["issues"], source="edition")
        self.log(
            f"  edition {edition_id} {edition['title']}: "
            f"{len(edition['issues'])}/{edition['issue_count']} issue links"
        )
        return edition

    # -------------------------------------------------------------- new titles
    def crawl_newtitles(self, paths: list[str] | None = None) -> None:
        for path in paths or ["/newtitles"]:
            html = self._get(path)
            if html is None:
                continue
            releases = parsers.parse_newtitles(html)
            self.store.upsert_issues(None, releases, source="newtitles")
            self.log(f"  {path}: {len(releases)} releases")

    # ------------------------------------------------------------------- seed
    def seed_from_explore(
        self,
        pages: int = 1,
        with_editions: bool = True,
        with_publishers: bool = False,
    ) -> None:
        """Discover edition and publisher ids from /explore."""
        publishers: dict[int, str] = {}
        for page in range(1, pages + 1):
            path = "/explore" if page == 1 else f"/explore?page={page}"
            html = self._get(path)
            if html is None:
                break
            parsed = parsers.parse_explore(html)
            self.log(f"  {path}: {len(parsed['editions'])} editions")
            for stub in parsed["editions"]:
                if with_editions:
                    edition = self.crawl_edition(stub["id"], stub["slug"])
                    if edition and edition["publisher_id"] and edition["publisher_slug"]:
                        publishers[edition["publisher_id"]] = edition["publisher_slug"]
                else:
                    self.store.upsert_edition({**stub, "url": f"/ediciones/{stub['id']}/{stub['slug']}"})

        if with_publishers:
            for publisher_id, slug in publishers.items():
                self.crawl_publisher(publisher_id, slug, with_editions=with_editions)
