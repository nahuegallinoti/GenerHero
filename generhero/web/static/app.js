"use strict";
const $ = (s) => document.querySelector(s);
const INST_LABEL = { guitar: "Guitarra", bass: "Bajo", rhythm: "Rhythm", keys: "Teclado", drums: "Batería", vocals: "Voz" };
const INST_ICO = { guitar: "🎸", bass: "🎸", rhythm: "🎸", keys: "🎹", drums: "🥁", vocals: "🎤" };
const DIFF_LABEL = { expert: "Expert", hard: "Hard", medium: "Medium", easy: "Easy" };
const state = {
  audio: null, midi: null, midiToken: null, midiTracks: [], midiAssign: {},
  instruments: new Set(["guitar", "bass", "drums", "vocals"]),
  difficulties: new Set(["expert", "hard", "medium", "easy"]),
  jobId: null, caps: null,
};

function store(k, v) { try { localStorage.setItem("gh_" + k, v); } catch (e) {} }
function load(k) { try { return localStorage.getItem("gh_" + k); } catch (e) { return null; } }

// ------------------------------------------------------------------ capacidades
async function loadCaps() {
  try {
    const r = await fetch("/api/capabilities");
    state.caps = await r.json();
    const c = state.caps;
    $("#caps").innerHTML = [
      ["Demucs", c.demucs], ["basic-pitch", c.basic_pitch], ["Whisper", c.whisper], ["GPU", c.cuda],
    ].map(([n, on]) => `<span class="${on ? "on" : ""}" title="${on ? "disponible" : "no instalado"}">${on ? "✓" : "✗"} ${n}</span>`).join("");
    $("#songs-dir").value = load("songs_dir") || c.default_songs_dir;
    if (!c.demucs) $("#o-stems").checked = false;
    if (!c.whisper) $("#o-whisper").checked = false;
  } catch (e) { /* servidor caído */ }
}

// ------------------------------------------------------------------ chips
function renderChips() {
  $("#inst-chips").innerHTML = Object.keys(INST_LABEL).map((k) =>
    `<span class="chip ${state.instruments.has(k) ? "on" : ""}" data-inst="${k}"><span class="ico">${INST_ICO[k]}</span>${INST_LABEL[k]}</span>`).join("");
  $("#diff-chips").innerHTML = Object.keys(DIFF_LABEL).map((k) =>
    `<span class="chip ${state.difficulties.has(k) ? "on" : ""}" data-diff="${k}">${DIFF_LABEL[k]}</span>`).join("");
}
document.addEventListener("click", (e) => {
  const c = e.target.closest(".chip");
  if (!c) return;
  if (c.dataset.inst) toggle(state.instruments, c.dataset.inst);
  if (c.dataset.diff) toggle(state.difficulties, c.dataset.diff);
  renderChips();
  renderMidiTracks();
});
function toggle(set, k) { set.has(k) ? set.delete(k) : set.add(k); }

// ------------------------------------------------------------------ drag & drop
function setupDrop(dropSel, inputSel, onFile) {
  const drop = $(dropSel), input = $(inputSel);
  input.addEventListener("change", () => input.files[0] && onFile(input.files[0]));
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) onFile(f); });
}
setupDrop("#audio-drop", "#audio", (f) => {
  state.audio = f;
  $("#audio-name").textContent = f.name;
  const base = f.name.replace(/\.[^.]+$/, "");
  const parts = base.split(" - ");
  if (parts.length >= 2) {
    if (!$("#m-artist").value) $("#m-artist").value = parts[0].trim();
    if (!$("#m-name").value) $("#m-name").value = parts.slice(1).join(" - ").trim();
  } else if (!$("#m-name").value) $("#m-name").value = base;
  updateMidiLinks();
});
setupDrop("#midi-drop", "#midi", async (f) => {
  state.midi = f;
  $("#midi-name").textContent = f.name + " · leyendo pistas…";
  const fd = new FormData(); fd.append("midi", f);
  const r = await fetch("/api/midi/inspect", { method: "POST", body: fd });
  if (!r.ok) { $("#midi-name").innerHTML = `<span class="err">${(await r.json()).detail}</span>`; return; }
  const j = await r.json();
  state.midiToken = j.token; state.midiTracks = j.tracks; state.midiAssign = j.assign;
  $("#midi-name").textContent = `${f.name} · ${j.tracks.length} pistas`;
  renderMidiTracks();
});

