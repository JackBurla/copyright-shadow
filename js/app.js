/* Copyright Shadow — plain JS, zero frameworks */
"use strict";

// ── State ──────────────────────────────────────────────────────────────────

const state = {
  overall: null,
  wall: null,
  findings: null,
  shadowMode: false,
  activeFilter: "all",
};

// ── Data loading ───────────────────────────────────────────────────────────

async function loadJSON(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
}

async function init() {
  try {
    const [overall, wall, findings] = await Promise.all([
      loadJSON("data/overall.json"),
      loadJSON("data/wall.json"),
      loadJSON("data/findings.json"),
    ]);
    state.overall = overall;
    state.wall = wall;
    state.findings = findings;

    renderStats();
    renderWall();
    renderFindings();
  } catch (e) {
    console.error("load error:", e);
    document.querySelectorAll(".loading").forEach(el => {
      el.textContent = "Data not yet generated — run the pipeline first.";
    });
  }
}

// ── Utilities ──────────────────────────────────────────────────────────────

function fmtNum(n) {
  if (n == null) return "—";
  return n.toLocaleString("en-US");
}

function fmtPct(n) {
  if (n == null) return "—";
  return n.toFixed(1) + "%";
}

function fmtSim(n) {
  if (n == null) return "—";
  return n.toFixed(3);
}

function verdictClass(verdict) {
  return { plaintiff_won: "red", defendant_won: "green", settled: "amber" }[verdict] || "gray";
}

function absurdityColor(score) {
  // 0 = justified (green), 100 = absurd (red)
  const t = score / 100;
  const r = Math.round(77 + (224 - 77) * t);
  const g = Math.round(201 + (82 - 201) * t);
  const b = Math.round(132 + (82 - 132) * t);
  return `rgb(${r},${g},${b})`;
}

function spotifyEmbedUrl(trackId) {
  return `https://open.spotify.com/track/${trackId}`;
}

function esc(s) {
  if (!s) return "";
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

// ── Stats bar ─────────────────────────────────────────────────────────────

function renderStats() {
  const o = state.overall;
  if (!o) return;

  const setVal = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
  };

  setVal("stat-songs", fmtNum(o.n_songs_analyzed));
  setVal("stat-lawsuits", fmtNum(o.n_lawsuits));
  setVal("stat-shadow", fmtNum(o.total_shadow_songs_above_80));
  setVal("stat-workers", "1,000");
  setVal("stat-win-rate", fmtPct(o.plaintiff_win_rate_pct));
  setVal("stat-sim", fmtSim(o.mean_lawsuit_pair_similarity));

  // Update hero dynamic text
  const headlineEl = document.getElementById("hero-headline-num");
  if (headlineEl && o.total_shadow_songs_above_80) {
    headlineEl.textContent = fmtNum(o.total_shadow_songs_above_80);
  }
  const heroSongsEl = document.getElementById("stat-songs-hero");
  if (heroSongsEl && o.n_songs_analyzed) {
    heroSongsEl.textContent = fmtNum(o.n_songs_analyzed);
  }
}

// ── Verdict Board ─────────────────────────────────────────────────────────

