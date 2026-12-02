from pathlib import Path

import pytest

from scraper.fetcher import BudgetReached, FetchError, RobotsDenied
from scraper.images import ImageDownloader, with_size

JPEG = b"\xff\xd8\xff\xe0" + b"fake jpeg body"


class FakeResponse:
    def __init__(self, url, status_code=200, content=JPEG, content_type="image/jpeg"):
        self.url = url
        self.status_code = status_code
        self.content = content
        self.headers = {"Content-Type": content_type}


class FakeSession:
    def __init__(self, response: FakeResponse):
        self.response = response
        self.calls: list[tuple] = []

    def request(self, method, url, timeout=None):
        self.calls.append((method, url))
        return self.response


def make_downloader(session: FakeSession) -> ImageDownloader:
    downloader = ImageDownloader(delay=0, honor_robots=False)
    downloader.session = session
    return downloader


def test_with_size_swaps_the_cdn_size_segment():
    url = "https://i1.whakoom.com/small/31/31/cover.jpg"
    assert with_size(url, "large") == "https://i1.whakoom.com/large/31/31/cover.jpg"
    assert with_size(url, "thumb") == "https://i1.whakoom.com/thumb/31/31/cover.jpg"
    assert with_size(None, "large") is None
    assert with_size("https://example.test/a.jpg", "large") == "https://example.test/a.jpg"


def test_download_names_the_file_after_the_comic_code(tmp_path):
    url = "https://i1.whakoom.com/large/31/31/cover.jpg"
    session = FakeSession(FakeResponse(url))
    downloader = make_downloader(session)

    path, nbytes, final_url = downloader.download(url, tmp_path / "large", "wILO7")

    assert path == tmp_path / "large" / "wILO7.jpg"
    assert path.read_bytes() == JPEG
    assert nbytes == len(JPEG)
    assert final_url == url
    assert session.calls == [("GET", url)]


def test_download_rejects_html_pretending_to_be_an_image(tmp_path):
    url = "https://i1.whakoom.com/large/31/31/cover.jpg"
    response = FakeResponse(url, content=b"<html>blocked</html>", content_type="text/html")
    downloader = make_downloader(FakeSession(response))

    with pytest.raises(FetchError):
        downloader.download(url, tmp_path, "wILO7")


def test_download_only_talks_to_the_image_cdn(tmp_path):
    downloader = make_downloader(FakeSession(FakeResponse("https://evil.test/x.jpg")))

    with pytest.raises(RobotsDenied):
        downloader.download("https://evil.test/large/x.jpg", tmp_path, "wILO7")


def test_download_rejects_unsafe_file_names(tmp_path):
    url = "https://i1.whakoom.com/large/31/31/cover.jpg"
    downloader = make_downloader(FakeSession(FakeResponse(url)))

    with pytest.raises(ValueError):
        downloader.download(url, tmp_path, "../escape")


def test_image_budget_stops_cleanly(tmp_path):
    url = "https://i1.whakoom.com/large/31/31/cover.jpg"
    session = FakeSession(FakeResponse(url))
    downloader = ImageDownloader(
        delay=0, honor_robots=False, max_requests=1
    )
    downloader.session = session

    downloader.download(url, tmp_path, "AAA1")
    with pytest.raises(BudgetReached):
        downloader.download(url, tmp_path, "BBB2")

    assert downloader.exhausted is True
    assert downloader.requests_made == 1
    assert len(session.calls) == 1
