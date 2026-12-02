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


def test_parse_edition_served_as_a_single_comic():
    page = """
    <html><body>
      <div class="pub-detail" data-item-id="Hmhrq" data-item-type="comic">
        <div class="bi-detail comic-detail" data-item-id="914144" data-item-type="comic">
          <div class="b-info">
            <h1 itemprop="name"><span>.hack - Especial</span></h1>
            <p class="comic-cover">
              <a class="fancybox" href="https://i1.whakoom.com/large/3f/1d/x.jpg">
                <img alt=".hack - Especial" src="https://i1.whakoom.com/small/3f/1d/x.jpg"/>
              </a>
            </p>
          </div>
          <p class="format">Grapa</p>
          <p class="lang-pub">
            <span itemprop="inLanguage">Español (España)</span>
            <span itemprop="publisher"><a href="/publisher/2/norma_editorial">Norma Editorial</a></span>
          </p>
          <div class="about-this-edition"><p>Grapa promocional.</p></div>
          <div class="wiki-text"><p>Sinopsis de prueba.</p></div>
          <div class="authors"><h3 class="autores">Autores</h3>
            <p><a href="/autores/31/x">Tatsuya Hamazaki</a> (Guion)</p>
          </div>
          <div class="rating"><span itemprop="ratingValue">3,5</span>
            <span itemprop="ratingCount">4</span></div>
        </div>
      </div>
    </body></html>
    """
    edition = parsers.parse_edition(
        page, "https://www.whakoom.com/ediciones/397128/hack_-_especial-grapa"
    )
    assert edition["id"] == 397128
    assert edition["title"] == ".hack - Especial"
    assert edition["publisher_id"] == 2
    assert edition["edition_type"] == "Grapa"
    assert edition["issue_count"] == 1
    assert edition["language"] == "Español (España)"
    assert edition["rating"] == 3.5
    assert edition["votes"] == 4
    assert edition["authors"][0]["name"] == "Tatsuya Hamazaki"
    assert edition["issues"] == [{
        "code": "Hmhrq",
        "edition_slug": "hack_-_especial-grapa",
        "title": ".hack - Especial",
        "number": 1,
        "cover_url": "https://i1.whakoom.com/small/3f/1d/x.jpg",
    }]


def test_parse_newtitles():
    releases = parsers.parse_newtitles(html("newtitles.html"))
    assert len(releases) > 100
    by_code = {row["code"]: row for row in releases}
    absolute = by_code["jn5T4"]
    assert absolute["title"] == "Absolute Batman"
    assert absolute["format"] == "Grapa 24 pp"
    assert absolute["number"] == 20
    assert absolute["edition_slug"] == "absolute_batman"


def test_parse_profile_series():
    parsed = parsers.parse_profile_series(html("profile_series.html"))
    assert parsed["next_page"] == 2
    assert parsed["mode"] == 0
    by_id = {row["id"]: row for row in parsed["series"]}
    assert by_id[111]["slug"] == "serie_de_prueba"
    assert by_id[111]["title"] == "Serie de Prueba"
    assert by_id[111]["owned_count"] == 3
    assert by_id[111]["cover_url"] == "https://example.test/cover1.jpg"
    assert by_id[222]["owned_count"] is None


def test_parse_profile_series_accepts_bare_li_fragment():
    fragment = (
        '<li><div class="content"><p class="image">'
        '<a href="/ediciones/333/otra_serie"><img src="https://example.test/c.jpg" /></a></p>'
        '<p class="title"><a href="/ediciones/333/otra_serie">Otra Serie</a>'
        '<span><a href="/demo?e=333">Tiene 1</a></span></p></div></li>'
    )
    parsed = parsers.parse_profile_series(fragment)
    assert [(row["id"], row["owned_count"]) for row in parsed["series"]] == [(333, 1)]


def test_parse_profile_comics():
    comics = parsers.parse_profile_comics(html("profile_comics.html"))
    assert [row["code"] for row in comics] == ["AAA1", "BBB2"]
    first = comics[0]
    assert first["comic_slug"] == "serie_de_prueba"
    assert first["series_title"] == "Serie de Prueba"
    assert first["title"] == "El comienzo"
    assert first["number"] == 1
    assert first["cover_url"] == "https://example.test/comic1.jpg"
    assert first["url"] == "/comics/AAA1/serie_de_prueba/1"


def test_parse_profile_comics_keeps_decimal_numbers():
    fragment = (
        '<li id="comicWM2L7"><a href="/comics/WM2L7/batman_vol_3/22.1" class="title">'
        '<span class="cover"><img src="https://example.test/c.jpg" /></span>'
        "<strong>Batman Vol. 3</strong>"
        '<span class="issue-number">#22.1</span></a></li>'
    )
    comics = parsers.parse_profile_comics(fragment)
    assert [(row["code"], row["number"]) for row in comics] == [("WM2L7", 22.1)]


def test_parse_explore():
    parsed = parsers.parse_explore(html("explore.html"))
    ids = {row["id"] for row in parsed["editions"]}
    assert 1241 in ids
    assert parsed["next"] and "page=2" in parsed["next"]
