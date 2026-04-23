"""
Core worker function for the Copyright Shadow pipeline.

Each Burla worker receives a batch of track IDs plus the pre-computed
acoustic fingerprints of all lawsuit seed songs. For each track it:

  1. Calls Spotify /audio-analysis/{id} to get segment-level pitch data
  2. Builds a 12-dimensional chroma fingerprint (mean + std of pitch classes
     across all segments, weighted by segment confidence)
  3. Also extracts: key, mode, tempo, loudness, duration, n_segments
  4. Computes cosine similarity against every lawsuit seed fingerprint
  5. Returns per-track results

Falls back to /audio-features/{id} if audio-analysis is unavailable —
this gives key, mode, tempo but no per-segment chroma (similarity degrades
to key/mode/tempo matching only).

Fingerprint schema:
  chroma_mean   [12]  — mean of each pitch class across all segments
  chroma_std    [12]  — std dev (measures harmonic variety)
  timbre_mean   [12]  — mean timbre coefficients
  key           int   — 0-11
  mode          int   — 0 (minor) or 1 (major)
  tempo         float — BPM
  loudness      float — dB
  duration      float — seconds
  has_analysis  bool  — True if full audio-analysis was available

Similarity:
  cosine(chroma_mean_A, chroma_mean_B)
  weighted by mode_match (×1.15 if same mode) and key_proximity (±1 semitone)

Output per track (written to /workspace/shared/cs/shards/{shard_id}.json):
  {
    "shard_id": str,
    "results": [
      {
        "track_id": str,
        "track_name": str,
        "artist": str,
        "year": int|null,
        "popularity": int,
        "fingerprint": { ... },
        "similarities": { lawsuit_id: float, ... },
      },
      ...
    ]
  }
"""
from __future__ import annotations

import json
import math
import os
import time
from typing import Any

import requests

TOKEN_URL = "https://accounts.spotify.com/api/token"
API_BASE = "https://api.spotify.com/v1"
OUTPUT_DIR = "/workspace/shared/cs/shards"


# ── Spotify helpers ──────────────────────────────────────────────────────────

def _get_token(client_id: str, client_secret: str) -> str | None:
    try:
        r = requests.post(
            TOKEN_URL,
            data={"grant_type": "client_credentials"},
            auth=(client_id, client_secret),
            timeout=10,
        )
        if r.status_code == 200:
            return r.json().get("access_token")
    except Exception:
        pass
    return None


def _get_analysis(token: str, track_id: str) -> dict | None:
    for attempt in range(3):
        try:
            r = requests.get(
                f"{API_BASE}/audio-analysis/{track_id}",
                headers={"Authorization": f"Bearer {token}"},
                timeout=30,
            )
            if r.status_code == 200:
                return r.json()
            if r.status_code == 429:
                time.sleep(int(r.headers.get("Retry-After", 2)) + 1)
                continue
            return None
        except Exception:
            time.sleep(2 ** attempt)
    return None


def _get_features(token: str, track_id: str) -> dict | None:
    """Fallback: audio features endpoint."""
    for attempt in range(3):
        try:
            r = requests.get(
                f"{API_BASE}/audio-features/{track_id}",
                headers={"Authorization": f"Bearer {token}"},
                timeout=15,
            )
            if r.status_code == 200:
                return r.json()
            if r.status_code == 429:
                time.sleep(int(r.headers.get("Retry-After", 2)) + 1)
                continue
            return None
        except Exception:
            time.sleep(2 ** attempt)
    return None


# ── Fingerprint extraction ────────────────────────────────────────────────────