function buildCard(row) {
  const vc = verdictClass(row.verdict);
  const simWidth = Math.round((row.pair_similarity || 0) * 100);
  const absWidth = Math.round(row.absurdity_score || 0);
  const absColor = absurdityColor(row.absurdity_score || 0);

  const pSpotify = row.plaintiff_track_id
    ? `<a href="${spotifyEmbedUrl(row.plaintiff_track_id)}" target="_blank" rel="noopener" title="Listen on Spotify" style="color:var(--text-dim);font-size:10px;">♫</a>`
    : "";
  const dSpotify = row.defendant_track_id
    ? `<a href="${spotifyEmbedUrl(row.defendant_track_id)}" target="_blank" rel="noopener" title="Listen on Spotify" style="color:var(--text-dim);font-size:10px;">♫</a>`
    : "";

  const shadowSongs = row.top_shadow_songs || [];
  const shadowItems = shadowSongs.slice(0, 10).map((s, i) => `
    <div class="shadow-song">
      <span class="shadow-song-rank">${i + 1}.</span>
      <div class="shadow-song-info">
        <div class="shadow-song-name">${esc(s.track_name)}</div>
        <div class="shadow-song-meta">${esc(s.artist)}${s.year ? ` · ${s.year}` : ""}</div>
      </div>
      <span class="shadow-song-sim">${fmtSim(s.similarity)}</span>
    </div>
  `).join("");

  const shadowNote = row.n_above_80 > 0
    ? `<strong>${fmtNum(row.n_above_80)}</strong> charting songs score ≥ 0.80 similarity. ${esc(row.defendant_song)} was the only one sued.`
    : `<strong>0</strong> other songs scored above 0.80 — the defendant was a genuine outlier.`;

  const damagesLine = row.damages_fmt
    ? `<span class="damages-tag">${esc(row.damages_fmt)} in damages</span>`
    : `<span class="damages-tag">${esc(row.verdict_label)}</span>`;

  return `
    <div class="verdict-card${row.notable ? " notable" : ""}" data-verdict="${esc(row.verdict)}" data-id="${esc(row.lawsuit_id)}">
      <div class="card-header">
        <div class="card-songs">
          <div class="song-block">
            <div class="song-role">Plaintiff original ${pSpotify}</div>
            <div class="song-name" title="${esc(row.plaintiff_song)}">${esc(row.plaintiff_song)}</div>
            <div class="song-artist">${esc(row.plaintiff_artist)} · ${row.plaintiff_year || "?"}</div>
          </div>
          <div class="vs-divider">vs.</div>
          <div class="song-block">
            <div class="song-role">Accused song ${dSpotify}</div>
            <div class="song-name" title="${esc(row.defendant_song)}">${esc(row.defendant_song)}</div>
            <div class="song-artist">${esc(row.defendant_artist)} · ${row.defendant_year || "?"}</div>
          </div>
        </div>
        <div class="verdict-badge ${vc}">${esc(row.verdict_label)}</div>
      </div>

      <div class="card-body">
        <div class="element-row">
          <span class="element-tag">${esc(row.element_label)}</span>
          <span>${esc(row.element_description)}</span>
        </div>

        <div class="similarity-row">
          <span class="sim-label">Pair similarity</span>
          <div class="sim-bar"><div class="sim-fill" style="width:${simWidth}%"></div></div>
          <span class="sim-value">${fmtSim(row.pair_similarity)}</span>
        </div>

        <div class="shadow-count">
          ${shadowNote}
          <div class="absurdity">Absurdity score: ${fmtPct(row.absurdity_score)} of corpus is equally "guilty"</div>
          <div class="absurdity-bar">
            <div class="absurdity-bar-track">
              <div class="absurdity-bar-fill" style="width:${absWidth}%;background:${absColor}"></div>
            </div>
            <span class="absurdity-label">${Math.round(row.absurdity_score)}%</span>
          </div>
        </div>
      </div>

      <div class="card-footer">
        ${damagesLine}
        ${shadowItems ? `<button class="shadow-toggle" data-id="${esc(row.lawsuit_id)}">Show shadow songs ↓</button>` : ""}
      </div>

      ${shadowItems ? `
        <div class="shadow-panel" id="shadow-${esc(row.lawsuit_id)}">
          <div class="shadow-panel-title">Songs more acoustically similar to "${esc(row.plaintiff_song)}" than "${esc(row.defendant_song)}" — never sued</div>
          <div class="shadow-song-list">${shadowItems}</div>
        </div>
      ` : ""}
    </div>
  `;
}

function renderWall() {
  const container = document.getElementById("verdict-board");
  if (!container || !state.wall) return;

  const rows = (state.wall.rows || []).filter(r =>
    state.activeFilter === "all" || r.verdict === state.activeFilter
  );

  if (!rows.length) {
    container.innerHTML = `<div class="loading">No results for this filter.</div>`;
    return;
  }

  container.innerHTML = `<div class="verdict-grid">${rows.map(buildCard).join("")}</div>`;

  // Wire shadow song toggles
  container.querySelectorAll(".shadow-toggle").forEach(btn => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.id;
      const panel = document.getElementById(`shadow-${id}`);
      if (!panel) return;
      const open = panel.classList.toggle("open");
      btn.textContent = open ? "Hide shadow songs ↑" : "Show shadow songs ↓";
    });
  });
}

// ── Shadow Mode ────────────────────────────────────────────────────────────

function setShadowMode(on) {
  state.shadowMode = on;
  const banner = document.getElementById("shadow-banner");
  if (banner) banner.classList.toggle("active", on);

  // Auto-expand all shadow panels
  document.querySelectorAll(".shadow-panel").forEach(p => {
    p.classList.toggle("open", on);
  });
  document.querySelectorAll(".shadow-toggle").forEach(btn => {
    btn.textContent = on ? "Hide shadow songs ↑" : "Show shadow songs ↓";
  });
}

