"""SQLite persistence. Numeric ids are the keys; slugs are stored as attributes."""

from __future__ import annotations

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
    fetched_at TEXT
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

CREATE INDEX IF NOT EXISTS idx_editions_publisher ON editions(publisher_id);
CREATE INDEX IF NOT EXISTS idx_issues_edition ON issues(edition_id);
"""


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
        row = self.conn.execute(
            "SELECT 1 FROM editions WHERE id=? AND about IS NOT NULL", (edition_id,)
        ).fetchone()
        return row is not None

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
            for table in ("publishers", "editions", "issues")
        }

    def export(self, path: Path | str) -> None:
        data = {
            "publishers": [dict(r) for r in self.conn.execute("SELECT * FROM publishers ORDER BY name")],
            "editions": [dict(r) for r in self.conn.execute("SELECT * FROM editions ORDER BY title")],
            "issues": [dict(r) for r in self.conn.execute("SELECT * FROM issues ORDER BY edition_id, number")],
        }
        for edition in data["editions"]:
            edition["authors"] = json.loads(edition["authors"] or "[]")
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def close(self) -> None:
        self.conn.close()
