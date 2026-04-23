"""
Phase 0: Build the song corpus.

Uses Burla to fan out Spotify search queries in parallel, collecting
track IDs for tens of thousands of well-known charting songs spanning
1958–2024. Deduplicates, saves data/corpus.json.

Strategy:
  - Search by year: "year:YYYY" for every year 1958–2024  → 67 queries
  - Search by genre × decade: 8 genres × 7 decades         → 56 queries
  - 10 pagination offsets per query (50 results each)       → 10× multiplier
  - ~123 × 10 × 50 = ~61,500 raw results → ~45–55k unique after dedup

Each worker: one (query_string, offset) → list of track dicts.
The Burla fan-out makes 1,230 parallel Spotify search calls.

Usage:
    SPOTIFY_CLIENT_ID=... SPOTIFY_CLIENT_SECRET=... python collect.py
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Optional

import requests
from burla import remote_parallel_map

CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("SPOTIFY_CLIENT_SECRET", "")
TOKEN_URL = "https://accounts.spotify.com/api/token"
API_BASE = "https://api.spotify.com/v1"
OUT_PATH = Path(__file__).parent / "data" / "corpus.json"


# ── helpers ──────────────────────────────────────────────────────────────────

def _get_token(client_id: str, client_secret: str) -> str:
    resp = requests.post(
        TOKEN_URL,
        data={"grant_type": "client_credentials"},
        auth=(client_id, client_secret),
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


# ── worker (runs on Burla) ────────────────────────────────────────────────────

def search_page(query: str, offset: int, client_id: str, client_secret: str) -> list[dict]:
    """
    One Burla worker: execute a single Spotify search page.
    Returns a list of slim track dicts: {id, name, artist, year, popularity}.
    """
    import time
    import requests

    TOKEN_URL = "https://accounts.spotify.com/api/token"
    API_BASE = "https://api.spotify.com/v1"

    def get_token() -> Optional[str]:
        try:
            r = requests.post(
                TOKEN_URL,
                data={"grant_type": "client_credentials"},
                auth=(client_id, client_secret),
                timeout=10,
            )
            if r.status_code == 200:
                return r.json()["access_token"]
        except Exception:
            pass
        return None

    token = get_token()
    if not token:
        return []

    for attempt in range(3):
        try:
            r = requests.get(
                f"{API_BASE}/search",
                params={"q": query, "type": "track", "limit": 50, "offset": offset},
                headers={"Authorization": f"Bearer {token}"},
                timeout=15,
            )
            if r.status_code == 429:
                retry_after = int(r.headers.get("Retry-After", 2))
                time.sleep(retry_after + 1)
                continue
            if r.status_code == 401:
                # Token expired — re-auth
                token = get_token()
                continue
            if r.status_code != 200:
                return []
            items = r.json().get("tracks", {}).get("items", []) or []
            out = []
            for t in items:
                if not t or not t.get("id"):
                    continue
                artists = t.get("artists") or []
                artist_name = artists[0]["name"] if artists else ""
                release_date = (t.get("album") or {}).get("release_date") or ""
                year = int(release_date[:4]) if release_date and release_date[:4].isdigit() else None
                out.append({
                    "id": t["id"],
                    "name": t.get("name", ""),
                    "artist": artist_name,
                    "year": year,
                    "popularity": t.get("popularity", 0),
                })
            return out
        except Exception:
            time.sleep(2 ** attempt)
    return []


# ── job planning ─────────────────────────────────────────────────────────────

def plan_jobs() -> list[tuple[str, int, str, str]]:
    """
    Returns (query, offset, client_id, client_secret) tuples.
    """
    queries: list[str] = []

    # By year: captures everything charting in that year
    for year in range(1958, 2025):
        queries.append(f"year:{year}")

    # By genre × era: fills in genre-specific long-tail hits
    genres = ["pop", "rock", "hip hop", "r&b", "country", "jazz", "electronic", "soul"]
    eras = [
        "1958-1969", "1970-1979", "1980-1989", "1990-1999",
        "2000-2009", "2010-2019", "2020-2024",
    ]
    for g in genres:
        for era in eras:
            queries.append(f"genre:{g} year:{era}")

    # Each query: 10 pages × 50 results = 500 per query
    jobs = []
    for q in queries:
        for offset in range(0, 500, 50):  # 0, 50, 100, ... 450 → 10 pages
            jobs.append((q, offset, CLIENT_ID, CLIENT_SECRET))

    return jobs


# ── main ─────────────────────────────────────────────────────────────────────

def main() -> None:
    if not CLIENT_ID or not CLIENT_SECRET:
        raise SystemExit("Set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET")

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    jobs = plan_jobs()
    print(f"planned {len(jobs):,} search jobs")
    print(f"  expected results: up to {len(jobs) * 50:,} (before dedup)")

    t0 = time.time()
    pages = remote_parallel_map(
        search_page,
        jobs,
        func_cpu=1,
        func_ram=1,
        grow=True,
        max_parallelism=1000,
        spinner=True,
    )
    elapsed = time.time() - t0

    # Deduplicate by track ID, keep highest-popularity entry
    seen: dict[str, dict] = {}
    for page in pages:
        for track in page:
            tid = track.get("id")
            if not tid:
                continue
            if tid not in seen or track.get("popularity", 0) > seen[tid].get("popularity", 0):
                seen[tid] = track

    tracks = sorted(seen.values(), key=lambda t: -(t.get("popularity") or 0))

    print(f"\nelapsed: {elapsed:.1f}s")
    print(f"unique tracks: {len(tracks):,}")
    print(f"top 5 by popularity:")
    for t in tracks[:5]:
        print(f"  [{t['popularity']:3d}] {t['artist']} — {t['name']} ({t['year']})")

    OUT_PATH.write_text(json.dumps({"tracks": tracks, "collected_at": time.time()}))
    print(f"\nwrote {OUT_PATH} ({OUT_PATH.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
