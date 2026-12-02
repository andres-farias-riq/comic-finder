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

# Politeness extras. Jitter adds a random 0..N seconds on top of every wait so
# the crawl does not look like a metronome; a long pause every N requests gives
# the server room to breathe during big runs; the per-run budgets split a huge
# download into bounded, resumable batches instead of hammering for hours.
JITTER_SECONDS = float(os.environ.get("COMIC_FINDER_JITTER", "0"))
PAUSE_EVERY_REQUESTS = int(os.environ.get("COMIC_FINDER_PAUSE_EVERY", "0"))
PAUSE_SECONDS = float(os.environ.get("COMIC_FINDER_PAUSE_SECONDS", "60"))
MAX_REQUESTS_PER_RUN = int(os.environ.get("COMIC_FINDER_MAX_REQUESTS", "0"))
MAX_MINUTES_PER_RUN = float(os.environ.get("COMIC_FINDER_MAX_MINUTES", "0"))

# `--polite` preset: slow but steady, safe for a multi-day publisher crawl.
POLITE_DELAY_SECONDS = 5.0
POLITE_JITTER_SECONDS = 2.0
POLITE_PAUSE_EVERY_REQUESTS = 50
POLITE_PAUSE_SECONDS = 60.0
POLITE_MAX_REQUESTS_PER_RUN = 500
POLITE_IMAGE_DELAY_SECONDS = 2.0

TIMEOUT_SECONDS = float(os.environ.get("COMIC_FINDER_TIMEOUT", "30"))
MAX_RETRIES = int(os.environ.get("COMIC_FINDER_RETRIES", "4"))

# Never disable this. If a URL is disallowed by robots.txt the fetcher skips it.
HONOR_ROBOTS = os.environ.get("COMIC_FINDER_HONOR_ROBOTS", "1") == "1"

DATA_DIR = Path(os.environ.get("COMIC_FINDER_DATA", "data"))
CACHE_DIR = DATA_DIR / "cache"
IMAGES_DIR = DATA_DIR / "images"
DB_PATH = DATA_DIR / "comics.db"

# Covers are served from a separate static CDN. Be gentler there than with the
# HTML pages: many small files, but still a real service.
IMAGE_DELAY_SECONDS = float(os.environ.get("COMIC_FINDER_IMAGE_DELAY", "0.5"))
IMAGE_HOSTS = ("i1.whakoom.com",)
IMAGE_SIZES = ("thumb", "small", "medium", "large")

# Read-only local API. Defaults to loopback: nothing is exposed unless asked.
API_HOST = os.environ.get("COMIC_FINDER_API_HOST", "127.0.0.1")
API_PORT = int(os.environ.get("COMIC_FINDER_API_PORT", "8000"))
API_KEY = os.environ.get("COMIC_FINDER_API_KEY") or None

# Paths whose content we deliberately never request, even if robots.txt changed.
# /comics/ is the per-issue detail page and is Disallow'ed in robots.txt.
BLOCKED_PATH_PREFIXES = ("/comics/", "/editcomic.aspx", "/editedition.aspx")
