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
    assert store.stats() == {
        "publishers": 1, "editions": 1, "issues": 1,
        "collection_editions": 0, "collection_items": 0, "collection_images": 0,
    }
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


def test_collection_items_upsert_and_replace(tmp_path):
    store = Store(tmp_path / "collection.db")
    store.upsert_collection_edition(
        "demo",
        {"edition_id": 111, "edition_slug": "serie_de_prueba", "title": "Serie de Prueba",
         "owned_count": 2, "fetched_items": 2, "cover_url": None, "url": "/ediciones/111/serie_de_prueba"},
    )
    items = [
        {"code": "AAA1", "comic_slug": "serie_de_prueba", "series_title": "Serie de Prueba",
         "title": "El comienzo", "number": 1, "cover_url": "https://x/1.jpg",
         "url": "/comics/AAA1/serie_de_prueba/1"},
        {"code": "BBB2", "comic_slug": "serie_de_prueba", "series_title": "Serie de Prueba",
         "title": None, "number": 2, "cover_url": "https://x/2.jpg",
         "url": "/comics/BBB2/serie_de_prueba/2"},
    ]
    store.upsert_collection_items("demo", 111, "serie_de_prueba", items)
    assert [row["code"] for row in store.collection_items("demo")] == ["AAA1", "BBB2"]

    # A completed re-crawl with one comic removes the one the user no longer owns.
    store.upsert_collection_items("demo", 111, "serie_de_prueba", [items[0]])
    assert [row["code"] for row in store.collection_items("demo")] == ["AAA1"]

    # A partial crawl (replace=False) keeps previously known comics.
    store.upsert_collection_items("demo", 111, "serie_de_prueba", [items[1]], replace=False)
    assert [row["code"] for row in store.collection_items("demo")] == ["AAA1", "BBB2"]

    assert store.stats()["collection_editions"] == 1
    assert store.stats()["collection_items"] == 2
    store.close()


def test_catalog_images_are_tracked_per_publisher(tmp_path):
    store = Store(tmp_path / "catalog.db")
    store.upsert_edition({"id": 1, "publisher_id": 2, "slug": "serie", "title": "Serie"})
    store.upsert_edition({"id": 2, "publisher_id": 99, "slug": "otra", "title": "Otra"})
    store.upsert_issues(
        1,
        [
            {"code": "AAA1", "edition_slug": "serie", "title": "Uno", "number": 1,
             "cover_url": "https://i1.whakoom.com/small/aa.jpg"},
            {"code": "BBB2", "edition_slug": "serie", "title": "Dos", "number": 2,
             "cover_url": None},
        ],
        source="edition",
    )
    store.upsert_issues(
        2,
        [{"code": "CCC3", "edition_slug": "otra", "title": "Tres", "number": 1,
          "cover_url": "https://i1.whakoom.com/small/cc.jpg"}],
        source="edition",
    )

    targets = store.catalog_image_targets(2, "large")
    assert [row["code"] for row in targets] == ["AAA1"]
    assert targets[0]["image_file"] is None

    store.record_catalog_image("AAA1", "large", "data/images/large/AAA1.jpg", 100, None)
    targets = store.catalog_image_targets(2, "large")
    assert targets[0]["image_file"] == "data/images/large/AAA1.jpg"

    index_path = tmp_path / "publisher-2-large.csv"
    assert store.export_catalog_image_index(2, "large", index_path) == 1
    header, row = index_path.read_text(encoding="utf-8").splitlines()
    assert header == "code,file,bytes,edition_id,series_title,title,number"
    assert row == "AAA1,data/images/large/AAA1.jpg,100,1,Serie,Uno,1"
    store.close()


def test_edition_is_fetched_only_after_the_detail_page_is_marked(tmp_path):
    store = Store(tmp_path / "marker.db")
    # A stub from the publisher list has no `about`, and that must not count.
    store.upsert_edition({"id": 7, "publisher_id": 2, "slug": "serie", "title": "Serie",
                          "issue_count": 12})
    assert store.edition_is_fetched(7) is False

    store.mark_edition_fetched(7)
    assert store.edition_is_fetched(7) is True

    # A later stub upsert must not clear the marker.
    store.upsert_edition({"id": 7, "publisher_id": 2, "title": "Serie"})
    assert store.edition_is_fetched(7) is True
    store.close()


def test_old_databases_get_the_detail_marker(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE editions (id INTEGER PRIMARY KEY, publisher_id INTEGER, slug TEXT,"
        " title TEXT, about TEXT, synopsis TEXT, fetched_at TEXT)"
    )
    conn.execute(
        "CREATE TABLE crawl_log (url TEXT PRIMARY KEY, outcome TEXT, message TEXT, at TEXT)"
    )
    conn.execute("INSERT INTO editions (id, title, about) VALUES (1, 'Con about', 'x')")
    conn.execute("INSERT INTO editions (id, title) VALUES (2, 'Sin about')")
    conn.execute("INSERT INTO editions (id, title) VALUES (3, 'Solo log')")
    conn.execute("INSERT INTO crawl_log (url, outcome) VALUES ('/ediciones/3/serie', 'ok')")
    conn.commit()
    conn.close()

    store = Store(path)
    assert store.edition_is_fetched(1) is True
    assert store.edition_is_fetched(2) is False
    assert store.edition_is_fetched(3) is True
    store.close()


def test_collection_images_are_recorded_and_indexed(tmp_path):
    store = Store(tmp_path / "images.db")
    items = [
        {"code": "AAA1", "comic_slug": "serie_de_prueba", "series_title": "Serie de Prueba",
         "title": "El comienzo", "number": 1,
         "cover_url": "https://i1.whakoom.com/small/aa/cover.jpg",
         "url": "/comics/AAA1/serie_de_prueba/1"},
        {"code": "BBB2", "comic_slug": "serie_de_prueba", "series_title": "Serie de Prueba",
         "title": None, "number": 2, "cover_url": None,
         "url": "/comics/BBB2/serie_de_prueba/2"},
    ]
    store.upsert_collection_items("demo", 111, "serie_de_prueba", items)

    targets = store.collection_image_targets("demo", "large")
    assert [row["code"] for row in targets] == ["AAA1"]
    assert targets[0]["image_file"] is None

    store.record_collection_image(
        "demo", "AAA1", "large", "data/images/large/AAA1.jpg", 123, targets[0]["cover_url"]
    )
    targets = store.collection_image_targets("demo", "large")
    assert targets[0]["image_file"] == "data/images/large/AAA1.jpg"
    assert targets[0]["image_bytes"] == 123

    # Each size is independent: downloading medium later must not replace large.
    store.record_collection_image("demo", "AAA1", "medium", "data/images/medium/AAA1.jpg", 50, None)
    assert len(store.collection_image_targets("demo", "large")) == 1
    assert len(store.collection_image_targets("demo", "medium")) == 1

    index_path = tmp_path / "index-large.csv"
    assert store.export_image_index("demo", "large", index_path) == 1
    header, row = index_path.read_text(encoding="utf-8").splitlines()
    assert header.startswith("code,file,bytes,image_url")
    assert row.startswith("AAA1,data/images/large/AAA1.jpg,123,")
    store.close()