// ------------------------------------------------------------------ buscador de MIDIs
const MIDI_SITES = [
  { name: "BitMidi", url: (q) => `https://bitmidi.com/search?q=${q}` },
  { name: "FreeMIDI", url: (q) => `https://www.google.com/search?q=site%3Afreemidi.org+${q}` },
  { name: "MIDIWorld", url: (q) => `https://www.google.com/search?q=site%3Amidiworld.com+${q}` },
  { name: "MuseScore", note: "exportá a MIDI", url: (q) => `https://musescore.com/sheetmusic?text=${q}` },
  { name: "Songsterr", note: "Guitar Pro", url: (q) => `https://www.songsterr.com/?pattern=${q}` },
  { name: "Ultimate Guitar", note: "Guitar Pro", url: (q) => `https://www.ultimate-guitar.com/search.php?search_type=title&value=${q}` },
  { name: "Google", note: ".mid", url: (q) => `https://www.google.com/search?q=${q}+midi+filetype%3Amid` },
];
function updateMidiLinks() {
  const auto = [$("#m-artist").value, $("#m-name").value].filter(Boolean).join(" ");
  const qv = $("#midi-q").value.trim() || auto;
  if (!$("#midi-q").value.trim() && auto) $("#midi-q").placeholder = auto;
  const q = encodeURIComponent(qv);
  $("#midi-links").innerHTML = qv
    ? MIDI_SITES.map((s) => `<a href="${s.url(q)}" target="_blank" rel="noopener">🔎 ${s.name}${s.note ? `<small>${s.note}</small>` : ""}</a>`).join("")
    : `<span class="hint">Escribí artista y título (o cargá el audio) para buscar.</span>`;
}
["#midi-q", "#m-artist", "#m-name"].forEach((s) => $(s).addEventListener("input", updateMidiLinks));

