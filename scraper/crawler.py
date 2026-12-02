"""Crawl orchestration for the robots-allowed slices of the catalogue."""

from __future__ import annotations

import json
from typing import Any, Callable

from . import parsers
from .db import Store
from .fetcher import BudgetReached, FetchError, NotFound, PoliteFetcher, RobotsDenied

# /pwkws.asmx/EditionPage mode used by the public profile when listing the
# comics a user owns. The profile page itself renders it in
# `ul.v2-cover-list[data-item-mode]`; it is 2 for collections.
COLLECTION_ITEMS_MODE = 2
MAX_ITEM_PAGES = 200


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
        except BudgetReached as exc:
            self.store.log(path, "budget-paused", str(exc))
            self.log(f"  pausa planificada: {exc}")
            return None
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

    def _post_json(self, path: str, payload: dict, referer: str | None = None) -> dict | None:
        """POST to a site pagination endpoint, recording the outcome. Never raises."""
        key = f"{path} {json.dumps(payload, separators=(',', ':'))}"
        try:
            data = self.fetcher.post_json(path, payload, referer=referer)
        except BudgetReached as exc:
            self.store.log(key, "budget-paused", str(exc))
            self.log(f"  pausa planificada: {exc}")
            return None
        except RobotsDenied as exc:
            self.store.log(key, "robots-denied", str(exc))
            self.log(f"  skipped (robots.txt): {path}")
            return None
        except NotFound:
            self.store.log(key, "not-found")
            self.log(f"  not found: {path}")
            return None
        except FetchError as exc:
            self.store.log(key, "error", str(exc))
            self.log(f"  error: {key} ({exc})")
            return None
        self.store.log(key, "ok")
        return data

    # ------------------------------------------------------------- publishers
    def crawl_publisher(
        self,
        publisher_id: int,
        slug: str,
        with_editions: bool = False,
        max_pages: int | None = None,
        max_editions: int | None = None,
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
        editions_done = 0
        stop = False
        while page_path and (max_pages is None or pages < max_pages) and not stop:
            if self.fetcher.exhausted:
                break
            html = self._get(page_path)
            if html is None:
                break
            parsed = parsers.parse_edition_list(html)
            self.log(f"  {page_path}: {len(parsed['editions'])} editions")
            for stub in parsed["editions"]:
                self.store.upsert_edition({**stub, "publisher_id": publisher_id})
                if not with_editions:
                    continue
                if not self.fetcher.refresh and self.store.edition_is_fetched(stub["id"]):
                    continue
                if max_editions is not None and editions_done >= max_editions:
                    stop = True
                    break
                if self.fetcher.exhausted:
                    stop = True
                    break
                self.crawl_edition(stub["id"], stub["slug"])
                editions_done += 1
            page_path = parsed["next"]
            pages += 1

        if stop or self.fetcher.exhausted:
            self.log(
                f"  tanda terminada: {editions_done} ediciones abiertas; "
                "vuelve a ejecutar el mismo comando para continuar"
            )

    # --------------------------------------------------------------- editions
    def crawl_edition(self, edition_id: int, slug: str) -> dict[str, Any] | None:
        path = f"/ediciones/{edition_id}/{slug}"
        html = self._get(path)
        if html is None:
            return None
        edition = parsers.parse_edition(html, self.fetcher.url_for(path))
        if edition is None:
            # The page exists but this layout is unknown. Mark it as attempted
            # so a bulk run advances instead of retrying it forever; `--refresh`
            # can open it again after the parser learns the layout.
            self.store.mark_edition_fetched(edition_id)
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
        self.store.mark_edition_fetched(edition_id)
        self.log(
            f"  edition {edition_id} {edition['title']}: "
            f"{len(edition['issues'])}/{edition['issue_count']} issue links"
        )
        return edition

    # -------------------------------------------------------------- collection
    def crawl_collection(
        self,
        username: str,
        max_series_pages: int | None = None,
    ) -> None:
        """Crawl a public collection: owned series and the comics inside each one.

        Only use this on your own profile (or one you have permission to export).
        """
        username = username.strip("/").split("/")[-1]
        path = f"/{username}/collection"
        html = self._get(path)
        if html is None:
            return

        parsed = parsers.parse_profile_series(html)
        series: list[dict[str, Any]] = list(parsed["series"])
        mode = parsed["mode"]
        next_page = parsed["next_page"]
        pages = 1

        while (
            next_page
            and (max_series_pages is None or pages < max_series_pages)
            and not self.fetcher.exhausted
        ):
            data = self._post_json(
                "/pwkws.asmx/PProfilePage",
                {"m": mode, "p": next_page},
                referer=self.fetcher.url_for(path),
            )
            if data is None:
                break
            chunk = parsers.parse_profile_series(data.get("Html") or "")
            series.extend(chunk["series"])
            pages += 1
            next_page = _as_int(data.get("ExtraInfo"))

        series = list({row["id"]: row for row in series}.values())
        self.log(f"collection {username}: {len(series)} series ({pages} page(s))")

        total_items = 0
        for index, stub in enumerate(series, 1):
            if self.fetcher.exhausted:
                self.log(f"  tanda terminada en la serie {index}/{len(series)}")
                break
            items, complete = self._crawl_collection_edition(
                stub["id"], referer=self.fetcher.url_for(f"/{username}?e={stub['id']}")
            )
            self.store.upsert_collection_edition(
                username,
                {
                    "edition_id": stub["id"],
                    "edition_slug": stub["slug"],
                    "title": stub["title"],
                    "owned_count": stub["owned_count"],
                    "fetched_items": len(items),
                    "cover_url": stub["cover_url"],
                    "url": stub["url"],
                },
            )
            self.store.upsert_collection_items(
                username, stub["id"], stub["slug"], items, replace=complete
            )
            total_items += len(items)
            self.log(f"  [{index}/{len(series)}] {stub['title']}: {len(items)} comics")
            declared = stub["owned_count"]
            if declared is not None and complete and len(items) != declared:
                self.log(
                    f"    warning: profile says Tiene {declared}, parsed {len(items)}"
                )

        self.log(f"collection {username}: {total_items} comics in {len(series)} series")

    def _crawl_collection_edition(
        self, edition_id: int, referer: str | None = None
    ) -> tuple[list[dict[str, Any]], bool]:
        """Return the owned comics of one edition and whether the crawl completed."""
        items: dict[str, dict[str, Any]] = {}
        page = 1
        while page <= MAX_ITEM_PAGES and not self.fetcher.exhausted:
            data = self._post_json(
                "/pwkws.asmx/EditionPage",
                {"e": edition_id, "p": page, "m": COLLECTION_ITEMS_MODE, "o": 0},
                referer=referer,
            )
            if data is None:
                return list(items.values()), False
            chunk = parsers.parse_profile_comics(data.get("Html") or "")
            for item in chunk:
                items.setdefault(item["code"], item)
            if not chunk or str(data.get("ExtraInfo")) in ("None", "", "0"):
                return list(items.values()), True
            page += 1
        return list(items.values()), False

    # -------------------------------------------------------------- new titles
    def crawl_newtitles(self, paths: list[str] | None = None) -> None:
        for path in paths or ["/newtitles"]:
            if self.fetcher.exhausted:
                break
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
            if self.fetcher.exhausted:
                break
            path = "/explore" if page == 1 else f"/explore?page={page}"
            html = self._get(path)
            if html is None:
                break
            parsed = parsers.parse_explore(html)
            self.log(f"  {path}: {len(parsed['editions'])} editions")
            for stub in parsed["editions"]:
                if self.fetcher.exhausted:
                    break
                if with_editions:
                    edition = self.crawl_edition(stub["id"], stub["slug"])
                    if edition and edition["publisher_id"] and edition["publisher_slug"]:
                        publishers[edition["publisher_id"]] = edition["publisher_slug"]
                else:
                    self.store.upsert_edition({**stub, "url": f"/ediciones/{stub['id']}/{stub['slug']}"})

        if with_publishers:
            for publisher_id, slug in publishers.items():
                self.crawl_publisher(publisher_id, slug, with_editions=with_editions)


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
