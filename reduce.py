"""
Phase 2: Merge all shard outputs into per-lawsuit ranked lists.

Reads all /workspace/shared/cs/shards/*.json files (written by Burla workers).
Runs on the Burla cluster to discover and merge shard files efficiently —
one reducer per lawsuit (up to 30 parallel reducers).

Output: samples/cs_reduced.json — the merged, ranked results per lawsuit.

Usage:
    python reduce.py
"""
from __future__ import annotations

import argparse
import io
import json
import os
import pickle
import time
from pathlib import Path
from typing import Any

from burla import remote_parallel_map

SHARD_DIR = "/workspace/shared/cs/shards"
HERE = Path(__file__).parent
SEED_FP_PATH = HERE / "data" / "seed_fingerprints.json"
OUT_PATH = HERE / "samples" / "cs_reduced.json"

TOP_K_PER_LAWSUIT = 200  # keep top 200 most similar songs per lawsuit


# ── Discovery (runs on cluster) ──────────────────────────────────────────────

def discover_shards(_: int) -> list[str]:
    """Called on one cluster node; lists all shard file names."""
    import os
    if not os.path.exists(SHARD_DIR):
        return []
    return [f for f in os.listdir(SHARD_DIR) if f.endswith(".json")]


# ── Per-lawsuit reducer (runs on cluster) ────────────────────────────────────

