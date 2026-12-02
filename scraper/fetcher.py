"""HTTP client: rate limit, retries with backoff, disk cache, robots gate."""

from __future__ import annotations

import hashlib
import json
import random
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

from . import config
from .robots import RobotsGate


class RobotsDenied(Exception):
    """The URL is disallowed by robots.txt or by our own blocklist."""


class FetchError(Exception):
    """The request failed after retries, or returned an unusable status."""


class NotFound(FetchError):
    """The server answered 404."""


class BudgetReached(FetchError):
    """Planned stop: this run's request or time budget is exhausted.

    It is not a failure. Run the same command again to continue where the
    database and the disk left off.
    """


class PoliteFetcher:
    def __init__(
        self,
        base_url: str = config.BASE_URL,
        user_agent: str = config.USER_AGENT,
        delay: float = config.RATE_LIMIT_SECONDS,
        cache_dir: Path = config.CACHE_DIR,
        timeout: float = config.TIMEOUT_SECONDS,
        max_retries: int = config.MAX_RETRIES,
        honor_robots: bool = config.HONOR_ROBOTS,
        use_cache: bool = True,
        refresh: bool = False,
        jitter: float = config.JITTER_SECONDS,
        pause_every: int = config.PAUSE_EVERY_REQUESTS,
        pause_seconds: float = config.PAUSE_SECONDS,
        max_requests: int = config.MAX_REQUESTS_PER_RUN,
        max_minutes: float = config.MAX_MINUTES_PER_RUN,
    ):
        self.base_url = base_url.rstrip("/")
        self.user_agent = user_agent
        self.delay = delay
        self.cache_dir = Path(cache_dir)
        self.timeout = timeout
        self.max_retries = max_retries
        self.honor_robots = honor_robots
        self.use_cache = use_cache
        self.refresh = refresh
        self.jitter = max(0.0, jitter)
        self.pause_every = max(0, pause_every)
        self.pause_seconds = max(0.0, pause_seconds)
        self.max_requests = max(0, max_requests)
        self.max_runtime = max(0.0, max_minutes) * 60

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.user_agent,
                # The server answers 406 unless */* is acceptable (no bare "text/html").
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "es-ES,es;q=0.9",
            }
        )
        self._last_request = 0.0
        self._started = time.monotonic()
        self._budget_hit = False
        self.requests_made = 0
        self._robots: RobotsGate | None = None

    @property
    def exhausted(self) -> bool:
        """True when this run hit its request or time budget."""
        return self._budget_hit

    # ------------------------------------------------------------------ robots
    def _robots_gate(self) -> RobotsGate:
        if self._robots is None:
            text = self._request_raw(urljoin(self.base_url, "/robots.txt"), bypass_gate=True)
            self._robots = RobotsGate(self.base_url, self.user_agent, text)
            crawl_delay = self._robots.crawl_delay()
            if crawl_delay:
                self.delay = max(self.delay, crawl_delay)
        return self._robots

    def url_for(self, path: str) -> str:
        return path if path.startswith("http") else urljoin(self.base_url + "/", path.lstrip("/"))

    def allowed(self, url: str) -> bool:
        path = urlparse(url).path
        if any(path.startswith(prefix) for prefix in config.BLOCKED_PATH_PREFIXES):
            return False
        if not self.honor_robots:
            return True
        return self._robots_gate().can_fetch(url)

    # ------------------------------------------------------------------- cache
    def _cache_path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode()).hexdigest()
        return self.cache_dir / f"{digest}.html"

    # -------------------------------------------------------------------- fetch
    def get(self, path: str) -> str:
        """Return the page body, from cache when possible."""
        url = self.url_for(path)
        if not self.allowed(url):
            raise RobotsDenied(f"blocked by robots.txt or blocklist: {url}")

        if self.use_cache and not self.refresh:
            cached = self._cache_path(url)
            if cached.exists():
                return cached.read_text(encoding="utf-8")

        body = self._request_raw(url)
        if self.use_cache:
            self._cache_path(url).write_text(body, encoding="utf-8")
        return body

    def post_json(self, path: str, payload: dict, referer: str | None = None) -> dict:
        """POST a JSON body to one of the site's public pagination endpoints.

        Used for /pwkws.asmx/PProfilePage and /pwkws.asmx/EditionPage, the same
        calls the public profile page makes when it loads more items. The robots
        gate applies to the URL path exactly as it does for GET. These endpoints
        answer 500 unless a same-site Referer is sent.
        """
        url = self.url_for(path)
        if not self.allowed(url):
            raise RobotsDenied(f"blocked by robots.txt or blocklist: {url}")

        body = json.dumps(payload, separators=(",", ":"))
        cache_key = f"POST {url}\n{body}"
        if self.use_cache and not self.refresh:
            cached = self._cache_path(cache_key)
            if cached.exists():
                return json.loads(cached.read_text(encoding="utf-8"))

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json, text/javascript, */*; q=0.01",
        }
        if referer:
            headers["Referer"] = referer
        text = self._request_raw(url, method="POST", data=body, headers=headers)
        try:
            result = json.loads(text)
        except ValueError as exc:
            raise FetchError(f"invalid JSON from {url}: {exc}") from exc
        if self.use_cache:
            self._cache_path(cache_key).write_text(text, encoding="utf-8")
        return result

    def _before_request(self) -> None:
        """Apply the run budget, the periodic long pause and the normal wait."""
        if self.max_requests and self.requests_made >= self.max_requests:
            self._budget_hit = True
            raise BudgetReached(
                f"request budget reached ({self.max_requests} requests); run again to continue"
            )
        if self.max_runtime and time.monotonic() - self._started >= self.max_runtime:
            self._budget_hit = True
            raise BudgetReached(
                f"time budget reached ({self.max_runtime / 60:.0f} min); run again to continue"
            )

        if self.pause_every and self.requests_made and self.requests_made % self.pause_every == 0:
            time.sleep(self.pause_seconds)

        wait = self.delay - (time.monotonic() - self._last_request)
        if self.jitter:
            wait += random.uniform(0, self.jitter)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()
        self.requests_made += 1

    def _heartbeat(self) -> None:
        self._before_request()

    def _request_raw(
        self,
        url: str,
        method: str = "GET",
        data: str | None = None,
        headers: dict[str, str] | None = None,
        bypass_gate: bool = False,
    ) -> str:
        if not bypass_gate and not self.allowed(url):
            raise RobotsDenied(f"blocked by robots.txt or blocklist: {url}")

        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            self._heartbeat()
            try:
                response = self.session.request(
                    method, url, data=data, headers=headers, timeout=self.timeout
                )
            except requests.RequestException as exc:
                last_error = exc
                self._backoff(attempt)
                continue

            if response.status_code == 404:
                raise NotFound(f"404: {url}")
            if response.status_code in (403, 429) or response.status_code >= 500:
                last_error = FetchError(f"HTTP {response.status_code}: {url}")
                retry_after = response.headers.get("Retry-After")
                if retry_after and retry_after.isdigit():
                    time.sleep(min(float(retry_after), 120))
                else:
                    self._backoff(attempt)
                continue
            if response.status_code != 200:
                raise FetchError(f"HTTP {response.status_code}: {url}")

            response.encoding = response.apparent_encoding or "utf-8"
            return response.text

        raise FetchError(f"giving up after {self.max_retries} attempts: {url} ({last_error})")

    def _backoff(self, attempt: int) -> None:
        time.sleep(min(2 ** attempt + random.uniform(0, 0.75), 60))
