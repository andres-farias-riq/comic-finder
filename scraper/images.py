"""Download cover images from Whakoom's static CDN, politely and resumably.

Covers live on a separate host (i1.whakoom.com) whose robots.txt returns 404,
but the same rules apply: identify the client, wait between requests, retry with
backoff, and cache-check before asking again. Files are named after the comic
identifier (`code`), so `wILO7.jpg` is always the same comic at any size.
"""

from __future__ import annotations

import os
import random
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

from . import config
from .fetcher import BudgetReached, FetchError, NotFound, RobotsDenied
from .robots import RobotsGate

# https://i1.whakoom.com/<size>/<path...> -> swap the size segment.
SIZED_URL = re.compile(r"^(?P<base>https?://[^/]+)/(?:thumb|small|medium|large)/(?P<rest>.+)$")
SAFE_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


def with_size(url: str | None, size: str) -> str | None:
    """Return the same cover at another size, e.g. /small/ -> /large/."""
    if not url:
        return url
    match = SIZED_URL.match(url)
    if match is None:
        return url
    return f"{match.group('base')}/{size}/{match.group('rest')}"


def _extension(content: bytes) -> str:
    """Trust the bytes, not the headers: Cloudflare error pages are HTML."""
    if content.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return ".webp"
    raise FetchError("response is not a JPEG/PNG/WebP image")


class ImageDownloader:
    def __init__(
        self,
        delay: float = config.IMAGE_DELAY_SECONDS,
        user_agent: str = config.USER_AGENT,
        hosts: tuple[str, ...] = config.IMAGE_HOSTS,
        timeout: float = config.TIMEOUT_SECONDS,
        max_retries: int = config.MAX_RETRIES,
        honor_robots: bool = config.HONOR_ROBOTS,
        jitter: float = config.JITTER_SECONDS,
        pause_every: int = config.PAUSE_EVERY_REQUESTS,
        pause_seconds: float = config.PAUSE_SECONDS,
        max_requests: int = config.MAX_REQUESTS_PER_RUN,
        max_minutes: float = config.MAX_MINUTES_PER_RUN,
    ):
        self.delay = delay
        self.user_agent = user_agent
        self.hosts = hosts
        self.timeout = timeout
        self.max_retries = max_retries
        self.honor_robots = honor_robots
        self.jitter = max(0.0, jitter)
        self.pause_every = max(0, pause_every)
        self.pause_seconds = max(0.0, pause_seconds)
        self.max_requests = max(0, max_requests)
        self.max_runtime = max(0.0, max_minutes) * 60

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.user_agent,
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                "Accept-Language": "es-ES,es;q=0.9",
            }
        )
        self._last_request = 0.0
        self._started = time.monotonic()
        self._budget_hit = False
        self.requests_made = 0
        self._robots: dict[str, RobotsGate | None] = {}

    @property
    def exhausted(self) -> bool:
        """True when this run hit its request or time budget."""
        return self._budget_hit

    # ------------------------------------------------------------------ robots
    def _robots_gate(self, host: str) -> RobotsGate | None:
        """None means the host has no robots.txt, so nothing is disallowed."""
        if host not in self._robots:
            origin = f"https://{host}"
            self._before_request()
            response = self.session.request("GET", f"{origin}/robots.txt", timeout=self.timeout)
            if response.status_code == 404:
                self._robots[host] = None
            elif response.status_code == 200:
                gate = RobotsGate(origin, self.user_agent, response.text)
                crawl_delay = gate.crawl_delay()
                if crawl_delay:
                    self.delay = max(self.delay, crawl_delay)
                self._robots[host] = gate
            else:
                raise FetchError(f"HTTP {response.status_code} fetching {origin}/robots.txt")
        return self._robots[host]

    def allowed(self, url: str) -> bool:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or parsed.hostname not in self.hosts:
            return False
        if not self.honor_robots:
            return True
        gate = self._robots_gate(parsed.hostname)
        return gate is None or gate.can_fetch(url)

    # ----------------------------------------------------------------- download
    def download(self, url: str, directory: Path | str, name: str) -> tuple[Path, int, str]:
        """Save `url` as `<directory>/<name>.<ext>`, atomically.

        Returns (path, bytes written, final url). Raises RobotsDenied, NotFound
        or FetchError after the usual retries.
        """
        if not SAFE_NAME.match(name):
            raise ValueError(f"unsafe image name: {name!r}")
        if not self.allowed(url):
            raise RobotsDenied(f"not allowed to download: {url}")

        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)

        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            self._heartbeat()
            try:
                response = self.session.request("GET", url, timeout=self.timeout)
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

            final_url = response.url or url
            if urlparse(final_url).hostname not in self.hosts:
                raise FetchError(f"redirected off the image CDN: {final_url}")
            content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].strip()
            if not content_type.lower().startswith("image/"):
                raise FetchError(f"not an image ({content_type or 'no content-type'}): {url}")

            content = response.content or b""
            target = directory / f"{name}{_extension(content)}"
            partial = target.with_name(target.name + ".part")
            partial.write_bytes(content)
            os.replace(partial, target)
            return target, len(content), final_url

        raise FetchError(
            f"giving up after {self.max_retries} attempts: {url} ({last_error})"
        )

    def _before_request(self) -> None:
        """Apply the run budget, the periodic long pause and the normal wait."""
        if self.max_requests and self.requests_made >= self.max_requests:
            self._budget_hit = True
            raise BudgetReached(
                f"request budget reached ({self.max_requests} images); run again to continue"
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

    def _backoff(self, attempt: int) -> None:
        time.sleep(min(2**attempt + random.uniform(0, 0.75), 60))
