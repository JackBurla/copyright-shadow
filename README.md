# Copyright Shadow · a Burla demo

We scored the harmonic DNA of every charting song against 30 of history's biggest music copyright lawsuits using 1,000 parallel Burla workers. Turns out, thousands of charting songs were acoustically closer to the plaintiff's original than the song that got sued.

| Songs scored | ~50,000 |
|---|---|
| Copyright lawsuits | 30 |
| Burla workers | 1,000 |
| Spotify API calls | ~100,000+ |
| Shadow songs ≥ 0.80 similarity | computed per run |
| Pipeline runtime | ~13 minutes end-to-end |

## The headline

The chord progression at the heart of *Blurred Lines* v. Marvin Gaye's estate? Thousands of other charting songs share it. The melodic contour sued over in *Stairway to Heaven*? It appears in hundreds of songs that predate Led Zeppelin. The descending ostinato at the center of *Dark Horse* v. Flame? An appeals court eventually threw it out — because it was everywhere.

Acoustic similarity is not copyright infringement. But it does reveal which lawsuits were targeting a genuinely unusual song and which were taxing a chord progression.

## What's in this repo

- `index.html` + `css/` + `js/` — the Verdict Board site. Plain HTML + CSS + JS, zero frameworks. Loads from `data/*.json`.
- `lawsuit_songs.py` — seed data: 30 documented copyright cases with the specific musical element identified from court records and musicologist testimony.
- `probe.py` — smoke-test: verify Spotify API auth, search, and audio-analysis all work before running the pipeline.
- `collect.py` — Phase 0: fan out ~1,200 Spotify search queries to 1,000 Burla workers, collect ~50k well-known track IDs.
- `pipeline.py` — worker function: receives a batch of track IDs, calls `/audio-analysis`, builds a 12-dim chroma fingerprint, computes cosine similarity against all lawsuit seeds.
- `scale.py` — Phase 1: shard the corpus, `remote_parallel_map(process_batch, jobs, max_parallelism=1000)`.
- `reduce.py` — Phase 2: fan out one reducer per lawsuit on the cluster, merge top-K results into `samples/cs_reduced.json`.
- `analysis.py` — Phase 3: local. Compute findings + absurdity scores, produce `data/overall.json`, `data/wall.json`, `data/findings.json`, `data/verdicts/*.json`.

## Reproduce

```bash
# Setup
pip install -r requirements.txt
burla login   # or set up self-hosted cluster

# Set credentials
export SPOTIFY_CLIENT_ID=...
export SPOTIFY_CLIENT_SECRET=...

# Verify access
python probe.py

# Phase 0: build corpus (~5 min, 1,000 workers for search fan-out)
python collect.py

# Phase 1: fingerprint + score (~8 min, 1,000 workers for audio-analysis fan-out)
python scale.py

# Phase 2: reduce per-lawsuit on cluster (~20 sec)
python reduce.py

# Phase 3: analysis locally
python analysis.py

# Serve
python -m http.server 8080
# open http://localhost:8080
```

## The pipeline in detail

### Acoustic fingerprinting

Spotify's `/audio-analysis/{id}` endpoint returns a song broken into ~300–500 *segments* — roughly 0.1–0.5 second chunks — each with:

- `pitches[12]` — a chroma vector: relative strength of each pitch class (C through B), normalised 0–1.
- `timbre[12]` — spectral texture coefficients.
- `confidence` — how reliably the segment was detected.

We weight each segment by `confidence × duration` and compute a weighted mean across all segments. The result is a 12-dimensional **harmonic fingerprint** that represents where a song's tonal energy lives across the chromatic scale.

Cosine similarity between two fingerprints measures how similar their pitch-class distributions are. Songs sharing a chord progression (e.g., I–IV–V) tend to cluster their energy on the same pitch classes regardless of key, which is why we also check key proximity and mode (major/minor) match.

**Composite score:**

```
similarity = 0.70 × chroma_cosine
           + 0.15 × mode_match
           + 0.15 × tempo_proximity
```

### Absurdity score

For each lawsuit, we count how many corpus songs score ≥ 0.80 against the plaintiff's original. Divide by corpus size. That's the absurdity score.

If 40% of charting songs score above that threshold, you're not suing for infringement — you're suing for using a common chord progression. If 0.1% score above it, the defendant really was acoustically unusual.

### Why `/audio-analysis` and not `/audio-features`?

`/audio-features` gives 13 high-level scalars (danceability, valence, key, mode, tempo, etc.). Useful, but it tells you what a song *feels like*, not what it *is harmonically*. `/audio-analysis` gives per-segment chroma vectors — the actual distribution of pitch energy across the chromatic scale. That's what lets us compare harmonic content rather than Spotify's own abstraction of it.

Both endpoints are deprecated as of November 2024 but functional. If audio-analysis returns an error for a track, the pipeline falls back to audio-features (key + mode + tempo matching only). These tracks are flagged in the data.

## The lawsuits

All 30 cases are matters of public record. Sources: US federal court opinions (PACER), UK High Court judgments, Wikipedia, *Rolling Stone*, and the *Journal of the Copyright Society of the U.S.A.* Key cases:

| Plaintiff | Defendant | Element | Verdict |
|---|---|---|---|
| Marvin Gaye — Got to Give It Up | Robin Thicke — Blurred Lines | Groove / overall feel | Plaintiff won · $7.4M |
| Marvin Gaye — Let's Get It On | Ed Sheeran — Thinking Out Loud | Chord progression | Defendant won (2024) |
| Spirit — Taurus | Led Zeppelin — Stairway to Heaven | Intro arpeggio | Defendant won (2020) |
| The Chiffons — He's So Fine | George Harrison — My Sweet Lord | Melodic motif | Plaintiff won · $587K |
| Tom Petty — I Won't Back Down | Sam Smith — Stay With Me | Chord + melody | Settled |
| Sami Chokri — Oh Why | Ed Sheeran — Shape of You | Melodic hook | Defendant won (2022) |
| Flame — Joyful Noise | Katy Perry — Dark Horse | Descending ostinato | Defendant won (2020) |
| Queen / Bowie — Under Pressure | Vanilla Ice — Ice Ice Baby | Bass line (identical) | Settled |

…and 22 more.

## Caveats

- Acoustic similarity ≠ legal copyright infringement. This is music data science, not legal analysis.
- Chroma fingerprinting captures pitch-class distribution, not melodic sequence. Two songs can share a fingerprint while sounding different if they arpeggiate the same chords in a different order.
- The corpus skews Anglophone pop, rock, hip-hop, R&B — the same genres over-represented in US copyright litigation.
- No claim is made about the merits of any case. The absurdity score is a descriptive metric, not a legal opinion.

Part of the Burla demo collection. Source: [Burla-Cloud/copyright-shadow](https://github.com/Burla-Cloud/copyright-shadow).

## About

Stream acoustic fingerprints for 50,000+ charting songs across 1,000 parallel Burla workers. Score every song against 30 copyright lawsuits. Find the songs that were equally "guilty" but never sued. `remote_parallel_map` demo.