// ── Filters ────────────────────────────────────────────────────────────────

function setFilter(verdict) {
  state.activeFilter = verdict;
  document.querySelectorAll(".filter-btn").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.verdict === verdict);
  });
  renderWall();
}

// ── Findings ──────────────────────────────────────────────────────────────

function renderVerdictBoardFinding(finding) {
  const rows = finding.rows || [];
  const tableRows = rows.map(row => {
    const vc = verdictClass(row.verdict);
    return `
      <tr>
        <td class="strong">${esc(row.plaintiff_song)} <span style="color:var(--text-dim);font-size:11px;">→ ${esc(row.defendant_song)}</span></td>
        <td>${esc(row.element_label)}</td>
        <td><span class="pill ${vc}">${esc(row.verdict_label)}</span></td>
        <td style="font-family:var(--font-mono)">${fmtNum(row.n_above_80)}</td>
        <td style="font-family:var(--font-mono)">${fmtPct(row.absurdity_score)}</td>
      </tr>
    `;
  }).join("");

  return `
    <table class="data-table">
      <thead><tr>
        <th>Lawsuit</th><th>Element</th><th>Verdict</th><th>Songs ≥ 0.80</th><th>Absurdity</th>
      </tr></thead>
      <tbody>${tableRows}</tbody>
    </table>
  `;
}

function renderElementsFinding(finding) {
  const rows = finding.rows || [];
  return `
    <table class="data-table">
      <thead><tr>
        <th>Musical Element</th><th>Lawsuits</th><th>Plaintiff Win Rate</th><th>Avg Songs ≥ 0.80</th>
      </tr></thead>
      <tbody>${rows.map(r => `
        <tr>
          <td class="strong">${esc(r.element_label)}</td>
          <td style="font-family:var(--font-mono)">${r.n_lawsuits}</td>
          <td style="font-family:var(--font-mono)">${fmtPct(r.plaintiff_win_rate * 100)}</td>
          <td style="font-family:var(--font-mono)">${fmtNum(r.mean_corpus_matches_above_80)}</td>
        </tr>
      `).join("")}</tbody>
    </table>
  `;
}

function renderAbsurdFinding(finding) {
  const rows = finding.rows || [];
  return `
    <table class="data-table">
      <thead><tr>
        <th>Accused song</th><th>vs. Original</th><th>Absurdity</th><th>Verdict</th>
      </tr></thead>
      <tbody>${rows.map(r => `
        <tr>
          <td class="strong">${esc(r.defendant_song)}</td>
          <td>${esc(r.plaintiff_song)} (${r.plaintiff_year || "?"})</td>
          <td style="font-family:var(--font-mono)">${fmtPct(r.absurdity_score)}</td>
          <td><span class="pill ${verdictClass(r.verdict)}">${esc(r.verdict_label)}</span></td>
        </tr>
      `).join("")}</tbody>
    </table>
  `;
}

function renderShadowMapFinding(finding) {
  const rows = finding.rows || [];
  return rows.map(r => `
    <div style="margin-bottom:20px;padding:14px 16px;background:var(--surface-2);border-radius:6px;">
      <div style="font-size:13px;font-weight:600;color:var(--text);margin-bottom:4px;">
        ${esc(r.plaintiff_song)} <span style="color:var(--text-dim);font-weight:400;">by ${esc(r.plaintiff_artist)} (${r.plaintiff_year || "?"})</span>
      </div>
      <div style="font-family:var(--font-mono);font-size:11px;color:var(--text-muted);margin-bottom:10px;">
        ${fmtNum(r.n_above_90)} songs ≥ 0.90 · ${fmtNum(r.n_above_80)} songs ≥ 0.80 · ${fmtNum(r.n_above_70)} songs ≥ 0.70
      </div>
      <div class="shadow-song-list">
        ${(r.top_shadows || []).slice(0, 6).map((s, i) => `
          <div class="shadow-song">
            <span class="shadow-song-rank">${i + 1}.</span>
            <div class="shadow-song-info">
              <div class="shadow-song-name">${esc(s.track_name)}</div>
              <div class="shadow-song-meta">${esc(s.artist)}${s.year ? ` · ${s.year}` : ""}</div>
            </div>
            <span class="shadow-song-sim">${fmtSim(s.similarity)}</span>
          </div>
        `).join("")}
      </div>
    </div>
  `).join("");
}

