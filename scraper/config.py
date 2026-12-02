"""Runtime configuration. Override with environment variables."""

import os
from pathlib import Path

BASE_URL = "https://www.whakoom.com"

# Identify yourself honestly. Set COMIC_FINDER_UA to add real contact details
# before running anything at scale.
USER_AGENT = os.environ.get(
    "COMIC_FINDER_UA",
    "ComicFinderBot/0.1 (personal comic catalog research)",
)

# Seconds to wait between requests. The site is behind Cloudflare; be gentle.
RATE_LIMIT_SECONDS = float(os.environ.get("COMIC_FINDER_DELAY", "2.0"))

TIMEOUT_SECONDS = float(os.environ.get("COMIC_FINDER_TIMEOUT", "30"))
MAX_RETRIES = int(os.environ.get("COMIC_FINDER_RETRIES", "4"))

# Never disable this. If a URL is disallowed by robots.txt the fetcher skips it.
HONOR_ROBOTS = os.environ.get("COMIC_FINDER_HONOR_ROBOTS", "1") == "1"

DATA_DIR = Path(os.environ.get("COMIC_FINDER_DATA", "data"))
CACHE_DIR = DATA_DIR / "cache"
DB_PATH = DATA_DIR / "comics.db"

# Paths whose content we deliberately never request, even if robots.txt changed.
# /comics/ is the per-issue detail page and is Disallow'ed in robots.txt.
BLOCKED_PATH_PREFIXES = ("/comics/", "/editcomic.aspx", "/editedition.aspx")
