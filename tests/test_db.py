import json

from scraper.db import Store


def test_upserts_keep_existing_values(tmp_path):
    store = Store(tmp_path / "test.db")
    store.upsert_publisher(
        {"id": 15389, "slug": "ovni_press", "name": "Ovni Press",
         "comics_total": 1950, "collections_total": 628, "url": "/publisher/15389/ovni_press"}
    )
    store.upsert_edition(
        {"id": 399983, "publisher_id": 15389, "slug": "attack_on_titan", "title": "Attack on Titan",
         "edition_type": "Rústica con solapas", "status": "Terminada", "issue_count": 34,
         "language": "Español (Argentina)", "rating": 4.7, "votes": 119, "owners": 0,
         "cover_url": "https://i1.whakoom.com/x.jpg", "about": "Poster", "synopsis": "Sinopsis",
         "authors": [{"name": "Hajime Isayama"}], "url": "/ediciones/399983/attack_on_titan"}
    )
    # A stub from the publisher list must not wipe the detail fields.
    store.upsert_edition({"id": 399983, "publisher_id": 15389, "title": "Attack on Titan"})
    row = store.edition(399983)
    assert row["edition_type"] == "Rústica con solapas"
    assert row["about"] == "Poster"
    assert json.loads(row["authors"])[0]["name"] == "Hajime Isayama"

    store.upsert_issues(399983, [{"code": "yHb1p", "edition_slug": "attack_on_titan",
                                  "title": "Attack on Titan #1", "number": 1,
                                  "cover_url": None}], source="edition")
    store.upsert_issues(None, [{"code": "yHb1p", "edition_slug": "attack_on_titan",
                                "title": None, "number": 1, "cover_url": "https://x/y.jpg",
                                "format": "Grapa", "section": "Estrenos"}], source="newtitles")
    issue = store.conn.execute("SELECT * FROM issues WHERE code='yHb1p'").fetchone()
    assert issue["edition_id"] == 399983
    assert issue["cover_url"] == "https://x/y.jpg"
    assert issue["sources"] == "edition,newtitles"

    out = tmp_path / "export.json"
    store.export(out)
    exported = json.loads(out.read_text(encoding="utf-8"))
    assert exported["issues"][0]["code"] == "yHb1p"
    assert store.stats() == {"publishers": 1, "editions": 1, "issues": 1}
    store.close()


def test_link_issues_by_slug_only_when_unambiguous(tmp_path):
    store = Store(tmp_path / "link.db")
    store.upsert_edition({"id": 1, "slug": "absolute_batman", "title": "Absolute Batman"})
    store.upsert_edition({"id": 2, "slug": "duplicated", "title": "Dup A"})
    store.upsert_edition({"id": 3, "slug": "duplicated", "title": "Dup B"})
    store.upsert_issues(None, [{"code": "aaa", "edition_slug": "absolute_batman"}], source="newtitles")
    store.upsert_issues(None, [{"code": "bbb", "edition_slug": "duplicated"}], source="newtitles")
    store.upsert_issues(None, [{"code": "ccc", "edition_slug": "unknown"}], source="newtitles")

    assert store.link_issues_by_slug() == 1
    rows = {r["code"]: r["edition_id"] for r in store.conn.execute("SELECT code, edition_id FROM issues")}
    assert rows == {"aaa": 1, "bbb": None, "ccc": None}
    store.close()
