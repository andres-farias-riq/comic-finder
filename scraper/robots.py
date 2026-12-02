"""robots.txt gate built on the stdlib parser."""

from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser


class RobotsGate:
    """Decides whether a URL may be fetched for a given user agent."""

    def __init__(self, base_url: str, user_agent: str, robots_text: str):
        self.base_url = base_url
        self.user_agent = user_agent
        self._parser = RobotFileParser()
        self._parser.parse(robots_text.splitlines())
        self._parser.modified()

    def can_fetch(self, url: str) -> bool:
        if urlparse(url).netloc and urlparse(url).netloc != urlparse(self.base_url).netloc:
            # Only ever crawl the canonical host.
            return False
        return self._parser.can_fetch(self.user_agent, url)

    def crawl_delay(self) -> float | None:
        delay = self._parser.crawl_delay(self.user_agent)
        return float(delay) if delay else None
