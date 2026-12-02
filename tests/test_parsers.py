from pathlib import Path

from scraper import parsers
from scraper.robots import RobotsGate

FIXTURES = Path(__file__).parent / "fixtures"


def html(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_robots_denies_comics_but_allows_editions():
    gate = RobotsGate(
        "https://www.whakoom.com",
        "ComicFinderBot/0.1",
        (FIXTURES / "robots.txt").read_text(encoding="utf-8"),
    )
    assert not gate.can_fetch("https://www.whakoom.com/comics/yHb1p/attack_on_titan/1")
    assert gate.can_fetch("https://www.whakoom.com/ediciones/399983/attack_on_titan-rustica_con_solapas")
    assert gate.can_fetch("https://www.whakoom.com/publisher/15389/ovni_press/all")


def test_parse_publisher():
    publisher = parsers.parse_publisher(
        html("publisher.html"), "https://www.whakoom.com/publisher/15389/ovni_press"
    )
    assert publisher["id"] == 15389
    assert publisher["slug"] == "ovni_press"
    assert publisher["name"] == "Ovni Press"
    assert publisher["comics_total"] == 1950
    assert publisher["collections_total"] == 628


def test_parse_edition_list_paginates():
    parsed = parsers.parse_edition_list(html("publisher_all.html"))
    assert len(parsed["editions"]) == 30
    first = parsed["editions"][0]
    assert first["id"] == 531949
    assert first["title"] == "¿Quieres ser Deadpool?"
    assert first["edition_type"] == "Rústica 144 pp"
    assert first["language"] == "Español (Argentina)"
    assert parsed["next"].endswith("?_p=2")


def test_parse_edition():
    edition = parsers.parse_edition(
        html("edition.html"),
        "https://www.whakoom.com/ediciones/399983/attack_on_titan-rustica_con_solapas",
    )
    assert edition["id"] == 399983
    assert edition["slug"] == "attack_on_titan-rustica_con_solapas"
    assert edition["title"] == "Attack on Titan"
    assert edition["publisher_id"] == 15389
    assert edition["publisher_name"] == "Ovni Press"
    assert edition["issue_count"] == 34
    assert edition["edition_type"] == "Rústica con solapas"
    assert edition["status"] == "Terminada"
    assert edition["language"] == "Español (Argentina)"
    assert edition["rating"] == 4.7
    assert edition["votes"] == 119
    assert edition["cover_url"].startswith("https://i1.whakoom.com/")
    assert edition["authors"][0]["name"] == "Hajime Isayama"
    assert [issue["number"] for issue in edition["issues"]][:3] == [1, 2, 3]
    assert all(issue["code"] for issue in edition["issues"])
    assert edition["other_editions"]


def test_parse_newtitles():
    releases = parsers.parse_newtitles(html("newtitles.html"))
    assert len(releases) > 100
    by_code = {row["code"]: row for row in releases}
    absolute = by_code["jn5T4"]
    assert absolute["title"] == "Absolute Batman"
    assert absolute["format"] == "Grapa 24 pp"
    assert absolute["number"] == 20
    assert absolute["edition_slug"] == "absolute_batman"


def test_parse_explore():
    parsed = parsers.parse_explore(html("explore.html"))
    ids = {row["id"] for row in parsed["editions"]}
    assert 1241 in ids
    assert parsed["next"] and "page=2" in parsed["next"]
