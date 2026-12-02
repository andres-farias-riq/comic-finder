import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from scraper.api import create_app
from scraper.db import Store

JPEG = b"\xff\xd8\xff\xe0" + b"fake jpeg body"

ITEM = {
    "code": "AAA1",
    "comic_slug": "serie_de_prueba",
    "series_title": "Serie de Prueba (etiqueta del perfil)",
    "title": "El comienzo",
    "number": 1,
    "cover_url": "https://i1.whakoom.com/small/aa/cover.jpg",
    "url": "/comics/AAA1/serie_de_prueba/1",
}


def seed(tmp_path: Path) -> tuple[Path, Path]:
    db_path = tmp_path / "api.db"
    images_dir = tmp_path / "images"
    image = images_dir / "large" / "AAA1.jpg"
    image.parent.mkdir(parents=True)
    image.write_bytes(JPEG)

    store = Store(db_path)
    store.upsert_publisher(
        {"id": 15389, "slug": "ovni_press", "name": "Ovni Press",
         "comics_total": 1950, "collections_total": 628,
         "url": "/publisher/15389/ovni_press"}
    )
    store.upsert_edition(
        {"id": 111, "publisher_id": 15389, "slug": "serie_de_prueba",
         "title": "Serie de Prueba", "edition_type": "Grapa 24 pp",
         "status": "En curso", "issue_count": 3, "language": "Español (Argentina)",
         "rating": 4.2, "votes": 10, "about": "Una serie", "synopsis": "Sinopsis",
         "authors": [{"name": "Autora de Prueba"}],
         "url": "/ediciones/111/serie_de_prueba"}
    )
    store.upsert_issues(
        111,
        [
            {"code": "AAA1", "edition_slug": "serie_de_prueba", "title": "El comienzo",
             "number": 1, "cover_url": ITEM["cover_url"]},
            {"code": "BBB2", "edition_slug": "serie_de_prueba", "title": "El final",
             "number": 2, "cover_url": "https://i1.whakoom.com/small/bb/cover.jpg",
             "format": "Grapa 24 pp", "section": "Estrenos"},
        ],
        source="edition",
    )
    store.upsert_collection_edition(
        "demo",
        {"edition_id": 111, "edition_slug": "serie_de_prueba", "title": "Serie de Prueba",
         "owned_count": 1, "fetched_items": 1, "cover_url": None,
         "url": "/ediciones/111/serie_de_prueba"},
    )
    store.upsert_collection_items("demo", 111, "serie_de_prueba", [ITEM])
    store.record_collection_image("demo", "AAA1", "large", str(image), len(JPEG), None)
    store.close()
    return db_path, images_dir


@pytest.fixture()
def client(tmp_path):
    db_path, images_dir = seed(tmp_path)
    return TestClient(create_app(db_path=db_path, images_dir=images_dir))


def test_health_and_root(client):
    assert client.get("/api/v1/health").json()["status"] == "ok"
    assert client.get("/").json()["api"] == "/api/v1"


def test_comic_payload_is_local_only(client):
    response = client.get("/api/v1/comics/AAA1")
    assert response.status_code == 200
    comic = response.json()

    assert comic["code"] == "AAA1"
    assert comic["number"] == 1
    assert comic["title"] == "El comienzo"
    assert comic["owned"] is True
    assert comic["profiles"] == ["demo"]
    assert comic["series"]["title"] == "Serie de Prueba"
    assert comic["series"]["publisher"] == {
        "id": 15389, "slug": "ovni_press", "name": "Ovni Press"
    }
    assert comic["series"]["authors"] == [{"name": "Autora de Prueba"}]
    assert comic["release"] == {"format": None, "section": None}
    assert comic["cover"] == {
        "url": "/api/v1/comics/AAA1/cover?size=large",
        "default_size": "large",
        "available_sizes": ["large"],
        "bytes": {"large": len(JPEG)},
    }

    # The whole answer must be local: no Whakoom URLs anywhere.
    body = json.dumps(comic)
    assert "whakoom" not in body.lower()
    assert "http" not in body.lower()
    assert "cover_url" not in body
    assert "image_url" not in body


def test_comic_from_catalog_is_not_owned(client):
    comic = client.get("/api/v1/comics/BBB2").json()
    assert comic["owned"] is False
    assert comic["series"]["title"] == "Serie de Prueba"
    assert comic["release"] == {"format": "Grapa 24 pp", "section": "Estrenos"}
    assert comic["cover"]["url"] is None
    assert comic["cover"]["available_sizes"] == []
    assert comic["profiles"] == []


