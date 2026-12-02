"""HTML parsers. Every selector is validated against saved fixtures in tests/."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup, Tag

ISSUE_HREF = re.compile(r"^/comics/(?P<code>[^/]+)/(?P<slug>[^/]+)(?:/(?P<number>\d+))?$")
EDITION_HREF = re.compile(r"^/ediciones/(?P<id>\d+)/(?P<slug>[^/]+)$")


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _parse_int(text: str | None) -> int | None:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else None


def _parse_decimal(text: str | None) -> float | None:
    match = re.search(r"\d+(?:[.,]\d+)?", text or "")
    return float(match.group().replace(",", ".")) if match else None


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


# --------------------------------------------------------------- publishers
def parse_publisher(html: str, url: str) -> dict[str, Any] | None:
    soup = _soup(html)
    container = soup.select_one("div[data-item-type='publisher'][data-item-id]")
    if container is None:
        return None

    name = _clean(container.select_one("h1").get_text()) if container.select_one("h1") else ""
    if not name:
        match = re.search(r"^Editorial (.+?) en Whakoom", _clean(soup.title.get_text() if soup.title else ""))
        name = match.group(1) if match else ""

    text = _clean(container.get_text(" "))
    # The main page only renders the comics total; both totals live in meta description.
    meta = soup.select_one("meta[name='description']")
    if meta and meta.get("content"):
        text = f"{text} {meta['content']}"
    comics = _first_int(text, r"([\d.]+)\s+c[oó]mics")
    collections = _first_int(text, r"([\d.]+)\s+colecciones")
    slug_match = re.search(r"/publisher/(\d+)/([^/?#]+)", url)

    return {
        "id": int(container["data-item-id"]),
        "slug": slug_match.group(2) if slug_match else None,
        "name": name,
        "comics_total": comics,
        "collections_total": collections,
        "url": url,
    }


def _first_int(text: str, pattern: str) -> int | None:
    match = re.search(pattern, text)
    return _parse_int(match.group(1)) if match else None


def parse_edition_list(html: str) -> dict[str, Any]:
    """Parse the edition cards used by /publisher/{id}/{slug}/all."""
    soup = _soup(html)
    editions: list[dict[str, Any]] = []
    for anchor in soup.select("ul.v2-edition-list a[data-item-id][href^='/ediciones/']"):
        href = anchor.get("href", "")
        match = EDITION_HREF.match(href)
        if not match:
            continue
        title_node = anchor.select_one("strong")
        issues_text = anchor.select_one(".issues")
        cover = anchor.select_one("img")
        editions.append(
            {
                "id": int(anchor["data-item-id"]),
                "slug": match.group("slug"),
                "title": _clean(title_node.get_text()) if title_node else _clean(anchor.get("title")),
                "edition_type": _clean(_text_of(anchor, ".edition-type")),
                "language": _clean(_text_of(anchor, ".lang")),
                "issue_count": _parse_int(issues_text.get_text()) if issues_text else None,
                "cover_url": cover.get("src") if cover else None,
                "one_shot": "one-shot" in (anchor.get("class") or []),
                "url": href,
            }
        )
    next_link = soup.select_one("p.showmoreitems a[href]")
    return {
        "editions": _dedupe_by_id(editions),
        "next": next_link.get("href") if next_link else None,
    }


def _text_of(node: Tag, selector: str) -> str:
    found = node.select_one(selector)
    return found.get_text() if found else ""


def _dedupe_by_id(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[int, dict[str, Any]] = {}
    for row in rows:
        seen.setdefault(row["id"], row)
    return list(seen.values())


# ------------------------------------------------------------------ editions
def parse_edition(html: str, url: str) -> dict[str, Any] | None:
    soup = _soup(html)
    container = soup.select_one("div[data-item-type='edition'][data-item-id]")
    if container is None:
        return None

    header = container.select_one(".edition-header")
    publisher_link = container.select_one("p.publisher a[href^='/publisher/']")
    publisher_match = re.search(r"/publisher/(\d+)/([^/?#]+)", publisher_link.get("href", "")) if publisher_link else None

    summary = {}
    for item in container.select("ul.info-summary li"):
        title = _clean(_text_of(item, ".title")).lower()
        value = _clean(_text_of(item, ".value"))
        if "voto" in title:
            summary["votes"] = _parse_int(title)
        elif "lo tienen" in title:
            summary["owners"] = _parse_int(value) if value.isdigit() else None
        elif value and not title:
            summary["language"] = value
        elif item.select_one(".flag") and title:
            summary["language"] = _clean(item.select_one(".title").get_text())
        rating = item.select_one("[itemprop='ratingValue']")
        if rating:
            summary["rating"] = _parse_decimal(rating.get_text())

    about = container.select_one("h2.about-edition")
    about_text = _clean(about.find_next_sibling("p").get_text()) if about and about.find_next_sibling("p") else None
    synopsis_node = container.select_one(".wiki-text p")
    authors = _parse_authors(container)
    issues = _parse_issue_links(container)
    other_editions = _parse_other_editions(container, exclude_id=int(container["data-item-id"]))
    slug_match = re.search(r"/ediciones/(\d+)/([^/?#]+)", url)

    return {
        "id": int(container["data-item-id"]),
        "slug": slug_match.group(2) if slug_match else None,
        "title": _clean(_text_of(header, "h1")) if header else None,
        "publisher_id": int(publisher_match.group(1)) if publisher_match else None,
        "publisher_slug": publisher_match.group(2) if publisher_match else None,
        "publisher_name": _clean(publisher_link.get_text()) if publisher_link else None,
        "issue_count": _parse_int(_text_of(container, "p.edition-issues")),
        "edition_type": _clean(_text_of(container, "p.edition-type")) or None,
        "status": _clean(_text_of(container, "p.status")) or None,
        "language": summary.get("language"),
        "rating": summary.get("rating"),
        "votes": summary.get("votes"),
        "owners": summary.get("owners"),
        "cover_url": header.get("data-item-img") if header else None,
        "about": about_text or None,
        "synopsis": _clean(synopsis_node.get_text()) if synopsis_node else None,
        "authors": authors,
        "issues": issues,
        "other_editions": other_editions,
        "url": url,
    }


def _parse_authors(container: Tag) -> list[dict[str, str]]:
    authors: list[dict[str, str]] = []
    heading = container.select_one("h3.autores")
    if heading is None:
        return authors
    paragraph = heading.find_next_sibling("p")
    if paragraph is None:
        return authors
    roles_text = _clean(paragraph.get_text(" "))
    for anchor in paragraph.select("a[href^='/autores/']"):
        match = re.search(r"/autores/(\d+)/", anchor.get("href", ""))
        authors.append(
            {
                "id": match.group(1) if match else "",
                "name": _clean(anchor.get_text()),
                "roles": roles_text.replace(_clean(anchor.get_text()), "").strip(" ()"),
            }
        )
    return authors


def _parse_issue_links(container: Tag) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for anchor in container.select("a[href^='/comics/']"):
        match = ISSUE_HREF.match(anchor.get("href", ""))
        if not match:
            continue
        cover = anchor.select_one("img")
        issues.append(
            {
                "code": match.group("code"),
                "edition_slug": match.group("slug"),
                "number": int(match.group("number")) if match.group("number") else None,
                "title": _clean(anchor.get("title")) or None,
                "cover_url": cover.get("src") if cover else None,
            }
        )
    return list({issue["code"]: issue for issue in issues}.values())


def _parse_other_editions(container: Tag, exclude_id: int) -> list[dict[str, Any]]:
    others: list[dict[str, Any]] = []
    for anchor in container.select("a[href^='/ediciones/']"):
        match = EDITION_HREF.match(anchor.get("href", ""))
        if not match or int(match.group("id")) == exclude_id:
            continue
        others.append(
            {
                "id": int(match.group("id")),
                "slug": match.group("slug"),
                "title": _clean(anchor.get("title")) or _clean(anchor.get_text()),
            }
        )
    return list({row["id"]: row for row in others}.values())


# ---------------------------------------------------------------- new titles
def parse_newtitles(html: str) -> list[dict[str, Any]]:
    soup = _soup(html)
    root = soup.select_one("#weekly-news") or soup
    rows: list[dict[str, Any]] = []

    for heading in root.select("h2"):
        section = _clean(heading.get_text())
        for sibling in heading.find_next_siblings():
            if sibling.name == "h2":
                break
            for anchor in sibling.select("a[href^='/comics/']") if sibling.name != "a" else [sibling]:
                row = _parse_release_anchor(anchor, section)
                if row:
                    rows.append(row)

    # Fallback for any release link outside a titled block.
    for anchor in root.select("a[href^='/comics/']"):
        if not any(row["code"] == _code_of(anchor) for row in rows):
            row = _parse_release_anchor(anchor, None)
            if row:
                rows.append(row)

    return list({row["code"]: row for row in rows}.values())


def _code_of(anchor: Tag) -> str | None:
    match = ISSUE_HREF.match(anchor.get("href", ""))
    return match.group("code") if match else None


def _parse_release_anchor(anchor: Tag, section: str | None) -> dict[str, Any] | None:
    match = ISSUE_HREF.match(anchor.get("href", ""))
    if not match:
        return None
    label = _clean(anchor.get("title")) or _clean(anchor.get_text(" "))
    name, edition_format, number = _split_release_label(label)
    cover = anchor.select_one("img")
    return {
        "code": match.group("code"),
        "edition_slug": match.group("slug"),
        "number": number if number is not None else (int(match.group("number")) if match.group("number") else None),
        "title": name,
        "format": edition_format,
        "cover_url": cover.get("src") if cover else None,
        "section": section,
    }


def _split_release_label(label: str) -> tuple[str, str | None, int | None]:
    number = None
    number_match = re.search(r"#(\d+)\s*$", label)
    if number_match:
        number = int(number_match.group(1))
        label = label[: number_match.start()].strip()

    edition_format = None
    format_match = re.search(r"\(([^()]*)\)\s*$", label)
    if format_match:
        edition_format = format_match.group(1).strip()
        label = label[: format_match.start()].strip()

    return label, edition_format, number


# ------------------------------------------------------------------- explore
def parse_explore(html: str) -> dict[str, Any]:
    soup = _soup(html)
    editions: list[dict[str, Any]] = []
    scope = soup.select_one("#content") or soup
    for anchor in scope.select("a[href^='/ediciones/']"):
        match = EDITION_HREF.match(anchor.get("href", "").split("?", 1)[0])
        if not match:
            continue
        editions.append(
            {
                "id": int(match.group("id")),
                "slug": match.group("slug"),
                "title": _clean(anchor.get("title")) or _clean(anchor.get_text(" ")),
            }
        )
    next_link = soup.select_one("a[href*='explore?page=']")
    return {"editions": _dedupe_by_id(editions), "next": next_link.get("href") if next_link else None}
