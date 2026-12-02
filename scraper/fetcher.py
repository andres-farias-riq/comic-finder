"""HTTP client: rate limit, retries with backoff, disk cache, robots gate."""

from __future__ import annotations

import hashlib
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
        self._robots: RobotsGate | None = None

    # ------------------------------------------------------------------ robots
    def _robots_gate(self) -> RobotsGate:
        if self._robots is None:
            text = self._fetch_raw(urljoin(self.base_url, "/robots.txt"), bypass_gate=True)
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
    def _cache_path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode()).hexdigest()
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

        body = self._fetch_raw(url)
        if self.use_cache:
            self._cache_path(url).write_text(body, encoding="utf-8")
        return body

    def _heartbeat(self) -> None:
        wait = self.delay - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _fetch_raw(self, url: str, bypass_gate: bool = False) -> str:
        if not bypass_gate and not self.allowed(url):
            raise RobotsDenied(f"blocked by robots.txt or blocklist: {url}")

        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            self._heartbeat()
            try:
                response = self.session.get(url, timeout=self.timeout)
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
