"""HTML parsers. Every selector is validated against saved fixtures in tests/."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup, Tag

ISSUE_HREF = re.compile(
    r"^/comics/(?P<code>[^/]+)/(?P<slug>[^/]+)(?:/(?P<number>\d+(?:\.\d+)?))?$"
)
EDITION_HREF = re.compile(r"^/ediciones/(?P<id>\d+)/(?P<slug>[^/]+)$")


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _parse_int(text: str | None) -> int | None:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else None


def _parse_decimal(text: str | None) -> float | None:
    match = re.search(r"\d+(?:[.,]\d+)?", text or "")
    return float(match.group().replace(",", ".")) if match else None


def _parse_number(text: str | None) -> int | float | None:
    """Issue numbers can be decimals (`#22.1`, `#5.5`)."""
    match = re.search(r"\d+(?:\.\d+)?", text or "")
    if not match:
        return None
    value = match.group()
    return float(value) if "." in value else int(value)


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
        return _parse_one_shot_edition(soup, url)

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


def _parse_one_shot_edition(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    """Some one-shot editions are served with the single-comic layout.

    The page lives under /ediciones/ (allowed) even though its container says
    `data-item-type='comic'`. We never follow the /comics/ link it shows; we
    only record the edition and its single issue from this page.
    """
    outer = soup.select_one("div[data-item-type='comic'][data-item-id]")
    detail = soup.select_one("div.comic-detail")
    slug_match = re.search(r"/ediciones/(\d+)/([^/?#]+)", url)
    if outer is None or detail is None or slug_match is None:
        return None

    publisher_link = detail.select_one("p.lang-pub a[href^='/publisher/']")
    publisher_match = (
        re.search(r"/publisher/(\d+)/([^/?#]+)", publisher_link.get("href", ""))
        if publisher_link
        else None
    )
    code = outer.get("data-item-id")
    title = _clean(_text_of(detail, "h1")) or None
    cover = detail.select_one("p.comic-cover img")
    cover_url = cover.get("src") if cover else None
    about_node = detail.select_one(".about-this-edition p")
    synopsis_node = detail.select_one(".wiki-text p")
    issue = None
    if code:
        issue = {
            "code": code,
            "edition_slug": slug_match.group(2),
            "title": title,
            "number": 1,
            "cover_url": cover_url,
        }
    rating = detail.select_one("[itemprop='ratingValue']")
    votes = detail.select_one("[itemprop='ratingCount']")

    return {
        "id": int(slug_match.group(1)),
        "slug": slug_match.group(2),
        "title": title,
        "publisher_id": int(publisher_match.group(1)) if publisher_match else None,
        "publisher_slug": publisher_match.group(2) if publisher_match else None,
        "publisher_name": _clean(publisher_link.get_text()) if publisher_link else None,
        "issue_count": 1,
        "edition_type": _clean(_text_of(detail, "p.format")) or None,
        "status": None,
        "language": _clean(_text_of(detail, "[itemprop='inLanguage']")) or None,
        "rating": _parse_decimal(rating.get_text()) if rating else None,
        "votes": _parse_int(votes.get_text()) if votes else None,
        "owners": None,
        "cover_url": cover_url,
        "about": _clean(about_node.get_text()) if about_node else None,
        "synopsis": _clean(synopsis_node.get_text()) if synopsis_node else None,
        "authors": _parse_authors(detail),
        "issues": [issue] if issue else [],
        "other_editions": [],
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
                "number": _parse_number(match.group("number")),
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
        "number": number if number is not None else _parse_number(match.group("number")),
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


# ------------------------------------------------------------ profile series
def parse_profile_series(html: str) -> dict[str, Any]:
    """Parse the series cards on /{user}/collection and its PProfilePage pages.

    Each card links to an edition the user owns at least one comic of. The
    "Tiene N" link states how many, but it is absent for one-shot editions, so
    `owned_count` may be None even though the series is in the collection.
    """
    soup = _soup(html)
    rows: list[dict[str, Any]] = []
    # The full page wraps the cards in ul.ct-edition-list; PProfilePage returns
    # bare <li> fragments with no list element around them.
    items = soup.select("ul.ct-edition-list li") or soup.select("li")
    for item in items:
        anchor = item.select_one("p.title a[href^='/ediciones/']") or item.select_one(
            "a[href^='/ediciones/']"
        )
        if anchor is None:
            continue
        href = anchor.get("href", "").split("?", 1)[0]
        match = EDITION_HREF.match(href)
        if not match:
            continue
        cover = item.select_one("p.image img") or item.select_one("img")
        span = item.select_one("p.title span")
        rows.append(
            {
                "id": int(match.group("id")),
                "slug": match.group("slug"),
                "title": _clean(anchor.get_text()) or _clean(anchor.get("title")) or None,
                "owned_count": _first_int(_clean(span.get_text()), r"Tiene\s+([\d.]+)") if span else None,
                "cover_url": cover.get("src") if cover else None,
                "url": href,
            }
        )

    next_page = _parse_int(_hidden_value(soup, "hdNextPage"))
    mode = _parse_int(_hidden_value(soup, "hdMode"))
    return {"series": _dedupe_by_id(rows), "next_page": next_page, "mode": mode if mode is not None else 0}


def _hidden_value(soup: BeautifulSoup, element_id: str) -> str | None:
    node = soup.select_one(f"input#{element_id}")
    return node.get("value") if node else None


# ------------------------------------------------------------ profile comics
def parse_profile_comics(html: str) -> list[dict[str, Any]]:
    """Parse the owned-comic cards returned by /pwkws.asmx/EditionPage."""
    soup = _soup(html)
    rows: list[dict[str, Any]] = []
    for anchor in soup.select("a[href^='/comics/']"):
        match = ISSUE_HREF.match(anchor.get("href", "").split("?", 1)[0])
        if not match:
            continue
        cover = anchor.select_one("img")
        series = anchor.select_one("strong")
        subtitle = anchor.select_one("span.title")
        number = _parse_number(match.group("number"))
        if number is None:
            number = _parse_number(_text_of(anchor, ".issue-number"))
        rows.append(
            {
                "code": match.group("code"),
                "comic_slug": match.group("slug"),
                "series_title": _clean(series.get_text()) if series else None,
                "title": _clean(subtitle.get_text()) if subtitle else None,
                "number": number,
                "cover_url": cover.get("src") if cover else None,
                "url": anchor.get("href"),
            }
        )
    return list({row["code"]: row for row in rows}.values())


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
