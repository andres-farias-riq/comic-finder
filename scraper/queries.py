"""Read models for the local API.

Everything here comes from the SQLite database and the downloaded images. No
Whakoom URLs are exposed: the API does not scrape and does not depend on the
site being reachable.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .db import Store
from .images import SAFE_NAME

IMAGE_ORDER = ("large", "medium", "small", "thumb")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")


def _first(*values: Any) -> Any:
    for value in values:
        if value not in (None, ""):
            return value
    return None


def _authors(raw: str | None) -> list[dict[str, Any]]:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def _publisher_payload(store: Store, publisher_id: int | None) -> dict[str, Any] | None:
    if publisher_id is None:
        return None
    row = store.publisher(publisher_id)
    if row is None:
        return None
    return {"id": row["id"], "slug": row["slug"], "name": row["name"]}


def _series_payload(
    store: Store,
    edition_id: int | None,
    edition_slug: str | None,
    fallback_title: str | None,
) -> dict[str, Any]:
    edition = store.edition(edition_id) if edition_id is not None else None
    collected = None
    if edition_id is not None:
        collected = store.conn.execute(
            "SELECT * FROM collection_editions WHERE edition_id=? ORDER BY profile LIMIT 1",
            (edition_id,),
        ).fetchone()
    return {
        "edition_id": edition_id,
        "slug": _first(
            edition["slug"] if edition else None,
            collected["edition_slug"] if collected else None,
            edition_slug,
        ),
        "title": _first(
            edition["title"] if edition else None,
            collected["title"] if collected else None,
            fallback_title,
        ),
        "publisher": _publisher_payload(
            store, edition["publisher_id"] if edition else None
        ),
        "edition_type": edition["edition_type"] if edition else None,
        "status": edition["status"] if edition else None,
        "issue_count": edition["issue_count"] if edition else None,
        "language": edition["language"] if edition else None,
        "rating": edition["rating"] if edition else None,
        "votes": edition["votes"] if edition else None,
        "about": edition["about"] if edition else None,
        "synopsis": edition["synopsis"] if edition else None,
        "authors": _authors(edition["authors"] if edition else None),
    }


def _disk_images(
    images_dir: Path | str | None, codes: list[str]
) -> dict[str, dict[str, dict[str, Any]]]:
    """Covers stored as <images_dir>/<size>/<code>.<ext> without a DB row."""
    if images_dir is None:
        return {}
    root = Path(images_dir)
    if not root.is_dir():
        return {}
    size_dirs = sorted(path for path in root.iterdir() if path.is_dir())
    found: dict[str, dict[str, dict[str, Any]]] = {}
    for code in codes:
        if not SAFE_NAME.fullmatch(code):
            continue
        for size_dir in size_dirs:
            for extension in IMAGE_EXTENSIONS:
                candidate = size_dir / f"{code}{extension}"
                if candidate.is_file():
                    found.setdefault(code, {})[size_dir.name] = {
                        "file": str(candidate),
                        "bytes": candidate.stat().st_size,
                    }
                    break
    return found


def _images_by_code(
    store: Store,
    codes: list[str],
    images_dir: Path | str | None = None,
) -> dict[str, dict[str, dict[str, Any]]]:
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    rows = store.conn.execute(
        f"""
        SELECT code, size, file, bytes FROM collection_images
        WHERE code IN ({placeholders})
        ORDER BY code, size
        """,
        codes,
    ).fetchall()
    images: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        images.setdefault(row["code"], {})[row["size"]] = {
            "file": row["file"],
            "bytes": row["bytes"],
        }
    for code, sizes in _disk_images(images_dir, codes).items():
        stored = images.setdefault(code, {})
        for size, info in sizes.items():
            stored.setdefault(size, info)
    return images


def _cover_payload(code: str, sizes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    available = [size for size in IMAGE_ORDER if size in sizes]
    available += sorted(size for size in sizes if size not in IMAGE_ORDER)
    if not available:
        return {"url": None, "default_size": None, "available_sizes": [], "bytes": {}}
    return {
        "url": f"/api/v1/comics/{code}/cover?size={available[0]}",
        "default_size": available[0],
        "available_sizes": available,
        "bytes": {
            size: sizes[size]["bytes"]
            for size in available
            if sizes[size].get("bytes") is not None
        },
    }


def comic_payload(
    store: Store, code: str, images_dir: Path | str | None = None
) -> dict[str, Any] | None:
    code = code.strip()
    owned_rows = store.conn.execute(
        "SELECT * FROM collection_items WHERE code=? ORDER BY updated_at DESC", (code,)
    ).fetchall()
    owned = owned_rows[0] if owned_rows else None
    issue = store.conn.execute("SELECT * FROM issues WHERE code=?", (code,)).fetchone()
    if owned is None and issue is None:
        return None

    edition_id = _first(
        owned["edition_id"] if owned else None,
        issue["edition_id"] if issue else None,
    )
    series = _series_payload(
        store,
        edition_id,
        _first(
            owned["edition_slug"] if owned else None,
            issue["edition_slug"] if issue else None,
        ),
        owned["series_title"] if owned else None,
    )
    images = _images_by_code(store, [code], images_dir).get(code, {})
    return {
        "code": code,
        "number": _first(
            owned["number"] if owned else None,
            issue["number"] if issue else None,
        ),
        "title": _first(
            owned["title"] if owned else None,
            issue["title"] if issue else None,
        ),
        "series": series,
        "release": {
            "format": issue["release_format"] if issue else None,
            "section": issue["release_section"] if issue else None,
        },
        "owned": owned is not None,
        "profiles": sorted({row["profile"] for row in owned_rows}),
        "cover": _cover_payload(code, images),
    }


def _series_title(
    editions: dict[int, Any],
    collected: dict[int, Any],
    edition_id: int | None,
    fallback: str | None,
) -> str | None:
    edition = editions.get(edition_id) if edition_id is not None else None
    collection = collected.get(edition_id) if edition_id is not None else None
    return _first(
        edition["title"] if edition else None,
        collection["title"] if collection else None,
        fallback,
    )


def comic_summaries(
    store: Store,
    profile: str | None = None,
    q: str | None = None,
    edition_id: int | None = None,
    owned: bool | None = None,
    publisher_id: int | None = None,
    images_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    editions = {
        row["id"]: row
        for row in store.conn.execute(
            "SELECT id, slug, title, publisher_id FROM editions"
        )
    }
    collected = {
        row["edition_id"]: row
        for row in store.conn.execute(
            "SELECT edition_id, edition_slug, title FROM collection_editions"
        )
    }

    entries: dict[str, dict[str, Any]] = {}
    item_sql = "SELECT * FROM collection_items"
    params: tuple[Any, ...] = ()
    if profile is not None:
        item_sql += " WHERE profile=?"
        params = (profile,)
    for row in store.conn.execute(item_sql, params):
        entry = entries.setdefault(
            row["code"],
            {
                "code": row["code"],
                "number": row["number"],
                "title": row["title"],
                "edition_id": row["edition_id"],
                "publisher_id": (
                    editions[row["edition_id"]]["publisher_id"]
                    if row["edition_id"] in editions
                    else None
                ),
                "series_title": _series_title(
                    editions, collected, row["edition_id"], row["series_title"]
                ),
                "owned": True,
                "profiles": [],
                "_search": set(),
            },
        )
        entry["profiles"].append(row["profile"])
        entry["number"] = _first(entry["number"], row["number"])
        entry["title"] = _first(entry["title"], row["title"])
        entry["_search"].update(
            value
            for value in (row["code"], row["title"], row["series_title"], row["comic_slug"])
            if value
        )

    for row in store.conn.execute("SELECT * FROM issues"):
        if row["code"] in entries:
            continue
        entries[row["code"]] = {
            "code": row["code"],
            "number": row["number"],
            "title": row["title"],
            "edition_id": row["edition_id"],
            "publisher_id": (
                editions[row["edition_id"]]["publisher_id"]
                if row["edition_id"] in editions
                else None
            ),
            "series_title": _series_title(
                editions, collected, row["edition_id"], row["edition_slug"]
            ),
            "owned": False,
            "profiles": [],
            "_search": {
                value
                for value in (row["code"], row["title"], row["edition_slug"])
                if value
            },
        }

    needle = q.casefold() if q else None
    selected: list[dict[str, Any]] = []
    for entry in entries.values():
        if needle and not any(needle in str(value).casefold() for value in entry["_search"]):
            continue
        if edition_id is not None and entry["edition_id"] != edition_id:
            continue
        if publisher_id is not None and entry["publisher_id"] != publisher_id:
            continue
        if owned is not None and entry["owned"] is not owned:
            continue
        selected.append(entry)

    selected.sort(
        key=lambda entry: (
            (entry["series_title"] or "").casefold(),
            entry["number"] if isinstance(entry["number"], (int, float)) else 0,
            entry["code"],
        )
    )

    images = _images_by_code(
        store, [entry["code"] for entry in selected], images_dir
    )
    summaries: list[dict[str, Any]] = []
    for entry in selected:
        summaries.append(
            {
                "code": entry["code"],
                "number": entry["number"],
                "title": entry["title"],
                "edition_id": entry["edition_id"],
                "publisher_id": entry["publisher_id"],
                "series_title": entry["series_title"],
                "owned": entry["owned"],
                "profiles": sorted(entry["profiles"]),
                "cover": _cover_payload(entry["code"], images.get(entry["code"], {})),
            }
        )
    return summaries


def edition_payload(
    store: Store, edition_id: int, images_dir: Path | str | None = None
) -> dict[str, Any] | None:
    edition = store.edition(edition_id)
    collected = store.conn.execute(
        "SELECT * FROM collection_editions WHERE edition_id=?", (edition_id,)
    ).fetchall()
    if edition is None and not collected:
        return None
    first = collected[0] if collected else None
    return {
        "series": _series_payload(
            store,
            edition_id,
            first["edition_slug"] if first else None,
            first["title"] if first else None,
        ),
        "profiles": sorted({row["profile"] for row in collected}),
        "owned_count": first["owned_count"] if first else None,
        "fetched_items": first["fetched_items"] if first else None,
        "comics": comic_summaries(store, edition_id=edition_id, images_dir=images_dir),
    }


def publisher_payload(store: Store, publisher_id: int) -> dict[str, Any] | None:
    row = store.publisher(publisher_id)
    if row is None:
        return None
    editions = [
        {
            "id": edition["id"],
            "slug": edition["slug"],
            "title": edition["title"],
            "edition_type": edition["edition_type"],
            "status": edition["status"],
            "issue_count": edition["issue_count"],
            "language": edition["language"],
            "rating": edition["rating"],
            "votes": edition["votes"],
        }
        for edition in store.conn.execute(
            """
            SELECT id, slug, title, edition_type, status, issue_count, language,
                   rating, votes
            FROM editions WHERE publisher_id=? ORDER BY title
            """,
            (publisher_id,),
        )
    ]
    return {
        "id": row["id"],
        "slug": row["slug"],
        "name": row["name"],
        "comics_total": row["comics_total"],
        "collections_total": row["collections_total"],
        "editions": editions,
    }


def collection_series(store: Store, profile: str) -> list[dict[str, Any]]:
    return [
        {
            "edition_id": row["edition_id"],
            "slug": row["edition_slug"],
            "title": row["title"],
            "owned_count": row["owned_count"],
            "fetched_items": row["fetched_items"],
        }
        for row in store.conn.execute(
            """
            SELECT edition_id, edition_slug, title, owned_count, fetched_items
            FROM collection_editions WHERE profile=? ORDER BY title
            """,
            (profile,),
        )
    ]