function renderDecadeFinding(finding) {
  const rows = finding.rows || [];
  const maxMean = Math.max(...rows.map(r => r.mean_similarity || 0), 0.001);
  return `
    <table class="data-table">
      <thead><tr><th>Decade</th><th>Tracks scored</th><th>Mean similarity</th><th>Songs ≥ 0.80</th></tr></thead>
      <tbody>${rows.map(r => `
        <tr>
          <td class="strong">${r.decade_label}</td>
          <td style="font-family:var(--font-mono)">${fmtNum(r.n_tracks)}</td>
          <td>
            <div style="display:flex;align-items:center;gap:8px;">
              <div style="width:80px;height:3px;background:var(--surface-2);border-radius:99px;overflow:hidden;">
                <div style="width:${Math.round(r.mean_similarity/maxMean*100)}%;height:100%;background:var(--accent-blue);border-radius:99px;"></div>
              </div>
              <span style="font-family:var(--font-mono);font-size:12px;">${fmtSim(r.mean_similarity)}</span>
            </div>
          </td>
          <td style="font-family:var(--font-mono)">${fmtPct(r.pct_above_80)}</td>
        </tr>
      `).join("")}</tbody>
    </table>
  `;
}

function renderGenericFinding(finding) {
  const rows = finding.rows || [];
  if (!rows.length) return "<p class='finding-blurb'>No data.</p>";
  // Generic: show top rows as a simple table
  const keys = Object.keys(rows[0]).filter(k =>
    !["top_shadow_songs", "top_shadows", "plaintiff_fp", "defendant_fp"].includes(k)
  ).slice(0, 6);
  return `
    <table class="data-table">
      <thead><tr>${keys.map(k => `<th>${k.replace(/_/g, " ")}</th>`).join("")}</tr></thead>
      <tbody>${rows.slice(0, 20).map(r => `
        <tr>${keys.map(k => `<td>${r[k] != null ? esc(String(r[k])) : "—"}</td>`).join("")}</tr>
      `).join("")}</tbody>
    </table>
  `;
}

const FINDING_RENDERERS = {
  verdict_board:      renderVerdictBoardFinding,
  element_types:      renderElementsFinding,
  most_absurd:        renderAbsurdFinding,
  most_justified:     renderAbsurdFinding,
  shadow_map:         renderShadowMapFinding,
  decade_similarity:  renderDecadeFinding,
  most_cloned:        (f) => renderAbsurdFinding({...f, rows: (f.rows||[]).map(r => ({
    ...r,
    absurdity_score: r.n_songs_in_shadow,
    verdict_label: r.verdict_label || r.verdict,
  }))}),
};

function renderFindings() {
  const container = document.getElementById("findings-list");
  if (!container || !state.findings) return;

  const html = state.findings.map((f, i) => `
    <div class="finding-card" id="finding-${esc(f.id)}">
      <div class="finding-summary" data-id="${esc(f.id)}">
        <span class="finding-number">${String(i + 1).padStart(2, "0")}</span>
        <span class="finding-title-text">${esc(f.title)}</span>
        <span class="finding-chevron">▾</span>
      </div>
      <div class="finding-body">
        <p class="finding-blurb">${esc(f.blurb)}</p>
        <div class="finding-data" data-id="${esc(f.id)}">Loading...</div>
      </div>
    </div>
  `).join("");

  container.innerHTML = html;

  container.querySelectorAll(".finding-summary").forEach(summary => {
    summary.addEventListener("click", () => {
      const card = summary.closest(".finding-card");
      const wasOpen = card.classList.contains("open");
      card.classList.toggle("open", !wasOpen);

      if (!wasOpen) {
        const fid = summary.dataset.id;
        const dataEl = card.querySelector(`.finding-data[data-id="${fid}"]`);
        if (dataEl && dataEl.textContent === "Loading...") {
          const finding = state.findings.find(f => f.id === fid);
          if (finding) {
            const renderer = FINDING_RENDERERS[fid] || renderGenericFinding;
            dataEl.innerHTML = renderer(finding);
          }
        }
      }
    });
  });

  // Auto-open first finding
  const first = container.querySelector(".finding-card");
  if (first) first.querySelector(".finding-summary")?.click();
}

// ── Event wiring ──────────────────────────────────────────────────────────

document.addEventListener("DOMContentLoaded", () => {
  // Shadow mode toggle
  const toggle = document.getElementById("shadow-toggle");
  if (toggle) {
    toggle.addEventListener("change", () => setShadowMode(toggle.checked));
  }

  // Filter buttons
  document.querySelectorAll(".filter-btn").forEach(btn => {
    btn.addEventListener("click", () => setFilter(btn.dataset.verdict));
  });

  init();
});
