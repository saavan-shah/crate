"""A small, polite ListenBrainz client.

Three jobs besides making requests:
  * Cache:      every answer is saved to disk, so a question is only ever asked once.
  * Rate limit: requests are spaced out across all threads so we never flood a free service.
  * Retry:      temporary failures (timeouts, "slow down", server errors) are retried with backoff.
"""

from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from . import config

API = "https://api.listenbrainz.org/1"
LABS = "https://labs.api.listenbrainz.org"

# ListenBrainz offers several precomputed similarity datasets; the long names describe how each
# was built. These use ~20 years of listening sessions, counting songs played within 300 seconds
# of each other as "together".
SIMILAR_RECORDINGS_ALGO = "session_based_days_7500_session_300_contribution_5_threshold_15_limit_50_skip_30"
SIMILAR_ARTISTS_ALGO = (
    "session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30"
)

METADATA_BATCH = 25  # the metadata endpoint accepts many IDs per request


class RateLimiter:
    """Let at most one request start every `1 / per_second` seconds, shared by all threads."""

    def __init__(self, per_second: float) -> None:
        self._interval = 1.0 / per_second
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def wait(self) -> None:
        with self._lock:  # threads take turns reserving the next free time slot
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self._interval
        time.sleep(max(0.0, slot - now))


class ListenBrainzClient:
    def __init__(
        self,
        token: str | None = None,
        cache_dir: Path = config.CACHE_DIR,
        per_second: float = 2.5,
        max_retries: int = 5,
    ) -> None:
        self._token = token or config.listenbrainz_token()
        self._http = httpx.Client(timeout=30, headers={"User-Agent": config.USER_AGENT})
        self._cache_dir = cache_dir
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._limiter = RateLimiter(per_second)
        self._max_retries = max_retries
        self._stats_lock = threading.Lock()
        self.stats = {"cache_hits": 0, "requests": 0}

    # ---- endpoints ------------------------------------------------------------------------

    def lookup(self, artist: str, title: str) -> dict | None:
        """Best-guess match for an artist name + song title, or None."""
        data = self._get(
            f"{API}/metadata/lookup/", {"artist_name": artist, "recording_name": title}, auth=True
        )
        return data if data and data.get("recording_mbid") else None

    def top_recordings(self, artist_mbid: str) -> list[dict]:
        """An artist's songs, most-played first, with listen counts."""
        return self._get(f"{API}/popularity/top-recordings-for-artist/{artist_mbid}", auth=True) or []

    def similar_recordings(self, recording_mbid: str) -> list[dict]:
        """Songs people play in the same listening sessions as this one."""
        params = {"recording_mbids": recording_mbid, "algorithm": SIMILAR_RECORDINGS_ALGO}
        return self._get(f"{LABS}/similar-recordings/json", params) or []

    def similar_artists(self, artist_mbid: str) -> list[dict]:
        """Artists people play in the same listening sessions as this one."""
        params = {"artist_mbids": artist_mbid, "algorithm": SIMILAR_ARTISTS_ALGO}
        return self._get(f"{LABS}/similar-artists/json", params) or []

    def recording_metadata(self, mbids: list[str]) -> dict[str, dict]:
        """Artist credits and genre tags for many songs, fetched in batches."""
        out: dict[str, dict] = {}
        ids = sorted(set(mbids))
        for i in range(0, len(ids), METADATA_BATCH):
            batch = ids[i : i + METADATA_BATCH]
            params = {"recording_mbids": ",".join(batch), "inc": "artist tag release"}
            out.update(self._get(f"{API}/metadata/recording/", params, auth=True) or {})
        return out

    # ---- plumbing -------------------------------------------------------------------------

    def _get(self, url: str, params: dict | None = None, auth: bool = False) -> Any:
        path = self._cache_dir / f"{self._cache_key(url, params)}.json"
        if path.exists():
            self._count("cache_hits")
            return json.loads(path.read_text())

        headers = {"Authorization": f"Token {self._token}"} if auth else {}
        for attempt in range(self._max_retries):
            self._limiter.wait()
            self._count("requests")
            try:
                resp = self._http.get(url, params=params, headers=headers)
            except httpx.TransportError:  # timeout, dropped connection, ...
                self._backoff(attempt)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:  # "slow down" or server trouble
                self._backoff(attempt, resp.headers.get("X-RateLimit-Reset-In"))
                continue
            if resp.status_code == 404:
                data = None  # unknown ID: cache that answer too
            else:
                resp.raise_for_status()
                data = resp.json()
            if resp.headers.get("X-RateLimit-Remaining") == "0":  # out of quota: wait for refill
                time.sleep(float(resp.headers.get("X-RateLimit-Reset-In", 1)))
            self._write_cache(path, data)
            return data
        raise RuntimeError(f"Gave up on {url} after {self._max_retries} attempts")

    @staticmethod
    def _cache_key(url: str, params: dict | None) -> str:
        raw = url + json.dumps(params or {}, sort_keys=True)
        return hashlib.sha1(raw.encode()).hexdigest()

    @staticmethod
    def _write_cache(path: Path, data: Any) -> None:
        tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(path)  # rename is atomic: a crash never leaves a half-written cache file

    @staticmethod
    def _backoff(attempt: int, server_hint: str | None = None) -> None:
        delay = float(server_hint) if server_hint else min(30.0, 2**attempt)
        time.sleep(delay + random.uniform(0, 0.5))  # jitter so threads don't retry in lockstep

    def _count(self, key: str) -> None:
        with self._stats_lock:
            self.stats[key] += 1
