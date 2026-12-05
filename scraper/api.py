"""Read-only HTTP API over the local SQLite database and downloaded covers.

The API never scrapes Whakoom and never returns Whakoom URLs. If an image has
not been downloaded, it does not exist for the API: the cover endpoint answers
404 with the sizes that are actually available.
"""

from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from typing import Annotated, Any

from fastapi import Body, Depends, FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse, Response

from . import config, queries, schemas
from .db import Store
from .images import SAFE_NAME

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")

DESCRIPTION = """\
Read-only access to a local comic catalogue and its downloaded covers.
No Whakoom URLs are exposed and no requests are made to Whakoom.

* **Partial data.** Only what has been crawled is stored. A series can declare
  more issues (`issue_count`) than the comics listed, and a 404 means "not stored
  locally", not "does not exist".
* **Covers** exist only if downloaded. Check `cover.url` before requesting one.
* **Identifiers.** Comics use a string `code`; series (`edition_id`) and
  publishers use integers.
* **Auth** is off unless the server was started with an API key; then send
  `Authorization: Bearer <key>` on everything under `/api/v1/` except health.
* **Errors** are `{"error": {"code", "message"}}`, except parameter validation
  (422), which uses the FastAPI `detail` format.
"""

BATCH_SCHEMA = {
    "properties": {
        "codes": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
            "maxItems": 100,
            "description": "Comic codes; blanks and duplicates are ignored",
        }
    },
    "required": ["codes"],
    "examples": [{"codes": ["AAA1", "BBB2"]}],
}


def _errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {status: {"model": schemas.ErrorResponse} for status in statuses}


def _add_bearer_auth(app: FastAPI) -> None:
    """Document the optional API key; the middleware is what enforces it."""

    def openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        schema["components"]["securitySchemes"] = {
            "bearerAuth": {"type": "http", "scheme": "bearer"}
        }
        for path, operations in schema["paths"].items():
            if path == "/api/v1/health":
                continue
            for operation in operations.values():
                # The empty requirement means "no auth" is also valid.
                operation["security"] = [{}, {"bearerAuth": []}]
                operation["responses"]["401"] = {
                    "description": "Missing or invalid API key",
                    "content": {
                        "application/json": {
                            "schema": {"$ref": "#/components/schemas/ErrorResponse"}
                        }
                    },
                }
        app.openapi_schema = schema
        return schema

    app.openapi = openapi


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)


def _page(
    items: list[dict[str, Any]],
    page: int,
    page_size: int,
    request: Request,
) -> dict[str, Any]:
    total = len(items)
    start = (page - 1) * page_size
    end = start + page_size
    return {
        "items": items[start:end],
        "page": page,
        "page_size": page_size,
        "total": total,
        "next": str(request.url.include_query_params(page=page + 1)) if end < total else None,
        "previous": str(request.url.include_query_params(page=page - 1)) if page > 1 else None,
    }


def _image_path(images_dir: Path, size: str, stored: str) -> Path | None:
    path = Path(stored)
    candidates = (
        [path]
        if path.is_absolute()
        else [Path.cwd() / path, images_dir / size / path.name]
    )
    root = images_dir.resolve()
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved.is_relative_to(root) and resolved.is_file():
            return resolved
    return None


def _disk_covers(images_dir: Path, code: str) -> dict[str, Path]:
    """Covers stored as <images_dir>/<size>/<code>.<ext>, with no DB row."""
    if not SAFE_NAME.fullmatch(code) or not images_dir.is_dir():
        return {}
    found: dict[str, Path] = {}
    for size_dir in sorted(path for path in images_dir.iterdir() if path.is_dir()):
        for extension in IMAGE_EXTENSIONS:
            candidate = size_dir / f"{code}{extension}"
            if candidate.is_file():
                found[size_dir.name] = candidate
                break
    return found


