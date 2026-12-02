"""SQLite persistence. Numeric ids are the keys; slugs are stored as attributes."""

from __future__ import annotations

import csv
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS publishers (
    id INTEGER PRIMARY KEY,
    slug TEXT,
    name TEXT,
    comics_total INTEGER,
    collections_total INTEGER,
    url TEXT,
    fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS editions (
    id INTEGER PRIMARY KEY,
    publisher_id INTEGER,
    slug TEXT,
    title TEXT,
    edition_type TEXT,
    status TEXT,
    issue_count INTEGER,
    language TEXT,
    rating REAL,
    votes INTEGER,
    owners INTEGER,
    cover_url TEXT,
    about TEXT,
    synopsis TEXT,
    authors TEXT,
    url TEXT,
    fetched_at TEXT,
    detail_fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS issues (
    code TEXT PRIMARY KEY,
    edition_id INTEGER,
    edition_slug TEXT,
    title TEXT,
    number INTEGER,
    cover_url TEXT,
    release_format TEXT,
    release_section TEXT,
    sources TEXT,
    seen_at TEXT
);

CREATE TABLE IF NOT EXISTS crawl_log (
    url TEXT PRIMARY KEY,
    outcome TEXT,
    message TEXT,
    at TEXT
);

-- A user's public collection. Only crawled for profiles the operator owns or
-- has permission to export.
CREATE TABLE IF NOT EXISTS collection_editions (
    profile TEXT NOT NULL,
    edition_id INTEGER NOT NULL,
    edition_slug TEXT,
    title TEXT,
    owned_count INTEGER,
    fetched_items INTEGER,
    cover_url TEXT,
    url TEXT,
    updated_at TEXT,
    PRIMARY KEY (profile, edition_id)
);

CREATE TABLE IF NOT EXISTS collection_items (
    profile TEXT NOT NULL,
    code TEXT NOT NULL,
    edition_id INTEGER,
    edition_slug TEXT,
    comic_slug TEXT,
    series_title TEXT,
    title TEXT,
    number INTEGER,
    cover_url TEXT,
    url TEXT,
    updated_at TEXT,
    PRIMARY KEY (profile, code)
);

-- Local copies of cover images. One row per (comic, size) so several sizes can
-- coexist without overwriting each other.
CREATE TABLE IF NOT EXISTS collection_images (
    profile TEXT NOT NULL,
    code TEXT NOT NULL,
    size TEXT NOT NULL,
    file TEXT NOT NULL,
    bytes INTEGER,
    image_url TEXT,
    updated_at TEXT,
    PRIMARY KEY (profile, code, size)
);

CREATE INDEX IF NOT EXISTS idx_editions_publisher ON editions(publisher_id);
CREATE INDEX IF NOT EXISTS idx_issues_edition ON issues(edition_id);
CREATE INDEX IF NOT EXISTS idx_collection_items_edition ON collection_items(profile, edition_id);
"""

# `collection_images.profile` value used for catalogue covers that do not belong
# to a user collection. It keeps them in the same table (and API lookup) without
# pretending they are owned comics.
CATALOG_PROFILE = "catalog"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _merge_sources(existing: str | None, new: str) -> str:
    sources = {s for s in (existing or "").split(",") if s}
    sources.add(new)
    return ",".join(sorted(sources))


class Store:
    def __init__(self, path: Path | str = config.DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Bring databases created before `detail_fetched_at` existed up to date."""
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(editions)")}
        if "detail_fetched_at" not in columns:
            self.conn.execute("ALTER TABLE editions ADD COLUMN detail_fetched_at TEXT")
        # Editions already opened before the marker existed: anything with a
        # parsed detail field, or a successful page fetch in the log.
        self.conn.execute(
            """
            UPDATE editions
               SET detail_fetched_at = COALESCE(fetched_at, datetime('now'))
             WHERE detail_fetched_at IS NULL
               AND (about IS NOT NULL OR synopsis IS NOT NULL OR EXISTS (
                     SELECT 1 FROM crawl_log l
                      WHERE l.outcome = 'ok' AND l.url LIKE '/ediciones/' || editions.id || '/%'))
            """
        )
        self.conn.commit()

    # ------------------------------------------------------------- publishers
    def upsert_publisher(self, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO publishers (id, slug, name, comics_total, collections_total, url, fetched_at)
            VALUES (:id, :slug, :name, :comics_total, :collections_total, :url, :fetched_at)
            ON CONFLICT(id) DO UPDATE SET
                slug=COALESCE(excluded.slug, publishers.slug),
                name=COALESCE(excluded.name, publishers.name),
                comics_total=COALESCE(excluded.comics_total, publishers.comics_total),
                collections_total=COALESCE(excluded.collections_total, publishers.collections_total),
                url=COALESCE(excluded.url, publishers.url),
                fetched_at=excluded.fetched_at
            """,
            {**row, "fetched_at": _now()},
        )
        self.conn.commit()

    def publisher(self, publisher_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM publishers WHERE id=?", (publisher_id,)).fetchone()

    # --------------------------------------------------------------- editions
    def upsert_edition(self, row: dict[str, Any]) -> None:
        missing = {k: None for k in ("publisher_id", "slug", "title", "edition_type", "status",
                                     "issue_count", "language", "rating", "votes", "owners",
                                     "cover_url", "about", "synopsis", "url")}
        payload = {**missing, **row}
        payload["authors"] = json.dumps(payload.get("authors") or [], ensure_ascii=False)
        self.conn.execute(
            """
            INSERT INTO editions (id, publisher_id, slug, title, edition_type, status, issue_count,
                                  language, rating, votes, owners, cover_url, about, synopsis,
                                  authors, url, fetched_at)
            VALUES (:id, :publisher_id, :slug, :title, :edition_type, :status, :issue_count,
                    :language, :rating, :votes, :owners, :cover_url, :about, :synopsis,
                    :authors, :url, :fetched_at)
            ON CONFLICT(id) DO UPDATE SET
                publisher_id=COALESCE(excluded.publisher_id, editions.publisher_id),
                slug=COALESCE(excluded.slug, editions.slug),
                title=COALESCE(excluded.title, editions.title),
                edition_type=COALESCE(excluded.edition_type, editions.edition_type),
                status=COALESCE(excluded.status, editions.status),
                issue_count=COALESCE(excluded.issue_count, editions.issue_count),
                language=COALESCE(excluded.language, editions.language),
                rating=COALESCE(excluded.rating, editions.rating),
                votes=COALESCE(excluded.votes, editions.votes),
                owners=COALESCE(excluded.owners, editions.owners),
                cover_url=COALESCE(excluded.cover_url, editions.cover_url),
                about=COALESCE(excluded.about, editions.about),
                synopsis=COALESCE(excluded.synopsis, editions.synopsis),
                authors=CASE WHEN excluded.authors='[]' THEN editions.authors ELSE excluded.authors END,
                url=COALESCE(excluded.url, editions.url),
                fetched_at=excluded.fetched_at
            """,
            {**payload, "fetched_at": _now()},
        )
        self.conn.commit()

    def edition_is_fetched(self, edition_id: int) -> bool:
        """True once the edition detail page was parsed successfully.

        `about` is often absent in real pages, so it cannot be the marker; an
        explicit timestamp is what makes repeated bulk runs advance.
        """
        row = self.conn.execute(
            "SELECT 1 FROM editions WHERE id=? AND detail_fetched_at IS NOT NULL",
            (edition_id,),
        ).fetchone()
        return row is not None

    def mark_edition_fetched(self, edition_id: int) -> None:
        self.conn.execute(
            "UPDATE editions SET detail_fetched_at=? WHERE id=?",
            (_now(), edition_id),
        )
        self.conn.commit()

    def edition(self, edition_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM editions WHERE id=?", (edition_id,)).fetchone()

    # ----------------------------------------------------------------- issues
    def upsert_issues(self, edition_id: int | None, issues: list[dict[str, Any]], source: str) -> None:
        for issue in issues:
            existing = self.conn.execute(
                "SELECT sources FROM issues WHERE code=?", (issue["code"],)
            ).fetchone()
            self.conn.execute(
                """
                INSERT INTO issues (code, edition_id, edition_slug, title, number, cover_url,
                                    release_format, release_section, sources, seen_at)
                VALUES (:code, :edition_id, :edition_slug, :title, :number, :cover_url,
                        :release_format, :release_section, :sources, :seen_at)
                ON CONFLICT(code) DO UPDATE SET
                    edition_id=COALESCE(excluded.edition_id, issues.edition_id),
                    edition_slug=COALESCE(excluded.edition_slug, issues.edition_slug),
                    title=COALESCE(excluded.title, issues.title),
                    number=COALESCE(excluded.number, issues.number),
                    cover_url=COALESCE(excluded.cover_url, issues.cover_url),
                    release_format=COALESCE(excluded.release_format, issues.release_format),
                    release_section=COALESCE(excluded.release_section, issues.release_section),
                    sources=excluded.sources,
                    seen_at=excluded.seen_at
                """,
                {
                    "code": issue["code"],
                    "edition_id": edition_id,
                    "edition_slug": issue.get("edition_slug"),
                    "title": issue.get("title"),
                    "number": issue.get("number"),
                    "cover_url": issue.get("cover_url"),
                    "release_format": issue.get("format"),
                    "release_section": issue.get("section"),
                    "sources": _merge_sources(existing["sources"] if existing else None, source),
                    "seen_at": _now(),
                },
            )
        self.conn.commit()

    # -------------------------------------------------------------- collection
    def upsert_collection_edition(self, profile: str, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO collection_editions (profile, edition_id, edition_slug, title,
                                             owned_count, fetched_items, cover_url, url, updated_at)
            VALUES (:profile, :edition_id, :edition_slug, :title, :owned_count, :fetched_items,
                    :cover_url, :url, :updated_at)
            ON CONFLICT(profile, edition_id) DO UPDATE SET
                edition_slug=COALESCE(excluded.edition_slug, collection_editions.edition_slug),
                title=COALESCE(excluded.title, collection_editions.title),
                owned_count=COALESCE(excluded.owned_count, collection_editions.owned_count),
                fetched_items=excluded.fetched_items,
                cover_url=COALESCE(excluded.cover_url, collection_editions.cover_url),
                url=COALESCE(excluded.url, collection_editions.url),
                updated_at=excluded.updated_at
            """,
            {**row, "profile": profile, "updated_at": _now()},
        )
        self.conn.commit()

    def upsert_collection_items(
        self,
        profile: str,
        edition_id: int,
        edition_slug: str | None,
        items: list[dict[str, Any]],
        replace: bool = True,
    ) -> None:
        """Store owned comics. `replace` removes stale rows when a crawl completed."""
        now = _now()
        codes = [item["code"] for item in items]
        for item in items:
            self.conn.execute(
                """
                INSERT INTO collection_items (profile, code, edition_id, edition_slug, comic_slug,
                                              series_title, title, number, cover_url, url, updated_at)
                VALUES (:profile, :code, :edition_id, :edition_slug, :comic_slug, :series_title,
                        :title, :number, :cover_url, :url, :updated_at)
                ON CONFLICT(profile, code) DO UPDATE SET
                    edition_id=excluded.edition_id,
                    edition_slug=COALESCE(excluded.edition_slug, collection_items.edition_slug),
                    comic_slug=COALESCE(excluded.comic_slug, collection_items.comic_slug),
                    series_title=COALESCE(excluded.series_title, collection_items.series_title),
                    title=COALESCE(excluded.title, collection_items.title),
                    number=COALESCE(excluded.number, collection_items.number),
                    cover_url=COALESCE(excluded.cover_url, collection_items.cover_url),
                    url=COALESCE(excluded.url, collection_items.url),
                    updated_at=excluded.updated_at
                """,
                {
                    **{k: item.get(k) for k in ("code", "comic_slug", "series_title", "title",
                                                "number", "cover_url", "url")},
                    "profile": profile,
                    "edition_id": edition_id,
                    "edition_slug": edition_slug,
                    "updated_at": now,
                },
            )
        if replace:
            placeholders = ",".join("?" for _ in codes) or "''"
            self.conn.execute(
                f"DELETE FROM collection_items WHERE profile=? AND edition_id=? AND code NOT IN ({placeholders})",
                (profile, edition_id, *codes),
            )
        self.conn.commit()

    def collection_items(self, profile: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT * FROM collection_items WHERE profile=?
            ORDER BY series_title, number, code
            """,
            (profile,),
        ).fetchall()

    # ------------------------------------------------------------------- images
    def collection_image_targets(self, profile: str, size: str) -> list[sqlite3.Row]:
        """Owned comics with a cover URL, plus whatever is already downloaded."""
        return self.conn.execute(
            """
            SELECT i.code, i.cover_url, i.series_title, i.title, i.number,
                   m.file AS image_file, m.bytes AS image_bytes
            FROM collection_items i
            LEFT JOIN collection_images m
                   ON m.profile = i.profile AND m.code = i.code AND m.size = ?
            WHERE i.profile = ? AND i.cover_url IS NOT NULL AND i.cover_url <> ''
            ORDER BY i.series_title, i.number, i.code
            """,
            (size, profile),
        ).fetchall()

    def record_collection_image(
        self,
        profile: str,
        code: str,
        size: str,
        file: str,
        nbytes: int | None,
        image_url: str | None,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO collection_images (profile, code, size, file, bytes, image_url, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(profile, code, size) DO UPDATE SET
                file=excluded.file,
                bytes=excluded.bytes,
                image_url=excluded.image_url,
                updated_at=excluded.updated_at
            """,
            (profile, code, size, file, nbytes, image_url, _now()),
        )
        self.conn.commit()

    def export_image_index(self, profile: str, size: str, path: Path | str) -> int:
        """Write a CSV mapping the comic identifier to its downloaded file."""
        rows = self.conn.execute(
            """
            SELECT i.code, m.file, m.bytes, m.image_url, i.edition_id, i.edition_slug,
                   i.series_title, i.title, i.number, i.url AS comic_url
            FROM collection_items i
            JOIN collection_images m
              ON m.profile = i.profile AND m.code = i.code AND m.size = ?
            WHERE i.profile = ?
            ORDER BY i.series_title, i.number, i.code
            """,
            (size, profile),
        ).fetchall()
        columns = ("code", "file", "bytes", "image_url", "edition_id", "edition_slug",
                   "series_title", "title", "number", "comic_url")
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(columns)
            for row in rows:
                writer.writerow([row[column] for column in columns])
        return len(rows)

    def record_catalog_image(
        self,
        code: str,
        size: str,
        file: str,
        nbytes: int | None,
        image_url: str | None,
    ) -> None:
        self.record_collection_image(CATALOG_PROFILE, code, size, file, nbytes, image_url)

    def catalog_image_targets(self, publisher_id: int, size: str) -> list[sqlite3.Row]:
        """Stored comics of one publisher that have a cover URL, plus local state."""
        return self.conn.execute(
            """
            SELECT i.code, i.cover_url, i.title, i.number, i.edition_id,
                   e.title AS series_title, e.slug AS edition_slug,
                   m.file AS image_file, m.bytes AS image_bytes
            FROM issues i
            JOIN editions e ON e.id = i.edition_id
            LEFT JOIN collection_images m
                   ON m.profile = ? AND m.code = i.code AND m.size = ?
            WHERE e.publisher_id = ? AND i.cover_url IS NOT NULL AND i.cover_url <> ''
            ORDER BY e.title, i.number, i.code
            """,
            (CATALOG_PROFILE, size, publisher_id),
        ).fetchall()

    def export_catalog_image_index(
        self, publisher_id: int, size: str, path: Path | str
    ) -> int:
        """Write a local-only CSV of catalogue covers for one publisher."""
        rows = self.conn.execute(
            """
            SELECT i.code, m.file, m.bytes, i.edition_id, e.title AS series_title,
                   i.title, i.number
            FROM issues i
            JOIN editions e ON e.id = i.edition_id
            JOIN collection_images m
              ON m.profile = ? AND m.code = i.code AND m.size = ?
            WHERE e.publisher_id = ?
            ORDER BY e.title, i.number, i.code
            """,
            (CATALOG_PROFILE, size, publisher_id),
        ).fetchall()
        columns = ("code", "file", "bytes", "edition_id", "series_title", "title", "number")
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(columns)
            for row in rows:
                writer.writerow([row[column] for column in columns])
        return len(rows)

    # -------------------------------------------------------------------- log
    def link_issues_by_slug(self) -> int:
        """Attach releases to editions when the slug is unambiguous."""
        before = self.conn.execute(
            "SELECT COUNT(*) FROM issues WHERE edition_id IS NOT NULL"
        ).fetchone()[0]
        self.conn.execute(
            """
            UPDATE issues SET edition_id = (
                SELECT MIN(e.id) FROM editions e
                WHERE e.slug = issues.edition_slug
                HAVING COUNT(*) = 1
            )
            WHERE edition_id IS NULL AND edition_slug IS NOT NULL
            """
        )
        self.conn.commit()
        after = self.conn.execute(
            "SELECT COUNT(*) FROM issues WHERE edition_id IS NOT NULL"
        ).fetchone()[0]
        return after - before

    def log(self, url: str, outcome: str, message: str = "") -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO crawl_log (url, outcome, message, at) VALUES (?,?,?,?)",
            (url, outcome, message, _now()),
        )
        self.conn.commit()

    # ------------------------------------------------------------------ stats
    def stats(self) -> dict[str, int]:
        return {
            table: self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("publishers", "editions", "issues",
                          "collection_editions", "collection_items", "collection_images")
        }

    def export(self, path: Path | str) -> None:
        data = {
            "publishers": [dict(r) for r in self.conn.execute("SELECT * FROM publishers ORDER BY name")],
            "editions": [dict(r) for r in self.conn.execute("SELECT * FROM editions ORDER BY title")],
            "issues": [dict(r) for r in self.conn.execute("SELECT * FROM issues ORDER BY edition_id, number")],
            "collection_editions": [
                dict(r) for r in self.conn.execute(
                    "SELECT * FROM collection_editions ORDER BY profile, title"
                )
            ],
            "collection_items": [
                dict(r) for r in self.conn.execute(
                    "SELECT * FROM collection_items ORDER BY profile, series_title, number"
                )
            ],
            "collection_images": [
                dict(r) for r in self.conn.execute(
                    "SELECT * FROM collection_images ORDER BY profile, size, code"
                )
            ],
        }
        for edition in data["editions"]:
            edition["authors"] = json.loads(edition["authors"] or "[]")
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def close(self) -> None:
        self.conn.close()