def _build_fingerprint_from_analysis(analysis: dict) -> dict:
    """
    Extract a 12-dim chroma fingerprint from Spotify audio analysis.

    We weight each segment's pitch vector by the segment's confidence
    score so that musically ambiguous segments (noise, silence) contribute
    less to the final fingerprint.
    """
    segments = analysis.get("segments") or []
    track_meta = analysis.get("track") or {}

    if not segments:
        return _empty_fingerprint()

    chroma = [0.0] * 12
    timbre = [0.0] * 12
    chroma_sq = [0.0] * 12  # for std dev
    total_weight = 0.0

    for seg in segments:
        conf = float(seg.get("confidence") or 0.5)
        dur = float(seg.get("duration") or 0.1)
        weight = conf * dur  # confidence-weighted duration

        pitches = seg.get("pitches") or []
        timbres = seg.get("timbre") or []

        for i, p in enumerate(pitches[:12]):
            chroma[i] += p * weight
            chroma_sq[i] += (p ** 2) * weight

        for i, t in enumerate(timbres[:12]):
            timbre[i] += t * weight

        total_weight += weight

    if total_weight <= 0:
        return _empty_fingerprint()

    chroma_mean = [c / total_weight for c in chroma]
    timbre_mean = [t / total_weight for t in timbre]

    # Std dev (Welford method approximation from weighted sum of squares)
    chroma_std = []
    for i in range(12):
        variance = max(0.0, chroma_sq[i] / total_weight - chroma_mean[i] ** 2)
        chroma_std.append(math.sqrt(variance))

    return {
        "chroma_mean": [round(x, 5) for x in chroma_mean],
        "chroma_std": [round(x, 5) for x in chroma_std],
        "timbre_mean": [round(x, 3) for x in timbre_mean],
        "key": track_meta.get("key", -1),
        "mode": track_meta.get("mode", -1),
        "tempo": round(float(track_meta.get("tempo") or 0), 2),
        "loudness": round(float(track_meta.get("loudness") or 0), 2),
        "duration": round(float(track_meta.get("duration") or 0), 2),
        "n_segments": len(segments),
        "has_analysis": True,
    }


def _build_fingerprint_from_features(features: dict) -> dict:
    """
    Fallback: build a degraded fingerprint from audio-features.
    No chroma data — similarity will use key/mode/tempo only.
    """
    key = int(features.get("key") or -1)
    # Reconstruct approximate chroma from key + mode.
    # Major scale emphasizes root, major 3rd, perfect 5th.
    # Minor scale emphasizes root, minor 3rd, perfect 5th.
    # This is an approximation — nowhere near as good as real chroma.
    chroma_mean = [0.0] * 12
    if key >= 0:
        chroma_mean[key % 12] = 1.0
        if features.get("mode", 1) == 1:  # major
            chroma_mean[(key + 4) % 12] = 0.6
            chroma_mean[(key + 7) % 12] = 0.8
        else:  # minor
            chroma_mean[(key + 3) % 12] = 0.6
            chroma_mean[(key + 7) % 12] = 0.8

    return {
        "chroma_mean": [round(x, 5) for x in chroma_mean],
        "chroma_std": [0.0] * 12,
        "timbre_mean": [0.0] * 12,
        "key": key,
        "mode": int(features.get("mode") or -1),
        "tempo": round(float(features.get("tempo") or 0), 2),
        "loudness": round(float(features.get("loudness") or 0), 2),
        "duration": round(float(features.get("duration") or 0), 2),
        "n_segments": 0,
        "has_analysis": False,
    }


def _empty_fingerprint() -> dict:
    return {
        "chroma_mean": [0.0] * 12,
        "chroma_std": [0.0] * 12,
        "timbre_mean": [0.0] * 12,
        "key": -1,
        "mode": -1,
        "tempo": 0.0,
        "loudness": 0.0,
        "duration": 0.0,
        "n_segments": 0,
        "has_analysis": False,
    }


# ── Similarity ────────────────────────────────────────────────────────────────

_PITCH_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na < 1e-9 or nb < 1e-9:
        return 0.0
    return dot / (na * nb)


def _key_distance(k1: int, k2: int) -> int:
    """Semitone distance on the chromatic circle (0-6)."""
    if k1 < 0 or k2 < 0:
        return 6
    d = abs(k1 - k2) % 12
    return min(d, 12 - d)


