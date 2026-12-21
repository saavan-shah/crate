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
    token = os.environ.get("LISTENBRAINZ_TOKEN", "").strip()
    if not token:
        raise RuntimeError("LISTENBRAINZ_TOKEN is missing. Add it to crate/.env (see .env.example).")
    return token
