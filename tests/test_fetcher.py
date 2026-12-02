import json

import pytest

from scraper.fetcher import BudgetReached, PoliteFetcher, RobotsDenied
from scraper import fetcher as fetcher_module


class FakeResponse:
    status_code = 200
    apparent_encoding = "utf-8"
    headers: dict[str, str] = {}

    def __init__(self, text: str):
        self.text = text


class FakeSession:
    def __init__(self, text: str):
        self.text = text
        self.calls: list[tuple] = []

    def request(self, method, url, data=None, headers=None, timeout=None):
        self.calls.append((method, url, data, headers))
        return FakeResponse(self.text)


def make_fetcher(session: FakeSession) -> PoliteFetcher:
    fetcher = PoliteFetcher(honor_robots=False, use_cache=False, delay=0)
    fetcher.session = session
    return fetcher


def test_post_json_sends_referer_and_compact_body():
    session = FakeSession(json.dumps({"Html": "<li></li>", "ExtraInfo": 3}))
    fetcher = make_fetcher(session)

    result = fetcher.post_json(
        "/pwkws.asmx/PProfilePage",
        {"m": 0, "p": 2},
        referer="https://www.whakoom.com/demo/collection",
    )

    assert result == {"Html": "<li></li>", "ExtraInfo": 3}
    method, url, body, headers = session.calls[0]
    assert method == "POST"
    assert url == "https://www.whakoom.com/pwkws.asmx/PProfilePage"
    assert body == '{"m":0,"p":2}'
    assert headers["Referer"] == "https://www.whakoom.com/demo/collection"
    assert "json" in headers["Content-Type"]


def test_post_json_still_respects_the_blocklist():
    fetcher = make_fetcher(FakeSession("{}"))
    try:
        fetcher.post_json("/comics/abc/serie/1", {})
    except RobotsDenied:
        pass
    else:  # pragma: no cover
        raise AssertionError("blocked path was not denied")


def test_request_budget_stops_cleanly():
    session = FakeSession("<html>ok</html>")
    fetcher = PoliteFetcher(
        honor_robots=False, use_cache=False, delay=0, max_requests=1
    )
    fetcher.session = session

    assert fetcher.get("/newtitles") == "<html>ok</html>"
    with pytest.raises(BudgetReached):
        fetcher.get("/explore")
    assert fetcher.exhausted is True
    assert fetcher.requests_made == 1
    assert len(session.calls) == 1


def test_periodic_pause_between_requests(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(fetcher_module.time, "sleep", sleeps.append)
    fetcher = PoliteFetcher(
        honor_robots=False,
        use_cache=False,
        delay=0,
        pause_every=1,
        pause_seconds=30,
        max_requests=3,
    )
    fetcher.session = FakeSession("<html>ok</html>")

    fetcher.get("/newtitles")
    fetcher.get("/explore")

    assert sleeps == [30]


def test_jitter_is_added_to_the_wait(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(fetcher_module.time, "sleep", sleeps.append)
    monkeypatch.setattr(fetcher_module.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(fetcher_module.random, "uniform", lambda _a, _b: 0.5)
    fetcher = PoliteFetcher(
        honor_robots=False, use_cache=False, delay=2, jitter=1
    )
    fetcher.session = FakeSession("<html>ok</html>")
    fetcher._last_request = 100.0

    fetcher.get("/newtitles")

    assert sleeps == [2.5]