def test_missing_comic_returns_structured_404(client):
    response = client.get("/api/v1/comics/NOPE")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_list_search_filters_and_pagination(client):
    all_comics = client.get("/api/v1/comics").json()
    assert all_comics["total"] == 2
    assert [item["code"] for item in all_comics["items"]] == ["AAA1", "BBB2"]

    owned = client.get("/api/v1/comics", params={"owned": "true"}).json()
    assert [item["code"] for item in owned["items"]] == ["AAA1"]

    searched = client.get("/api/v1/comics", params={"q": "final"}).json()
    assert [item["code"] for item in searched["items"]] == ["BBB2"]

    by_publisher = client.get(
        "/api/v1/comics", params={"publisher_id": 15389}
    ).json()
    assert [item["code"] for item in by_publisher["items"]] == ["AAA1", "BBB2"]
    assert by_publisher["items"][0]["publisher_id"] == 15389
    assert client.get(
        "/api/v1/comics", params={"publisher_id": 999}
    ).json()["total"] == 0

    first = client.get("/api/v1/comics", params={"page": 1, "page_size": 1}).json()
    assert len(first["items"]) == 1
    assert first["next"].endswith("page=2")
    assert first["previous"] is None


def test_batch_returns_found_and_missing(client):
    response = client.post("/api/v1/comics/batch", json={"codes": ["AAA1", "NOPE"]})
    assert response.status_code == 200
    body = response.json()
    assert [item["code"] for item in body["items"]] == ["AAA1"]
    assert body["missing"] == ["NOPE"]

    assert client.post("/api/v1/comics/batch", json={"codes": []}).status_code == 400
    assert client.post("/api/v1/comics/batch", json={}).status_code == 400


def test_edition_and_publisher(client):
    edition = client.get("/api/v1/editions/111").json()
    assert edition["series"]["title"] == "Serie de Prueba"
    assert edition["profiles"] == ["demo"]
    assert edition["owned_count"] == 1
    assert [comic["code"] for comic in edition["comics"]] == ["AAA1", "BBB2"]

    publisher = client.get("/api/v1/publishers/15389").json()
    assert publisher["name"] == "Ovni Press"
    assert [row["id"] for row in publisher["editions"]] == [111]
    assert client.get("/api/v1/editions/999").status_code == 404
    assert client.get("/api/v1/publishers/999").status_code == 404


def test_collection_endpoints(client):
    series = client.get("/api/v1/collection", params={"profile": "demo"}).json()
    assert series["total"] == 1
    assert series["series"][0]["edition_id"] == 111

    comics = client.get(
        "/api/v1/collection/comics", params={"profile": "demo"}
    ).json()
    assert comics["total"] == 1
    assert comics["profile"] == "demo"
    assert comics["items"][0]["code"] == "AAA1"


def test_cover_is_served_from_disk_with_etag(client):
    response = client.get("/api/v1/comics/AAA1/cover")
    assert response.status_code == 200
    assert response.content == JPEG
    assert response.headers["content-type"] == "image/jpeg"
    etag = response.headers["etag"]
    assert etag

    cached = client.get(
        "/api/v1/comics/AAA1/cover", headers={"if-none-match": etag}
    )
    assert cached.status_code == 304

    missing_size = client.get("/api/v1/comics/AAA1/cover", params={"size": "medium"})
    assert missing_size.status_code == 404
    assert missing_size.json()["error"]["code"] == "image_not_found"

    assert client.get("/api/v1/comics/BBB2/cover").status_code == 404


def test_catalog_cover_on_disk_without_db_row(tmp_path):
    db_path, images_dir = seed(tmp_path)
    (images_dir / "medium").mkdir()
    (images_dir / "medium" / "BBB2.jpg").write_bytes(JPEG)
    client = TestClient(create_app(db_path=db_path, images_dir=images_dir))

    comic = client.get("/api/v1/comics/BBB2").json()
    assert comic["cover"] == {
        "url": "/api/v1/comics/BBB2/cover?size=medium",
        "default_size": "medium",
        "available_sizes": ["medium"],
        "bytes": {"medium": len(JPEG)},
    }

    cover = client.get("/api/v1/comics/BBB2/cover")
    assert cover.status_code == 200
    assert cover.content == JPEG
    assert cover.headers["content-type"] == "image/jpeg"


def test_api_key_guards_data_but_not_health(tmp_path):
    db_path, images_dir = seed(tmp_path)
    protected = TestClient(
        create_app(db_path=db_path, images_dir=images_dir, api_key="secret")
    )
    assert protected.get("/api/v1/health").status_code == 200
    unauthorized = protected.get("/api/v1/comics/AAA1")
    assert unauthorized.status_code == 401
    assert unauthorized.json()["error"]["code"] == "unauthorized"
    allowed = protected.get(
        "/api/v1/comics/AAA1", headers={"authorization": "Bearer secret"}
    )
    assert allowed.status_code == 200
