# Crate pipeline (Python)

Finds your seed songs, explores the music similarity graph around them, and (next) builds the three rings: **Neighbors**, **Frontier** and **Far Lands**.

## Quick start
```bash
cd pipeline
uv sync                  # install exact dependency versions from uv.lock
uv run crate identify    # Step 1: match each line in seeds.txt to an exact recording ID
uv run crate crawl       # Steps 1–3: explore outward and save data/songs.parquet + data/links.parquet
uv run crate genres      # Step 4: add Discogs styles to every song (run after crawl)
uv run pytest            # offline unit tests
```
API keys go in `crate/.env` (see `../.env.example`).

## How it works

**1. Identify** (`identify.py`)
- ListenBrainz's lookup turns "Artist - Song" into a first guess.
- Because the same song often exists as several recording IDs, we re-check the artist's songs ourselves and pick the copy whose title really matches and that has the most listens.
- Remixes and live versions are penalized unless you asked for one.

**2. Explore** (`crawl.py`)
- A breadth-first walk outward from the seeds, using ListenBrainz's session-based "similar songs" data.
- Each song keeps only its strongest links, fewer at each hop (default 15 → 8 → 4), and at most 2 per artist, so one artist can't take over.
- Niche songs with too few song-level links **fall back to similar artists**: "people who play this artist also play X", represented by X's most-played song, as a weaker link.

**3. Build the graph** (`models.py`, `store.py`)
- Songs (dots) and links (weighted lines) are saved as Parquet tables, with genres from MusicBrainz tags.

**4. Add genres** (`genres.py`, `discogs.py`)
- Each song already has MusicBrainz genres (broad, community-voted) from the crawl.
- Discogs adds finer **styles** from the song's album ("Neo Soul", "Emo", "Shoegaze"). Each album is looked up once, and Discogs' fuzzy search results are double-checked against the album title.
- If Discogs doesn't know the album (compilations, soundtracks), the artist's most common styles stand in.
- Songs are compared with an **IDF-weighted overlap** of their labels: sharing a rare label like "shoegaze" counts for a lot, sharing "rock" (on almost half the graph) counts for little. Steps 6–7 use this to make Far Lands genuinely different and to explain picks.

**Being a good API citizen** (`cached_http.py`)
- Every response is cached on disk.
- Requests are rate-limited across threads.
- Temporary failures are retried with exponential backoff and jitter.
- Both API clients (ListenBrainz and Discogs) inherit this from one base class, and each only overrides how its server reports rate limits.

## Seeds
`seeds.txt` holds one `Artist - Song` per line. If an artist isn't found, try their name as MusicBrainz lists it; for example, "my dead girlfriend" is listed as **死んだ僕の彼女**.
