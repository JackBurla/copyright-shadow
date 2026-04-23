"""
Phase 1: Fan out audio-analysis + fingerprinting to 1,000 Burla workers.

Reads data/corpus.json (built by collect.py).
Reads data/seed_fingerprints.json (pre-computed from lawsuit_songs.py).

Shards the corpus into batches of ~50 tracks, dispatches each batch
to a Burla worker via remote_parallel_map. Each worker:
  - Calls Spotify /audio-analysis for every track in its batch
  - Computes similarity against all lawsuit seed fingerprints
  - Writes results to /workspace/shared/cs/shards/{shard_id}.json

Writes samples/scale_summary.json with run metadata.

Usage:
    SPOTIFY_CLIENT_ID=... SPOTIFY_CLIENT_SECRET=... python scale.py [--limit N] [--batch-size N]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
from pathlib import Path

from burla import remote_parallel_map

from pipeline import process_batch, _get_token, _get_analysis, _build_fingerprint_from_analysis, _build_fingerprint_from_features, _get_features, _empty_fingerprint
from lawsuit_songs import LAWSUIT_PAIRS

CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("SPOTIFY_CLIENT_SECRET", "")

HERE = Path(__file__).parent
CORPUS_PATH = HERE / "data" / "corpus.json"
SEED_FP_PATH = HERE / "data" / "seed_fingerprints.json"
SUMMARY_PATH = HERE / "samples" / "scale_summary.json"


def build_seed_fingerprints(token: str) -> dict[str, dict]:
    """
    For each lawsuit pair, search Spotify for both songs and compute
    their fingerprints locally. This runs once before the fan-out.
    Returns {lawsuit_id: {plaintiff_fp: ..., defendant_fp: ...}}.
    """
    import requests

    API_BASE = "https://api.spotify.com/v1"

    def search_and_fingerprint(artist: str, title: str) -> tuple[str | None, dict]:
        """Returns (spotify_track_id, fingerprint)."""
        try:
            r = requests.get(
                f"{API_BASE}/search",
                params={"q": f"artist:{artist} track:{title}", "type": "track", "limit": 1},
                headers={"Authorization": f"Bearer {token}"},
                timeout=10,
            )
            if r.status_code != 200:
                return None, _empty_fingerprint()
            items = r.json().get("tracks", {}).get("items", [])
            if not items:
                return None, _empty_fingerprint()
            track_id = items[0]["id"]
        except Exception:
            return None, _empty_fingerprint()

        analysis = _get_analysis(token, track_id)
        if analysis:
            return track_id, _build_fingerprint_from_analysis(analysis)
        features = _get_features(token, track_id)
        if features:
            return track_id, _build_fingerprint_from_features(features)
        return track_id, _empty_fingerprint()

    seed_fps: dict[str, dict] = {}
    print(f"building seed fingerprints for {len(LAWSUIT_PAIRS)} lawsuit pairs ...")

    for pair in LAWSUIT_PAIRS:
        lid = pair["id"]
        p_artist, p_song = pair["plaintiff_artist"], pair["plaintiff_song"]
        d_artist, d_song = pair["defendant_artist"], pair["defendant_song"]

        p_id, p_fp = search_and_fingerprint(p_artist, p_song)
        d_id, d_fp = search_and_fingerprint(d_artist, d_song)

        seed_fps[lid] = {
            "lawsuit_id": lid,
            "plaintiff_song": p_song,
            "plaintiff_artist": p_artist,
            "plaintiff_track_id": p_id,
            "plaintiff_fp": p_fp,
            "defendant_song": d_song,
            "defendant_artist": d_artist,
            "defendant_track_id": d_id,
            "defendant_fp": d_fp,
            # pre-compute the lawsuit pair's own similarity score
            "pair_similarity": 0.0,  # filled below
        }
        print(f"  [{lid}] plaintiff={p_id}  defendant={d_id}")

    # Pre-compute similarity between each lawsuit pair
    from pipeline import compute_similarity
    for lid, data in seed_fps.items():
        data["pair_similarity"] = compute_similarity(data["plaintiff_fp"], data["defendant_fp"])

    return seed_fps


def shard_corpus(tracks: list[dict], batch_size: int) -> list[tuple]:
    """Split tracks into batches; return list of (batch, seed_fps_slim, client_id, client_secret, shard_id)."""
    # We pass only the plaintiff fingerprint per lawsuit to workers
    # (we're looking for songs that sound like the PLAINTIFF's original)
    seed_fp_path = SEED_FP_PATH
    seed_data = json.loads(seed_fp_path.read_text())
    # slim: {lawsuit_id: plaintiff_fp}
    seed_slim = {lid: v["plaintiff_fp"] for lid, v in seed_data.items()}

    n = len(tracks)
    n_batches = math.ceil(n / batch_size)
    jobs = []
    for i in range(n_batches):
        batch = tracks[i * batch_size: (i + 1) * batch_size]
        shard_id = f"shard_{i:05d}"
        jobs.append((batch, seed_slim, CLIENT_ID, CLIENT_SECRET, shard_id))
    return jobs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="debug: process only first N tracks")
    ap.add_argument("--batch-size", type=int, default=50, help="tracks per Burla worker")
    ap.add_argument("--max-parallelism", type=int, default=1000)
    args = ap.parse_args()

    if not CLIENT_ID or not CLIENT_SECRET:
        raise SystemExit("Set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET")

    if not CORPUS_PATH.exists():
        raise SystemExit(f"Missing {CORPUS_PATH} — run collect.py first")

    SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)

    # ── Build / load seed fingerprints ────────────────────────────────────────
    if SEED_FP_PATH.exists():
        print(f"loading cached seed fingerprints from {SEED_FP_PATH}")
        seed_data = json.loads(SEED_FP_PATH.read_text())
    else:
        token = _get_token(CLIENT_ID, CLIENT_SECRET)
        if not token:
            raise SystemExit("Spotify auth failed")
        seed_data = build_seed_fingerprints(token)
        SEED_FP_PATH.write_text(json.dumps(seed_data, indent=2))
        print(f"wrote {SEED_FP_PATH}")

    # Print seed similarity scores (sanity check)
    from pipeline import compute_similarity
    print("\nlawsuit pair acoustic similarities (sanity check):")
    for lid, data in seed_data.items():
        sim = data.get("pair_similarity") or compute_similarity(
            data["plaintiff_fp"], data["defendant_fp"]
        )
        p_has = "✓" if data["plaintiff_fp"].get("has_analysis") else "~"
        d_has = "✓" if data["defendant_fp"].get("has_analysis") else "~"
        print(f"  {lid:30s} similarity={sim:.3f}  [{p_has}→{d_has}]")

    # ── Load corpus ───────────────────────────────────────────────────────────
    corpus = json.loads(CORPUS_PATH.read_text())
    tracks = corpus.get("tracks", [])
    if args.limit:
        tracks = tracks[: args.limit]
    print(f"\ncorpus: {len(tracks):,} tracks")

    # ── Plan shards ───────────────────────────────────────────────────────────
    jobs = shard_corpus(tracks, args.batch_size)
    print(f"shards: {len(jobs):,} batches × {args.batch_size} tracks = {len(jobs) * args.batch_size:,} slots")

    # ── Fan out ───────────────────────────────────────────────────────────────
    t0 = time.time()
    summaries = remote_parallel_map(
        process_batch,
        jobs,
        func_cpu=1,
        func_ram=2,
        grow=True,
        max_parallelism=args.max_parallelism,
        spinner=True,
    )
    elapsed = time.time() - t0

    successes = [s for s in summaries if "error" not in s]
    failures = [s for s in summaries if "error" in s]
    total_processed = sum(s.get("n_processed", 0) for s in successes)
    total_analysis = sum(s.get("n_analysis", 0) for s in successes)
    total_features = sum(s.get("n_features", 0) for s in successes)
    total_failed = sum(s.get("n_failed", 0) for s in successes)

    summary = {
        "elapsed_seconds": round(elapsed, 2),
        "elapsed_minutes": round(elapsed / 60, 2),
        "n_shards": len(jobs),
        "n_shards_succeeded": len(successes),
        "n_shards_failed": len(failures),
        "tracks_in_corpus": len(tracks),
        "tracks_processed": total_processed,
        "tracks_with_full_analysis": total_analysis,
        "tracks_with_features_only": total_features,
        "tracks_failed": total_failed,
        "analysis_coverage_pct": round(100 * total_analysis / max(total_processed, 1), 1),
        "throughput_tracks_per_sec": round(total_processed / max(elapsed, 1), 1),
        "n_lawsuit_seeds": len(seed_data),
        "first_failures": failures[:5],
    }
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2))

    print(f"\n{'=' * 70}")
    print(f"elapsed: {summary['elapsed_minutes']} min | "
          f"throughput: {summary['throughput_tracks_per_sec']:,.0f} tracks/sec")
    print(f"processed: {total_processed:,}  "
          f"full-analysis: {total_analysis:,} ({summary['analysis_coverage_pct']}%)  "
          f"features-only: {total_features:,}  failed: {total_failed:,}")
    print(f"shards succeeded: {len(successes)} / failed: {len(failures)}")
    print(f"wrote {SUMMARY_PATH}")


if __name__ == "__main__":
    main()
