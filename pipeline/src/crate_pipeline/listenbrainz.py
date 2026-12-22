"""ListenBrainz: identifying songs, "similar songs/artists" links, popularity and genre tags.

Caching, rate limiting and retries live in cached_http.py, shared with the Discogs client.
"""

from __future__ import annotations

import time
from pathlib import Path

import httpx

from . import config
from .cached_http import CachedClient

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
POPULARITY_BATCH = 100


class ListenBrainzClient(CachedClient):
    def __init__(
        self,
        token: str | None = None,
        cache_dir: Path = config.CACHE_DIR,
        per_second: float = 2.5,
        max_retries: int = 5,
    ) -> None:
        super().__init__(cache_dir, per_second, max_retries)
        self._auth = {"Authorization": f"Token {token or config.listenbrainz_token()}"}

    # ---- endpoints ------------------------------------------------------------------------

    def lookup(self, artist: str, title: str) -> dict | None:
        """Best-guess match for an artist name + song title, or None."""
        data = self._get(
            f"{API}/metadata/lookup/",
            {"artist_name": artist, "recording_name": title},
            headers=self._auth,
        )
        return data if data and data.get("recording_mbid") else None

    def top_recordings(self, artist_mbid: str) -> list[dict]:
        """An artist's songs, most-played first, with listen counts."""
        url = f"{API}/popularity/top-recordings-for-artist/{artist_mbid}"
        return self._get(url, headers=self._auth) or []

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
            out.update(self._get(f"{API}/metadata/recording/", params, headers=self._auth) or {})
        return out

    def popularity(self, mbids: list[str]) -> dict[str, int]:
        """How many different people have played each song: a measure of how well-known it is."""
        out: dict[str, int] = {}
        ids = sorted(set(mbids))
        for i in range(0, len(ids), POPULARITY_BATCH):
            body = {"recording_mbids": ids[i : i + POPULARITY_BATCH]}
            for row in self._post(f"{API}/popularity/recording", body, headers=self._auth) or []:
                if row.get("total_user_count") is not None:
                    out[row["recording_mbid"]] = row["total_user_count"]
        return out

    # ---- ListenBrainz's rate-limit headers --------------------------------------------------

    def _retry_hint(self, resp: httpx.Response) -> str | None:
        return resp.headers.get("X-RateLimit-Reset-In")

    def _respect_quota(self, resp: httpx.Response) -> None:
        if resp.headers.get("X-RateLimit-Remaining") == "0":  # out of quota: wait for refill
            time.sleep(float(resp.headers.get("X-RateLimit-Reset-In", 1)))
