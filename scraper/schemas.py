"""Response and request models of the local API.

They describe what `queries.py` returns and are the source of the OpenAPI
document in docs/openapi.json. FastAPI also filters responses through them, so
a field missing here never reaches the client.
"""

from __future__ import annotations

from typing import Union

from pydantic import BaseModel, Field

# Issue numbers can be decimals (22.1, 5.5).
Number = Union[int, float, None]


class ErrorDetail(BaseModel):
    code: str = Field(description="unauthorized, not_found, image_not_found or invalid_request")
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class Health(BaseModel):
    status: str
    counts: dict[str, int] = Field(description="Row count per database table")


class Cover(BaseModel):
    url: str | None = Field(
        description="Path on this API, relative to the server root. "
        "null when no cover has been downloaded."
    )
    default_size: str | None = Field(description="Largest downloaded size")
    available_sizes: list[str] = Field(description="large, medium, small, thumb; largest first")
    bytes: dict[str, int] = Field(description="File size in bytes, per cover size")


class Publisher(BaseModel):
    id: int
    slug: str | None
    name: str | None


class Author(BaseModel):
    id: str | None = None
    name: str
    roles: str | None = Field(None, description="Free text as published, in Spanish")


class Series(BaseModel):
    """A series (called "edition" in ids and paths): one publisher's printing of a work."""

    edition_id: int | None = Field(description="null if the comic is not linked to a series yet")
    slug: str | None
    title: str | None
    publisher: Publisher | None
    edition_type: str | None = Field(description="Physical format, free text")
    status: str | None = Field(description="Publication status, free text in Spanish")
    issue_count: int | None = Field(
        description="Issues the series declares; usually more than the comics stored here"
    )
    language: str | None
    rating: float | None
    votes: int | None
    about: str | None
    synopsis: str | None
    authors: list[Author]


class Release(BaseModel):
    """Only filled for comics seen in the new-releases listing."""

    format: str | None
    section: str | None


class Comic(BaseModel):
    code: str = Field(description="Stable comic identifier, also the cover file name")
    number: Number
    title: str | None
    series: Series
    release: Release
    owned: bool = Field(description="True if the comic is in any stored collection")
    profiles: list[str] = Field(description="Collection profiles that own it")
    cover: Cover


class ComicSummary(BaseModel):
    code: str = Field(description="Stable comic identifier, also the cover file name")
    number: Number
    title: str | None
    edition_id: int | None
    publisher_id: int | None
    series_title: str | None
    owned: bool
    profiles: list[str]
    cover: Cover


class Page(BaseModel):
    page: int
    page_size: int
    total: int = Field(description="Matches across all pages")
    next: str | None = Field(description="Absolute URL of the next page, null on the last one")
    previous: str | None


class ComicPage(Page):
    items: list[ComicSummary]


class CollectionComicPage(ComicPage):
    profile: str


class BatchResponse(BaseModel):
    items: list[Comic]
    missing: list[str] = Field(description="Requested codes that are not stored")


class Edition(BaseModel):
    series: Series
    profiles: list[str] = Field(description="Collection profiles that include this series")
    owned_count: int | None = Field(
        description="Owned issues declared by the first of those profiles"
    )
    fetched_items: int | None = Field(
        description="Owned issues actually stored for that profile"
    )
    comics: list[ComicSummary]


class PublisherEdition(BaseModel):
    id: int
    slug: str | None
    title: str | None
    edition_type: str | None
    status: str | None
    issue_count: int | None
    language: str | None
    rating: float | None
    votes: int | None


class PublisherDetail(Publisher):
    comics_total: int | None = Field(description="Total the publisher declares, not stored count")
    collections_total: int | None
    editions: list[PublisherEdition]


class CollectionSeries(BaseModel):
    edition_id: int
    slug: str | None
    title: str | None
    owned_count: int | None = Field(description="Declared by the profile; null for one-shots")
    fetched_items: int | None = Field(description="Owned comics actually stored")


class Collection(BaseModel):
    profile: str
    total: int
    series: list[CollectionSeries]
