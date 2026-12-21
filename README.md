# Crate

**A map of your music taste.** Add a few songs you love and they become pins on a map. Tap any pin to see three rings of suggestions (**Neighbors**, **Frontier** and **Far Lands**), then grow your map one song at a time, as far from home as you dare.

> Status: early development (Phase 0: setup).

## How it works
- **Offline:** build a "world map" of music. Collect a catalog, turn every song into an embedding (by who listens to it and by how it sounds), connect each song to its nearest neighbors, and lay the result out in 2D with named regions.
- **Online:** when you tap a pin, walk the similarity graph outward (1 hop = Neighbors, 2 = Frontier, 3–4 = Far Lands), filter out songs you already know, diversify, and explain why each song is there.

## Repo layout
| Folder | What | Stack |
|---|---|---|
| `pipeline/` | Data collection, embeddings, similarity graph, map layout | Python (uv) |
| `api/` | Ring queries, maps, auth | Go, Postgres + pgvector, Redis |
| `web/` | The interactive map | React, TypeScript, Vite |
| `infra/` | Local services and deployment | Docker Compose, later AWS |
| `docs/` | Architecture notes and decisions | — |

Sound analysis comes from [Beatgrid](../beatgrid), a separate C++ library.