def create_app(
    db_path: Path | str = config.DB_PATH,
    images_dir: Path | str = config.IMAGES_DIR,
    api_key: str | None = None,
    cors_origins: list[str] | None = None,
) -> FastAPI:
    app = FastAPI(
        title="comic-finder API",
        version="1.0.0",
        description=DESCRIPTION,
    )
    app.state.db_path = Path(db_path)
    app.state.images_dir = Path(images_dir)

    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
        )

    if api_key:
        open_paths = {"/api/v1/health", "/docs", "/redoc", "/openapi.json"}

        @app.middleware("http")
        async def require_api_key(request: Request, call_next):
            path = request.url.path
            if path not in open_paths and path.startswith("/api/v1/"):
                header = request.headers.get("authorization", "")
                if header != f"Bearer {api_key}":
                    return JSONResponse(
                        status_code=401,
                        content={
                            "error": {
                                "code": "unauthorized",
                                "message": "missing or invalid API key",
                            }
                        },
                    )
            return await call_next(request)

    @app.exception_handler(ApiError)
    async def api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    def get_store():
        store = Store(app.state.db_path)
        try:
            yield store
        finally:
            store.close()

    @app.get(
        "/api/v1/health",
        summary="Server and database status",
        response_model=schemas.Health,
        response_model_exclude_unset=True,
    )
    def health(store: Store = Depends(get_store)) -> dict[str, Any]:
        return {"status": "ok", "counts": store.stats()}

    @app.get(
        "/api/v1/comics/{code}",
        summary="One comic with all local data",
        response_model=schemas.Comic,
        response_model_exclude_unset=True,
        responses=_errors(404),
    )
    def get_comic(code: str, store: Store = Depends(get_store)) -> dict[str, Any]:
        payload = queries.comic_payload(store, code, images_dir=app.state.images_dir)
        if payload is None:
            raise ApiError(404, "not_found", f"comic {code!r} is not stored")
        return payload

    @app.get(
        "/api/v1/comics",
        summary="Search and filter comics",
        response_model=schemas.ComicPage,
        response_model_exclude_unset=True,
    )
    def list_comics(
        request: Request,
        q: str | None = Query(
            None,
            description="Case-insensitive substring of the code, comic title or series "
            "slug (owned comics: also the series title shown in the collection)",
        ),
        edition_id: int | None = None,
        publisher_id: int | None = None,
        profile: str | None = Query(
            None,
            description="Compute `owned` against this profile only. Does not hide other "
            "comics; combine with `owned=true` for that.",
        ),
        owned: bool | None = None,
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=200),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        items = queries.comic_summaries(
            store,
            profile=profile,
            q=q,
            edition_id=edition_id,
            publisher_id=publisher_id,
            owned=owned,
            images_dir=app.state.images_dir,
        )
        return _page(items, page, page_size, request)

    @app.post(
        "/api/v1/comics/batch",
        summary="Fetch several comics by code",
        response_model=schemas.BatchResponse,
        response_model_exclude_unset=True,
        responses=_errors(400),
    )
    def batch_comics(
        payload: Annotated[dict[str, Any], Body(json_schema_extra=BATCH_SCHEMA)],
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        raw_codes = payload.get("codes")
        if not isinstance(raw_codes, list) or not all(
            isinstance(code, str) for code in raw_codes
        ):
            raise ApiError(400, "invalid_request", "'codes' must be a list of strings")
        codes = [code.strip() for code in raw_codes if code.strip()]
        if not codes:
            raise ApiError(400, "invalid_request", "'codes' must not be empty")
        if len(codes) > 100:
            raise ApiError(400, "invalid_request", "at most 100 codes per request")

        items = []
        missing = []
        for code in dict.fromkeys(codes):
            comic = queries.comic_payload(store, code, images_dir=app.state.images_dir)
            if comic is None:
                missing.append(code)
            else:
                items.append(comic)
        return {"items": items, "missing": missing}

    @app.get(
        "/api/v1/editions/{edition_id}",
        summary="A series/edition and its comics",
        response_model=schemas.Edition,
        response_model_exclude_unset=True,
        responses=_errors(404),
    )
    def get_edition(
        edition_id: int, store: Store = Depends(get_store)
    ) -> dict[str, Any]:
        payload = queries.edition_payload(
            store, edition_id, images_dir=app.state.images_dir
        )
        if payload is None:
            raise ApiError(404, "not_found", f"edition {edition_id} is not stored")
        return payload

    @app.get(
        "/api/v1/publishers/{publisher_id}",
        summary="A publisher and its editions",
        response_model=schemas.PublisherDetail,
        response_model_exclude_unset=True,
        responses=_errors(404),
    )
    def get_publisher(
        publisher_id: int, store: Store = Depends(get_store)
    ) -> dict[str, Any]:
        payload = queries.publisher_payload(store, publisher_id)
        if payload is None:
            raise ApiError(404, "not_found", f"publisher {publisher_id} is not stored")
        return payload

    @app.get(
        "/api/v1/collection",
        summary="Series stored for a profile",
        response_model=schemas.Collection,
        response_model_exclude_unset=True,
        description="An unknown profile returns an empty list, not a 404.",
    )
    def get_collection(
        profile: str, store: Store = Depends(get_store)
    ) -> dict[str, Any]:
        series = queries.collection_series(store, profile)
        return {"profile": profile, "total": len(series), "series": series}

    @app.get(
        "/api/v1/collection/comics",
        summary="Comics owned by a profile",
        response_model=schemas.CollectionComicPage,
        response_model_exclude_unset=True,
    )
    def get_collection_comics(
        request: Request,
        profile: str,
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=200),
        store: Store = Depends(get_store),
    ) -> dict[str, Any]:
        items = queries.comic_summaries(
            store, profile=profile, owned=True, images_dir=app.state.images_dir
        )
        result = _page(items, page, page_size, request)
        result["profile"] = profile
        return result

    @app.get(
        "/api/v1/comics/{code}/cover",
        summary="Local cover image",
        description="Without `size`, serves the largest one. Supports `If-None-Match`.",
        response_class=Response,
        responses={
            200: {
                "description": "The image",
                "content": {
                    media: {"schema": {"type": "string", "format": "binary"}}
                    for media in ("image/jpeg", "image/png", "image/webp")
                },
            },
            304: {"description": "Not modified"},
            **_errors(404),
        },
    )
    def get_cover(
        request: Request,
        code: str,
        size: str | None = Query(None, description="large, medium, small or thumb"),
        store: Store = Depends(get_store),
    ):
        rows = store.conn.execute(
            "SELECT size, file FROM collection_images WHERE code=?", (code,)
        ).fetchall()
        available: dict[str, str | Path] = {
            row["size"]: row["file"] for row in rows
        }
        if not available:
            # Catalog covers live on disk named after the comic code; no DB row
            # is needed for the API to serve them.
            available = _disk_covers(app.state.images_dir, code)
        if not available:
            raise ApiError(404, "image_not_found", f"no cover downloaded for {code!r}")

        if size is None:
            ordered = [name for name in queries.IMAGE_ORDER if name in available]
            ordered += sorted(name for name in available if name not in queries.IMAGE_ORDER)
            size = ordered[0]
        if size not in available:
            raise ApiError(
                404,
                "image_not_found",
                f"no {size!r} cover for {code!r}; available: {', '.join(sorted(available))}",
            )

        path = _image_path(app.state.images_dir, size, str(available[size]))
        if path is None:
            fallback = _disk_covers(app.state.images_dir, code).get(size)
            if fallback is not None and fallback.is_file():
                path = fallback.resolve()
        if path is None:
            raise ApiError(
                404, "image_not_found", f"{size!r} cover for {code!r} is missing on disk"
            )

        stat = path.stat()
        etag = f'"{stat.st_mtime_ns}-{stat.st_size}"'
        headers = {"ETag": etag, "Cache-Control": "public, max-age=86400"}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return FileResponse(path, media_type=media_type, headers=headers)

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, str]:
        return {"api": "/api/v1", "docs": "/docs", "health": "/api/v1/health"}

    _add_bearer_auth(app)
    return app


def openapi_document() -> str:
    """The text of docs/openapi.json. Does not touch the database."""
    schema = dict(create_app().openapi())
    schema["servers"] = [{"url": "http://127.0.0.1:8000"}]
    return json.dumps(schema, ensure_ascii=False, indent=2) + "\n"
