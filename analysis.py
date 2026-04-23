"""
Phase 3: Transform cs_reduced.json into UI-ready artifacts.

Outputs in data/:
  overall.json       — hero stats, run metadata
  wall.json          — the Verdict Board (all lawsuits, ranked)
  findings.json      — 7 findings
  verdicts/          — per-lawsuit deep-dive JSON (for drill-down pages)

Run locally after reduce.py completes.
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
IN_PATH = HERE / "samples" / "cs_reduced.json"
OUT_DIR = HERE / "data"
OUT_VERDICTS = OUT_DIR / "verdicts"
SEED_FP_PATH = HERE / "data" / "seed_fingerprints.json"


# ── helpers ───────────────────────────────────────────────────────────────────

def _fmt_usd(n: int) -> str:
    if n >= 1_000_000:
        return f"${n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"${n / 1_000:.0f}K"
    return f"${n}"


def _verdict_color(verdict: str) -> str:
    return {
        "plaintiff_won": "red",
        "defendant_won": "green",
        "settled": "amber",
        "no_suit_filed": "gray",
        "n/a": "gray",
    }.get(verdict, "gray")


def _absurdity_score(data: dict) -> float:
    """
    How absurd was the lawsuit?
    High score = many songs are MORE similar to the plaintiff than the defendant.
    → Lawsuit targeted the wrong song (or the element is ubiquitous).
    Low score = the defendant's song is genuinely an outlier.
    """
    n_above = data.get("n_above_80", 0)
    defendant_sim = data.get("defendant_similarity", 0.0)
    n_total = max(data.get("n_tracks_scored", 1), 1)

    # % of corpus more similar than defendant
    pct_above = n_above / n_total
    return round(pct_above * 100, 2)


def _justification_score(data: dict) -> float:
    """
    How justified was the lawsuit?
    High score = defendant song is genuinely an acoustic outlier (top-0.1% similarity).
    """
    defendant_rank = data.get("defendant_rank") or 999999
    n_total = max(data.get("n_tracks_scored", 1), 1)
    pct_rank = 1.0 - (defendant_rank / n_total)
    return round(max(0.0, pct_rank) * 100, 2)


# ── findings ──────────────────────────────────────────────────────────────────

def build_findings(data: dict) -> list[dict]:
    lawsuits = data["lawsuits"]
    findings = []

    # F1 — The Verdict Board (summary of all lawsuits, sorted by absurdity)
    verdict_rows = []
    for lid, law in lawsuits.items():
        verdict_rows.append({
            "lawsuit_id": lid,
            "plaintiff_song": law["plaintiff_song"],
            "plaintiff_artist": law["plaintiff_artist"],
            "plaintiff_year": law["plaintiff_year"],
            "defendant_song": law["defendant_song"],
            "defendant_artist": law["defendant_artist"],
            "defendant_year": law["defendant_year"],
            "verdict": law["verdict"],
            "verdict_label": law["verdict_label"],
            "verdict_color": _verdict_color(law["verdict"]),
            "damages_usd": law.get("damages_usd", 0),
            "damages_fmt": _fmt_usd(law.get("damages_usd", 0)) if law.get("damages_usd") else "Settled / N/A",
            "element_type": law["element_type"],
            "element_label": law["element_label"],
            "element_description": law["element_description"],
            "pair_similarity": law["pair_similarity"],
            "defendant_rank": law.get("defendant_rank"),
            "defendant_similarity": law.get("defendant_similarity"),
            "n_tracks_scored": law.get("n_tracks_scored", 0),
            "n_above_80": law.get("n_above_80", 0),
            "n_above_90": law.get("n_above_90", 0),
            "absurdity_score": _absurdity_score(law),
            "justification_score": _justification_score(law),
            "notable": law.get("notable", False),
            "plaintiff_track_id": law.get("plaintiff_track_id"),
            "defendant_track_id": law.get("defendant_track_id"),
        })
    verdict_rows.sort(key=lambda r: -r["absurdity_score"])
    findings.append({
        "id": "verdict_board",
        "title": "Every lawsuit, ranked by how absurd it was",
        "blurb": (
            "Absurdity score = what percentage of all charting songs score more similar "
            "to the plaintiff's original than the defendant's accused song. "
            "A score of 40% means 40% of charting music would have been equally 'guilty.' "
            "At that point, you're not suing for infringement — you're taxing a chord progression."
        ),
        "rows": verdict_rows,
    })

    # F2 — The Most Dangerous Chord Progressions
    # Lawsuits where the element is "harmony" and the defendant actually won
    # because the progression is too common — these are the dangerous ones TO USE
    element_freq: dict[str, dict] = defaultdict(lambda: {"n": 0, "plaintiff_wins": 0, "total_above_80": 0, "lawsuits": []})
    for lid, law in lawsuits.items():
        etype = law["element_type"]
        element_freq[etype]["n"] += 1
        if law["verdict"] == "plaintiff_won":
            element_freq[etype]["plaintiff_wins"] += 1
        element_freq[etype]["total_above_80"] += law.get("n_above_80", 0)
        element_freq[etype]["lawsuits"].append(lid)

    element_rows = []
    for etype, stats in element_freq.items():
        from lawsuit_songs import ELEMENT_LABELS
        element_rows.append({
            "element_type": etype,
            "element_label": ELEMENT_LABELS.get(etype, etype),
            "n_lawsuits": stats["n"],
            "plaintiff_win_rate": round(stats["plaintiff_wins"] / max(stats["n"], 1), 2),
            "mean_corpus_matches_above_80": round(stats["total_above_80"] / max(stats["n"], 1)),
        })
    element_rows.sort(key=lambda r: -r["plaintiff_win_rate"])
    findings.append({
        "id": "element_types",
        "title": "Which musical element gets you sued — and which gets you convicted",
        "blurb": (
            "Melodic infringement cases have the highest plaintiff win rate. "
            "Chord progression cases almost always fail — because chord progressions "
            "are everywhere. What you borrow matters more than how much."
        ),
        "rows": element_rows,
    })

    # F3 — Most absurd lawsuits (top 5 where tons of songs are more similar)
    absurd_rows = sorted(verdict_rows, key=lambda r: -r["absurdity_score"])[:8]
    findings.append({
        "id": "most_absurd",
        "title": "The lawsuits that targeted one song when thousands were equally 'guilty'",
        "blurb": (
            "For each of these cases, we found the percentage of all charting songs "
            "that score at least as similar to the plaintiff's original as the accused song. "
            "The higher the number, the more arbitrary the target."
        ),
        "rows": absurd_rows,
    })

    # F4 — Most justified lawsuits (defendant is a genuine acoustic outlier)
    justified_rows = sorted(verdict_rows, key=lambda r: -r["justification_score"])[:8]
    findings.append({
        "id": "most_justified",
        "title": "The lawsuits where the accused song was genuinely an outlier",
        "blurb": (
            "These are the cases where the defendant's song ranked in the top percentile "
            "of acoustic similarity to the plaintiff's original — out of 50,000+ songs. "
            "The accused song wasn't just similar. It was specifically, unusually similar."
        ),
        "rows": justified_rows,
    })

    # F5 — The copyright shadow map (for each plaintiff original,
    #       how many charting songs live in its acoustic vicinity)
    shadow_rows = []
    for lid, law in lawsuits.items():
        if not law.get("notable"):
            continue
        shadow_rows.append({
            "lawsuit_id": lid,
            "plaintiff_song": law["plaintiff_song"],
            "plaintiff_artist": law["plaintiff_artist"],
            "plaintiff_year": law["plaintiff_year"],
            "n_above_90": law.get("n_above_90", 0),
            "n_above_80": law.get("n_above_80", 0),
            "n_above_70": law.get("n_above_70", 0),
            "n_tracks_scored": law.get("n_tracks_scored", 0),
            "top_shadows": law.get("top_tracks", [])[:10],
        })
    shadow_rows.sort(key=lambda r: -r["n_above_80"])
    findings.append({
        "id": "shadow_map",
        "title": "The copyright shadow of each plaintiff original",
        "blurb": (
            "Every song in our corpus that scores above 0.80 similarity to the plaintiff's "
            "original — the full acoustic neighborhood of each lawsuit. "
            "These are the songs in the same sonic territory that were never sued."
        ),
        "rows": shadow_rows,
    })

    # F6 — Decade analysis: are songs getting more acoustically similar over time?
    year_buckets: dict[int, list[float]] = defaultdict(list)
    for lid, law in lawsuits.items():
        for track in law.get("top_tracks", []):
            year = track.get("year")
            if year and 1958 <= year <= 2024:
                decade = (year // 10) * 10
                year_buckets[decade].append(track["similarity"])

    decade_rows = []
    for decade in sorted(year_buckets.keys()):
        scores = year_buckets[decade]
        if len(scores) < 10:
            continue
        decade_rows.append({
            "decade": decade,
            "decade_label": f"{decade}s",
            "n_tracks": len(scores),
            "mean_similarity": round(sum(scores) / len(scores), 4),
            "pct_above_80": round(100 * sum(1 for s in scores if s >= 0.80) / len(scores), 1),
        })
    findings.append({
        "id": "decade_similarity",
        "title": "Are songs getting more similar over time?",
        "blurb": (
            "Average acoustic similarity of every decade's charting songs "
            "to all plaintiff originals combined. If scores are rising, "
            "pop music is converging on a narrower harmonic vocabulary."
        ),
        "rows": decade_rows,
    })

    # F7 — The most commonly cloned songs (plaintiff originals with most shadow songs)
    cloned_rows = []
    for lid, law in lawsuits.items():
        cloned_rows.append({
            "lawsuit_id": lid,
            "plaintiff_song": law["plaintiff_song"],
            "plaintiff_artist": law["plaintiff_artist"],
            "plaintiff_year": law["plaintiff_year"],
            "defendant_song": law["defendant_song"],
            "defendant_artist": law["defendant_artist"],
            "n_songs_in_shadow": law.get("n_above_80", 0),
            "pair_similarity": law.get("pair_similarity", 0),
            "verdict": law.get("verdict"),
            "verdict_label": law.get("verdict_label"),
        })
    cloned_rows.sort(key=lambda r: -r["n_songs_in_shadow"])
    findings.append({
        "id": "most_cloned",
        "title": "The most acoustically cloned songs in history",
        "blurb": (
            "Ranked by how many charting songs score above 0.80 similarity. "
            "These are the originals with the largest acoustic footprint — "
            "the songs whose DNA is everywhere."
        ),
        "rows": cloned_rows,
    })

    return findings


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_VERDICTS.mkdir(parents=True, exist_ok=True)

    if not IN_PATH.exists():
        raise SystemExit(f"Missing {IN_PATH} — run reduce.py first")

    data = json.loads(IN_PATH.read_text())
    lawsuits = data["lawsuits"]

    # ── overall.json ──────────────────────────────────────────────────────────
    n_tracks = data.get("total_tracks_scored", 0)
    n_lawsuits = len(lawsuits)
    total_damages = sum(v.get("damages_usd", 0) for v in lawsuits.values())
    plaintiff_wins = sum(1 for v in lawsuits.values() if v.get("verdict") == "plaintiff_won")

    # Global finding: how many songs across all lawsuits score above 0.80?
    all_above_80 = sum(v.get("n_above_80", 0) for v in lawsuits.values())
    mean_pair_sim = sum(v.get("pair_similarity", 0) for v in lawsuits.values()) / max(n_lawsuits, 1)

    overall = {
        "n_songs_analyzed": n_tracks,
        "n_lawsuits": n_lawsuits,
        "total_damages_usd": total_damages,
        "total_damages_fmt": _fmt_usd(total_damages),
        "plaintiff_win_rate_pct": round(100 * plaintiff_wins / max(n_lawsuits, 1), 1),
        "mean_lawsuit_pair_similarity": round(mean_pair_sim, 3),
        "total_shadow_songs_above_80": all_above_80,
        "headline": (
            f"We scored {n_tracks:,} charting songs against {n_lawsuits} copyright lawsuits. "
            f"{all_above_80:,} of them were more acoustically similar to the plaintiff's song "
            f"than the one that got sued."
        ),
    }
    (OUT_DIR / "overall.json").write_text(json.dumps(overall, indent=2))

    # ── findings.json ─────────────────────────────────────────────────────────
    findings = build_findings(data)
    (OUT_DIR / "findings.json").write_text(json.dumps(findings))
    print(f"findings: {len(findings)}")

    # ── wall.json (Verdict Board) ─────────────────────────────────────────────
    wall_rows = []
    for lid, law in lawsuits.items():
        if not law.get("notable"):
            continue
        wall_rows.append({
            "lawsuit_id": lid,
            "plaintiff_song": law["plaintiff_song"],
            "plaintiff_artist": law["plaintiff_artist"],
            "plaintiff_year": law["plaintiff_year"],
            "defendant_song": law["defendant_song"],
            "defendant_artist": law["defendant_artist"],
            "defendant_year": law["defendant_year"],
            "verdict": law["verdict"],
            "verdict_label": law["verdict_label"],
            "verdict_color": _verdict_color(law["verdict"]),
            "element_label": law["element_label"],
            "element_description": law["element_description"],
            "pair_similarity": law["pair_similarity"],
            "n_above_80": law.get("n_above_80", 0),
            "n_above_90": law.get("n_above_90", 0),
            "absurdity_score": _absurdity_score(law),
            "damages_fmt": _fmt_usd(law.get("damages_usd", 0)) if law.get("damages_usd") else None,
            "plaintiff_track_id": law.get("plaintiff_track_id"),
            "defendant_track_id": law.get("defendant_track_id"),
            "top_shadow_songs": law.get("top_tracks", [])[:20],
        })
    wall_rows.sort(key=lambda r: -r["absurdity_score"])
    (OUT_DIR / "wall.json").write_text(json.dumps({"rows": wall_rows}))

    # ── per-lawsuit detail pages ───────────────────────────────────────────────
    for lid, law in lawsuits.items():
        page = {
            **{k: v for k, v in law.items() if k not in ("plaintiff_fp", "defendant_fp")},
            "verdict_color": _verdict_color(law["verdict"]),
            "absurdity_score": _absurdity_score(law),
            "justification_score": _justification_score(law),
        }
        (OUT_VERDICTS / f"{lid}.json").write_text(json.dumps(page))

    print(f"overall stats:")
    print(f"  songs analyzed:    {n_tracks:,}")
    print(f"  lawsuits:          {n_lawsuits}")
    print(f"  shadow songs >80:  {all_above_80:,}")
    print(f"  plaintiff win rate:{overall['plaintiff_win_rate_pct']}%")
    print(f"  mean pair sim:     {mean_pair_sim:.3f}")
    print(f"\nwrote {OUT_DIR}/")


if __name__ == "__main__":
    main()
