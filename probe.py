"""
Smoke-test: verify Spotify client credentials auth, search, and
audio-analysis endpoint all work before running the full pipeline.

Usage:
    SPOTIFY_CLIENT_ID=... SPOTIFY_CLIENT_SECRET=... python probe.py
"""
from __future__ import annotations

import os
import sys
import time
import requests

CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("SPOTIFY_CLIENT_SECRET", "")
TOKEN_URL = "https://accounts.spotify.com/api/token"
API_BASE = "https://api.spotify.com/v1"


def get_token(client_id: str, client_secret: str) -> str:
    resp = requests.post(
        TOKEN_URL,
        data={"grant_type": "client_credentials"},
        auth=(client_id, client_secret),
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def search_track(token: str, artist: str, title: str) -> dict | None:
    q = f"artist:{artist} track:{title}"
    resp = requests.get(
        f"{API_BASE}/search",
        params={"q": q, "type": "track", "limit": 1},
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
    )
    if resp.status_code != 200:
        return None
    items = resp.json().get("tracks", {}).get("items", [])
    return items[0] if items else None


def get_audio_analysis(token: str, track_id: str) -> dict | None:
    resp = requests.get(
        f"{API_BASE}/audio-analysis/{track_id}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=20,
    )
    if resp.status_code != 200:
        print(f"  audio-analysis HTTP {resp.status_code}: {resp.text[:200]}")
        return None
    return resp.json()


def get_audio_features(token: str, track_id: str) -> dict | None:
    resp = requests.get(
        f"{API_BASE}/audio-features/{track_id}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
    )
    if resp.status_code != 200:
        print(f"  audio-features HTTP {resp.status_code}: {resp.text[:200]}")
        return None
    return resp.json()


def main() -> None:
    if not CLIENT_ID or not CLIENT_SECRET:
        print("ERROR: set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET env vars")
        sys.exit(1)

    print("── Spotify probe ──────────────────────────────────────────────")

    # 1. Auth
    print("1. authenticating ...")
    t0 = time.time()
    token = get_token(CLIENT_ID, CLIENT_SECRET)
    print(f"   OK ({time.time() - t0:.2f}s) — token length: {len(token)}")

    # 2. Search — use both test songs (the most famous lawsuit pair)
    test_cases = [
        ("Marvin Gaye", "Got to Give It Up"),
        ("Robin Thicke", "Blurred Lines"),
        ("Led Zeppelin", "Stairway to Heaven"),
    ]
    print("2. testing track search ...")
    track_ids = []
    for artist, title in test_cases:
        t0 = time.time()
        track = search_track(token, artist, title)
        if track:
            tid = track["id"]
            track_ids.append(tid)
            print(f"   {artist} — {title}")
            print(f"     id={tid}  popularity={track['popularity']}  ({time.time()-t0:.2f}s)")
        else:
            print(f"   MISS: {artist} — {title}")

    if not track_ids:
        print("ERROR: no tracks found — check credentials and Spotify access")
        sys.exit(1)

    # 3. Audio analysis (deprecated endpoint — may still work)
    print("3. testing audio-analysis endpoint ...")
    tid = track_ids[0]
    t0 = time.time()
    analysis = get_audio_analysis(token, tid)
    if analysis:
        segs = analysis.get("segments", [])
        track_meta = analysis.get("track", {})
        chroma_sample = segs[0]["pitches"] if segs else []
        print(f"   OK ({time.time() - t0:.2f}s)")
        print(f"     segments: {len(segs)}")
        print(f"     track key: {track_meta.get('key')}  mode: {track_meta.get('mode')}  tempo: {track_meta.get('tempo'):.1f} bpm")
        print(f"     first segment chroma (12 pitch classes): {[round(x, 3) for x in chroma_sample]}")
    else:
        print("   audio-analysis unavailable — will use audio-features fallback")

    # 4. Audio features (simpler fallback)
    print("4. testing audio-features endpoint (fallback) ...")
    t0 = time.time()
    features = get_audio_features(token, tid)
    if features:
        print(f"   OK ({time.time() - t0:.2f}s)")
        print(f"     key={features.get('key')}  mode={features.get('mode')}  tempo={features.get('tempo')}  "
              f"valence={features.get('valence')}  energy={features.get('energy')}")
    else:
        print("   audio-features also unavailable — fingerprinting will be degraded")

    print("\nprobe complete. ready to run collect.py → scale.py → reduce.py → analysis.py")


if __name__ == "__main__":
    main()