function renderMidiTracks() {
  if (!state.midiTracks.length) { $("#midi-tracks").innerHTML = ""; return; }
  const insts = [...state.instruments];
  const opts = (sel) => `<option value="-1">— no usar —</option>` + state.midiTracks.map((t) =>
    `<option value="${t.index}" ${sel === t.index ? "selected" : ""}>${escapeHtml(t.name)} (${t.n_notes} notas${t.is_drum ? ", batería" : ""})</option>`).join("");
  $("#midi-tracks").innerHTML = `<table><tr><th>Instrumento</th><th>Pista del MIDI</th></tr>` +
    insts.map((i) => `<tr><td>${INST_ICO[i]} ${INST_LABEL[i]}</td><td><select data-assign="${i}">${opts(state.midiAssign[i] ?? -1)}</select></td></tr>`).join("") +
    `</table><p class="hint">Los instrumentos sin pista se transcriben desde el audio.</p>`;
  document.querySelectorAll("[data-assign]").forEach((s) => s.addEventListener("change", () => {
    const v = parseInt(s.value, 10);
    if (v < 0) delete state.midiAssign[s.dataset.assign]; else state.midiAssign[s.dataset.assign] = v;
  }));
}
function escapeHtml(s) { return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

// ------------------------------------------------------------------ generar
$("#go").addEventListener("click", async () => {
  if (!state.audio) { alert("Primero cargá el audio de la canción."); return; }
  if (!state.instruments.size || !state.difficulties.size) { alert("Elegí al menos un instrumento y una dificultad."); return; }
  const formats = [];
  if ($("#f-mid").checked) formats.push("mid");
  if ($("#f-chart").checked) formats.push("chart");
  if (!formats.length) formats.push("mid");
  const options = {
    instruments: [...state.instruments], difficulties: [...state.difficulties], formats,
    use_stems: $("#o-stems").checked, export_stems: $("#o-export-stems").checked,
    double_kick: $("#o-double-kick").checked, drum_dynamics: $("#o-dynamics").checked,
    open_notes: $("#o-open").checked, taps: $("#o-taps").checked, lead_in: $("#o-leadin").checked,
    use_whisper: $("#o-whisper").checked, language: $("#o-lang").value || null,
    lyrics_text: $("#o-lyrics").value || null,
    bpm_hint: parseFloat($("#o-bpm").value) || null,
    midi_track_map: state.midiToken ? state.midiAssign : null,
  };
  const meta = {
    name: $("#m-name").value, artist: $("#m-artist").value || "Unknown", album: $("#m-album").value,
    year: $("#m-year").value, genre: $("#m-genre").value, charter: $("#m-charter").value,
  };
  const fd = new FormData();
  fd.append("audio", state.audio);
  if (state.midiToken) fd.append("midi_token", state.midiToken);
  fd.append("meta", JSON.stringify(meta));
  fd.append("options", JSON.stringify(options));
  $("#go").disabled = true;
  $("#progress").classList.remove("hidden");
  setProgress(1, "Subiendo archivos…");
  const r = await fetch("/api/jobs", { method: "POST", body: fd });
  if (!r.ok) { setProgress(0, `<span class="err">${(await r.json()).detail}</span>`); $("#go").disabled = false; return; }
  state.jobId = (await r.json()).id;
  poll();
});

function setProgress(p, msg) { $("#bar-fill").style.width = p + "%"; $("#progress-msg").innerHTML = msg; }

async function poll() {
  const r = await fetch(`/api/jobs/${state.jobId}`);
  const j = await r.json();
  if (j.status === "error") {
    setProgress(0, `<span class="err">Error: ${escapeHtml(j.error)}</span>`);
    $("#go").disabled = false; return;
  }
  setProgress(j.progress, escapeHtml(j.message || ""));
  if (j.status === "done") { $("#go").disabled = false; showResult(j); return; }
  setTimeout(poll, 800);
}

// ------------------------------------------------------------------ resultado
async function showResult(job) {
  $("#step-result").classList.remove("hidden");
  const rep = job.report;
  $("#result-actions").classList.toggle("hidden", !job.zip);
  $("#dl").href = `/api/jobs/${job.id}/download`;
  if (rep) {
    const m = rep.methods || {};
    const counts = rep.counts || {};
    const stats = [];
    stats.push(`<div class="stat"><b>Tempo</b><span>${escapeHtml(m.tempo || "")}</span></div>`);
    stats.push(`<div class="stat"><b>Separación</b><span>${escapeHtml(m.stems || "—")}</span></div>`);
    for (const [inst, byDiff] of Object.entries(counts)) {
      stats.push(`<div class="stat"><b>${INST_ICO[inst]} ${INST_LABEL[inst]} · dif. ${rep.tiers?.[inst] ?? "?"}/6</b><span>${Object.entries(byDiff).map(([d, n]) => `${DIFF_LABEL[d][0]}:${n}`).join(" · ")}</span><br><small class="hint">${escapeHtml(m[inst] || "")}</small></div>`);
    }
    if (rep.vocal_notes) stats.push(`<div class="stat"><b>🎤 Voz · dif. ${rep.tiers?.vocals ?? "?"}/6</b><span>${rep.vocal_notes} notas</span><br><small class="hint">${escapeHtml(m.lyrics || "sin letra automática")}</small></div>`);
    const s = rep.issues_summary || {};
    stats.push(`<div class="stat"><b>Validación</b><span>${s.error || 0} errores · ${s.warning || 0} avisos</span></div>`);
    if (rep.warnings?.length) stats.push(`<div class="warnbox">⚠ ${rep.warnings.map(escapeHtml).join("<br>⚠ ")}</div>`);
    $("#summary").innerHTML = stats.join("");
    $("#issues-title").textContent = `Informe de validación (${(s.error || 0) + (s.warning || 0)})`;
    $("#issues").innerHTML = (rep.issues || []).map((i) =>
      `<div class="issue"><span class="sev-${i.severity}">${i.severity}</span> · ${i.instrument}/${i.difficulty} · ${fmtTime(i.seconds)} — ${escapeHtml(i.message)}</div>`).join("") || `<p class="hint">Sin problemas 🎉</p>`;
  } else {
    $("#summary").innerHTML = ""; $("#issues").innerHTML = "";
  }
  const pv = await (await fetch(`/api/jobs/${job.id}/preview`)).json();
  Demo.load(pv, `/api/jobs/${job.id}/audio`);
  $("#step-result").scrollIntoView({ behavior: "smooth" });
}
function fmtTime(s) { const m = Math.floor(s / 60); return `${m}:${String(Math.floor(s % 60)).padStart(2, "0")}`; }

$("#install").addEventListener("click", async () => {
  const dir = $("#songs-dir").value.trim();
  store("songs_dir", dir);
  const fd = new FormData(); fd.append("songs_dir", dir);
  const r = await fetch(`/api/jobs/${state.jobId}/install`, { method: "POST", body: fd });
  const j = await r.json();
  alert(r.ok ? `Copiado a:\n${j.installed}\n\nEn Clone Hero: Settings → Scan Songs.` : j.detail);
});

// ------------------------------------------------------------------ abrir chart existente
$("#open-existing").addEventListener("click", (e) => { e.preventDefault(); $("#existing-chart").click(); });
$("#existing-chart").addEventListener("change", () => {
  if (!$("#existing-chart").files[0]) return;
  alert("Ahora elegí el audio de ese chart (song.ogg / .opus / .mp3). Si cancelás, se abre sin audio.");
  $("#existing-audio").click();
});
$("#existing-audio").addEventListener("change", openExisting);
$("#existing-audio").addEventListener("cancel", openExisting);
let openedExisting = false;
async function openExisting() {
  if (openedExisting) return; openedExisting = true;
  const fd = new FormData();
  fd.append("chart", $("#existing-chart").files[0]);
  if ($("#existing-audio").files[0]) fd.append("audio", $("#existing-audio").files[0]);
  const r = await fetch("/api/preview-upload", { method: "POST", body: fd });
  openedExisting = false;
  if (!r.ok) { alert((await r.json()).detail); return; }
  state.jobId = (await r.json()).id;
  const j = await (await fetch(`/api/jobs/${state.jobId}`)).json();
  showResult(j);
}

renderChips();
updateMidiLinks();
loadCaps();