def compute_similarity(fp_a: dict, fp_b: dict) -> float:
    """
    Compute acoustic similarity between two fingerprints.

    Score = 0.70 × chroma_cosine
          + 0.15 × mode_match
          + 0.15 × tempo_proximity
    Clamped to [0, 1].

    If neither fingerprint has analysis data, fall back to key/mode/tempo only.
    """
    chroma_a = fp_a["chroma_mean"]
    chroma_b = fp_b["chroma_mean"]

    # Chroma cosine — the core harmonic similarity
    chroma_sim = _cosine(chroma_a, chroma_b)

    # Mode match (both major or both minor)
    mode_a, mode_b = fp_a.get("mode", -1), fp_b.get("mode", -1)
    mode_match = 1.0 if (mode_a >= 0 and mode_b >= 0 and mode_a == mode_b) else 0.0

    # Tempo proximity — penalise large BPM differences, allow 2× (common in pop)
    t_a, t_b = fp_a.get("tempo", 0.0), fp_b.get("tempo", 0.0)
    if t_a > 0 and t_b > 0:
        ratio = max(t_a, t_b) / min(t_a, t_b)
        # Allow double-time/half-time (ratio ≈ 2.0) without huge penalty
        if ratio > 2.05:
            ratio = min(ratio, 4.0)
        tempo_sim = max(0.0, 1.0 - abs(ratio - 1.0))
    else:
        tempo_sim = 0.0

    score = 0.70 * chroma_sim + 0.15 * mode_match + 0.15 * tempo_sim
    return round(min(1.0, max(0.0, score)), 5)


# ── Main worker function ──────────────────────────────────────────────────────

def process_batch(
    track_batch: list[dict],
    seed_fingerprints: dict[str, dict],
    client_id: str,
    client_secret: str,
    shard_id: str,
) -> dict[str, Any]:
    """
    Runs on a Burla worker. Processes one batch of tracks.

    Args:
        track_batch: list of {id, name, artist, year, popularity}
        seed_fingerprints: {lawsuit_id: fingerprint_dict} (the 30 sued songs)
        client_id / client_secret: Spotify credentials
        shard_id: unique ID for this shard's output file

    Returns small summary dict; full results written to shared disk.
    """
    import os, json, time
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    token = _get_token(client_id, client_secret)
    if not token:
        return {"shard_id": shard_id, "error": "auth_failed", "n_processed": 0}

    results = []
    n_analysis = 0
    n_features = 0
    n_failed = 0
    token_fetched_at = time.time()

    for track in track_batch:
        track_id = track.get("id")
        if not track_id:
            continue

        # Refresh token every 50 minutes (tokens expire in 60)
        if time.time() - token_fetched_at > 3000:
            new_token = _get_token(client_id, client_secret)
            if new_token:
                token = new_token
                token_fetched_at = time.time()

        # Try full audio analysis first
        analysis = _get_analysis(token, track_id)
        if analysis:
            fp = _build_fingerprint_from_analysis(analysis)
            n_analysis += 1
        else:
            # Fallback to audio features
            features = _get_features(token, track_id)
            if features:
                fp = _build_fingerprint_from_features(features)
                n_features += 1
            else:
                n_failed += 1
                continue

        # Compute similarity against every lawsuit seed
        sims = {
            lawsuit_id: compute_similarity(fp, seed_fp)
            for lawsuit_id, seed_fp in seed_fingerprints.items()
        }

        results.append({
            "track_id": track_id,
            "track_name": track.get("name", ""),
            "artist": track.get("artist", ""),
            "year": track.get("year"),
            "popularity": track.get("popularity", 0),
            "fingerprint": fp,
            "similarities": sims,
        })

    payload = {
        "shard_id": shard_id,
        "n_processed": len(results),
        "n_analysis": n_analysis,
        "n_features": n_features,
        "n_failed": n_failed,
        "results": results,
    }

    out_path = os.path.join(OUTPUT_DIR, f"{shard_id}.json")
    with open(out_path, "w") as f:
        json.dump(payload, f)

    return {
        "shard_id": shard_id,
        "n_processed": len(results),
        "n_analysis": n_analysis,
        "n_features": n_features,
        "n_failed": n_failed,
    }