def reduce_lawsuit(lawsuit_id: str, shard_names: list[str]) -> bytes:
    """
    Merge all shards for one lawsuit: collect every track's similarity score
    for this lawsuit, keep top-K, aggregate stats.
    Returns pickle blob to avoid large return-value overhead.
    """
    import os, json, heapq, pickle, io

    heap: list[tuple[float, str, dict]] = []  # (score, track_id, track_dict)
    n_tracks = 0
    scores_sum = 0.0
    scores_above_90 = 0
    scores_above_80 = 0
    scores_above_70 = 0
    seen_ids: set[str] = set()

    for name in shard_names:
        path = os.path.join(SHARD_DIR, name)
        try:
            with open(path) as f:
                shard = json.load(f)
        except Exception:
            continue

        for result in shard.get("results", []):
            tid = result.get("track_id")
            if not tid or tid in seen_ids:
                continue
            seen_ids.add(tid)

            sim = result.get("similarities", {}).get(lawsuit_id, 0.0)
            n_tracks += 1
            scores_sum += sim

            if sim >= 0.90:
                scores_above_90 += 1
            if sim >= 0.80:
                scores_above_80 += 1
            if sim >= 0.70:
                scores_above_70 += 1

            entry = (sim, tid, {
                "track_id": tid,
                "track_name": result.get("track_name", ""),
                "artist": result.get("artist", ""),
                "year": result.get("year"),
                "popularity": result.get("popularity", 0),
                "similarity": round(sim, 5),
                "fingerprint": result.get("fingerprint", {}),
            })

            if len(heap) < TOP_K_PER_LAWSUIT:
                heapq.heappush(heap, entry)
            elif sim > heap[0][0]:
                heapq.heapreplace(heap, entry)

    top_tracks = sorted(
        [e[2] for e in heap],
        key=lambda t: -t["similarity"],
    )

    payload = {
        "lawsuit_id": lawsuit_id,
        "n_tracks_scored": n_tracks,
        "mean_similarity": round(scores_sum / max(n_tracks, 1), 5),
        "n_above_90": scores_above_90,
        "n_above_80": scores_above_80,
        "n_above_70": scores_above_70,
        "top_tracks": top_tracks,
    }

    buf = io.BytesIO()
    pickle.dump(payload, buf, protocol=4)
    return buf.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.parse_args()

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    if not SEED_FP_PATH.exists():
        raise SystemExit(f"Missing {SEED_FP_PATH} — run scale.py first")
    seed_data = json.loads(SEED_FP_PATH.read_text())
    lawsuit_ids = list(seed_data.keys())

    # ── Discover shards on the cluster ────────────────────────────────────────
    print("discovering shard files on cluster ...")
    shard_names_list = remote_parallel_map(
        discover_shards, [0], func_cpu=1, grow=True, spinner=True
    )
    shard_names = shard_names_list[0]
    print(f"  found {len(shard_names):,} shard files")

    if not shard_names:
        raise SystemExit("No shard files found — did scale.py complete successfully?")

    # ── Fan out one reducer per lawsuit ───────────────────────────────────────
    jobs = [(lid, shard_names) for lid in lawsuit_ids]
    print(f"reducing {len(jobs)} lawsuits in parallel ...")

    t0 = time.time()
    blobs = remote_parallel_map(
        reduce_lawsuit,
        jobs,
        func_cpu=1,
        func_ram=4,
        grow=True,
        max_parallelism=len(jobs),
        spinner=True,
    )
    print(f"reduce took {time.time() - t0:.1f}s")

    # ── Merge and enrich with lawsuit metadata ────────────────────────────────
    from lawsuit_songs import LAWSUIT_PAIRS, VERDICT_LABELS, ELEMENT_LABELS
    pairs_by_id = {p["id"]: p for p in LAWSUIT_PAIRS}

    merged: dict[str, Any] = {
        "n_lawsuits": len(lawsuit_ids),
        "lawsuits": {},
    }
    total_tracks = 0

    for blob in blobs:
        reduced = pickle.loads(blob)
        lid = reduced["lawsuit_id"]
        pair = pairs_by_id.get(lid, {})
        seed = seed_data.get(lid, {})

        # Compute "defendant rank" — what rank does the defendant song hold
        # among all corpus songs by similarity to the plaintiff's original?
        d_id = seed.get("defendant_track_id")
        defendant_rank = None
        defendant_sim = seed.get("pair_similarity")
        if d_id:
            for rank, track in enumerate(reduced["top_tracks"], start=1):
                if track["track_id"] == d_id:
                    defendant_rank = rank
                    break

        # If defendant isn't in top-200, estimate rank from similarity distribution
        if defendant_rank is None and defendant_sim is not None:
            n_more_similar = reduced.get("n_above_90", 0) if defendant_sim < 0.90 else 0
            defendant_rank = n_more_similar + 1  # rough estimate

        merged["lawsuits"][lid] = {
            **reduced,
            # Lawsuit metadata
            "plaintiff_song": pair.get("plaintiff_song", ""),
            "plaintiff_artist": pair.get("plaintiff_artist", ""),
            "plaintiff_year": pair.get("plaintiff_year"),
            "defendant_song": pair.get("defendant_song", ""),
            "defendant_artist": pair.get("defendant_artist", ""),
            "defendant_year": pair.get("defendant_year"),
            "verdict": pair.get("verdict", ""),
            "verdict_label": VERDICT_LABELS.get(pair.get("verdict", ""), "Unknown"),
            "damages_usd": pair.get("damages_usd", 0),
            "element_type": pair.get("element_type", ""),
            "element_label": ELEMENT_LABELS.get(pair.get("element_type", ""), "Unknown"),
            "element_description": pair.get("element_description", ""),
            "court": pair.get("court", ""),
            "verdict_year": pair.get("verdict_year"),
            "notable": pair.get("notable", False),
            # Seed fingerprints (for the site)
            "plaintiff_track_id": seed.get("plaintiff_track_id"),
            "defendant_track_id": seed.get("defendant_track_id"),
            "plaintiff_fp": seed.get("plaintiff_fp", {}),
            "defendant_fp": seed.get("defendant_fp", {}),
            "pair_similarity": round(seed.get("pair_similarity", 0.0), 4),
            # Computed
            "defendant_rank": defendant_rank,
            "defendant_similarity": round(defendant_sim or 0.0, 4),
        }
        total_tracks += reduced.get("n_tracks_scored", 0)

    merged["total_tracks_scored"] = total_tracks

    OUT_PATH.write_text(json.dumps(merged))
    print(f"\nwrote {OUT_PATH} ({OUT_PATH.stat().st_size / 1024:.0f} KB)")
    print(f"  total tracks scored: {total_tracks:,}")

    print("\nlawsuit summary:")
    for lid, data in sorted(merged["lawsuits"].items(), key=lambda kv: -kv[1].get("pair_similarity", 0)):
        print(
            f"  {lid:30s}  "
            f"pair_sim={data['pair_similarity']:.3f}  "
            f"defendant_rank={data['defendant_rank']}  "
            f"n_above_80={data['n_above_80']:,}  "
            f"verdict={data['verdict']}"
        )


if __name__ == "__main__":
    main()
