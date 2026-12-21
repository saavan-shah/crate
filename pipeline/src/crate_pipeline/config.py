"""Paths, settings and secrets for the pipeline, all in one place."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PIPELINE_DIR = Path(__file__).resolve().parents[2]  # .../crate/pipeline
REPO_DIR = PIPELINE_DIR.parent  # .../crate
DATA_DIR = PIPELINE_DIR / "data"  # gitignored: everything here can be regenerated
CACHE_DIR = DATA_DIR / "cache"
SEEDS_FILE = PIPELINE_DIR / "seeds.txt"

# Read API keys from crate/.env into environment variables.
load_dotenv(REPO_DIR / ".env")

# APIs ask clients to identify themselves honestly.
USER_AGENT = "Crate/0.1 (music discovery side project)"


def listenbrainz_token() -> str:
    return _secret("LISTENBRAINZ_TOKEN")


def discogs_token() -> str:
    return _secret("DISCOGS_TOKEN")


def _secret(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is missing. Add it to crate/.env (see .env.example).")
    return value
