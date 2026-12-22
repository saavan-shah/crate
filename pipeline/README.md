# Crate pipeline (Python)

Finds your seed songs, explores the music similarity graph around them, and draws three rings of suggestions around any song: **Neighbors** (1 step away), **Frontier** (2) and **Far Lands** (3–4).

## Quick start
```bash
cd pipeline
uv sync                                    # install exact dependency versions from uv.lock
uv run crate rings                         # rings around every song in seeds.txt
uv run crate rings "Frank Ocean - Thinkin Bout You"   # rings around one song (any song in the map)
uv run crate rings --seeds seeds2.txt      # another seed list: its map is built the first time
uv run pytest                              # offline unit tests
```
API keys go in `crate/.env` (see `../.env.example`).

**Seed lists and maps.** Each seed list gets its own map in `data/graphs/<list name>/`. `crate rings` builds it automatically the first time, and rebuilds it if you add or remove songs; comment changes don't count. The first build of a new list takes about 10–30 minutes. All maps share one API cache, so songs already fetched for another list come back instantly.

**Run dumps.** Every `crate rings` run is also saved to `dumps/` (gitignored), named by time, seed list and pin, e.g. `2026-12-22_15-30-12_seeds2_redbone.txt`. The file starts with the exact command and knobs, so any result can be reproduced. Add `--no-dump` to skip saving.

**Individual steps**, if you want to run them one at a time (all take `--seeds`):
```bash
uv run crate identify    # Step 1: match each line of the seed list to an exact recording ID
uv run crate crawl       # Steps 1–3: explore outward and save the map
uv run crate genres      # Step 4: add Discogs styles to every song in the map
```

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

**5. Find the rings** (`rings.py`)
- A breadth-first walk outward from the pin, following links in both directions, so any song in the graph can be a pin.
- Each song lands in the closest ring it can reach. Among the paths of that length, the strongest is kept: the one whose link weights multiply to the biggest number.

**6. Clean up and pick** (`choose.py`)
- **Clean:** drop songs by artists you already know (your seed artists, for now) and duplicate versions of a song.
- **Score:** path strength × a popularity factor × a genre factor.
  - Popularity: "magnets" (songs many others link to) and famous songs (more listeners than the graph's typical song) are pushed down.
  - Genre: in outer rings, songs that sound like the pin are pushed down, so the Far Lands are far in sound too.
- **Diversify (MMR):** pick one at a time, each time taking the best score minus how much the song resembles earlier picks. One song per artist across all three rings.

**7. Explain** (`explain.py`)
- Each pick gets a one-line reason: who plays it alongside the pin, or the chain of songs that led there, plus the genres it shares with the pin (or "a jump from …").

**8. Show and tune** (`atlas.py`, `cli.py`)
- `Atlas` works out the graph-wide facts once, then draws rings for any pin in milliseconds.
- Tuning knobs: `--per-ring`, `--variety` (0 = top scores only), `--popularity-penalty` (0 = off).

**Being a good API citizen** (`cached_http.py`)
- Every response is cached on disk.
- Requests are rate-limited across threads.
- Temporary failures are retried with exponential backoff and jitter.
- Both API clients (ListenBrainz and Discogs) inherit this from one base class, and each only overrides how its server reports rate limits.

## Seeds
`seeds.txt` holds one `Artist - Song` per line. If an artist isn't found, try their name as MusicBrainz lists it; for example, "my dead girlfriend" is listed as **死んだ僕の彼女**.
