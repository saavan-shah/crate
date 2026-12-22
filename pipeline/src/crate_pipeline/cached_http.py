"""The polite-client plumbing shared by every API we call (ListenBrainz, Discogs).

Three jobs besides making requests:
  * Cache:      every answer is saved to disk, so a question is only ever asked once.
  * Rate limit: requests are spaced out across all threads so we never flood a free service.
  * Retry:      temporary failures (timeouts, "slow down", server errors) are retried with backoff.

Each API reports its limits differently, so subclasses override two small hooks:
`_retry_hint` (how long the server asked us to wait) and `_respect_quota` (pause when it's empty).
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


class CachedClient:
    def __init__(
        self,
        cache_dir: Path,
        per_second: float,
        max_retries: int = 5,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._http = httpx.Client(timeout=30, headers={"User-Agent": config.USER_AGENT, **(headers or {})})
        self._cache_dir = cache_dir
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._limiter = RateLimiter(per_second)
        self._max_retries = max_retries
        self._stats_lock = threading.Lock()
        self.stats = {"cache_hits": 0, "requests": 0}

    def _get(self, url: str, params: dict | None = None, headers: dict[str, str] | None = None) -> Any:
        return self._request("GET", url, params=params, headers=headers)

    def _post(self, url: str, body: Any, headers: dict[str, str] | None = None) -> Any:
        """For read-only questions too big for a URL (like 100 song IDs at once)."""
        return self._request("POST", url, body=body, headers=headers)

    def _request(
        self,
        method: str,
        url: str,
        params: dict | None = None,
        body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        # The cache key uses only the question (URL, params, body), never headers, so secrets stay out.
        path = self._cache_dir / f"{self._cache_key(url, params, body)}.json"
        if path.exists():
            self._count("cache_hits")
            return json.loads(path.read_text())

        for attempt in range(self._max_retries):
            self._limiter.wait()
            self._count("requests")
            try:
                resp = self._http.request(method, url, params=params, json=body, headers=headers)
            except httpx.TransportError:  # timeout, dropped connection, ...
                self._backoff(attempt)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:  # "slow down" or server trouble
                self._backoff(attempt, self._retry_hint(resp))
                continue
            if resp.status_code == 404:
                data = None  # unknown ID: cache that answer too
            else:
                resp.raise_for_status()
                data = resp.json()
            self._respect_quota(resp)
            self._write_cache(path, data)
            return data
        raise RuntimeError(f"Gave up on {url} after {self._max_retries} attempts")

    # ---- hooks for subclasses -------------------------------------------------------------

    def _retry_hint(self, resp: httpx.Response) -> str | None:
        """Seconds the server asked us to wait before retrying, if it said."""
        return resp.headers.get("Retry-After")

    def _respect_quota(self, resp: httpx.Response) -> None:
        """Pause if the server says our request quota is used up."""

    # ---- helpers --------------------------------------------------------------------------

    @staticmethod
    def _cache_key(url: str, params: dict | None, body: Any = None) -> str:
        raw = url + json.dumps(params or {}, sort_keys=True)
        if body is not None:
            raw += json.dumps(body, sort_keys=True)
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
