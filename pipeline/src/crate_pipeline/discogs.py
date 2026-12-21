"""Discogs: a huge crowd-built record database, used here for its fine-grained album styles.

Discogs allows 60 requests a minute with a personal token, so we stay just under one a second.
Caching, rate limiting and retries come from cached_http.py.
"""

from __future__ import annotations

import time
from pathlib import Path

import httpx

from . import config
from .cached_http import CachedClient

API = "https://api.discogs.com"


class DiscogsClient(CachedClient):
    def __init__(
        self,
        token: str | None = None,
        cache_dir: Path = config.CACHE_DIR / "discogs",
        per_second: float = 0.9,
        max_retries: int = 5,
    ) -> None:
        # The token travels in a header, so it never ends up in a cache key or file name.
        headers = {"Authorization": f"Discogs token={token or config.discogs_token()}"}
        super().__init__(cache_dir, per_second, max_retries, headers)

    def search(
        self, artist: str, album: str | None = None, kind: str = "master", limit: int = 5
    ) -> list[dict]:
        """Albums by an artist (optionally with a given title). Each result has `title`, `genre`, `style`.

        kind="master" groups every pressing of an album into one entry; "release" is a single
        pressing, useful when an album has no master entry.
        """
        params: dict = {"type": kind, "artist": artist, "per_page": limit}
        if album:
            params["release_title"] = album
        data = self._get(f"{API}/database/search", params)
        return (data or {}).get("results", [])

    def _respect_quota(self, resp: httpx.Response) -> None:
        # Discogs counts requests in a moving 60-second window; if it's nearly empty, let it refill.
        if resp.headers.get("X-Discogs-Ratelimit-Remaining") in ("0", "1"):
            time.sleep(5)
