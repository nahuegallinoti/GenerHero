"use strict";
const $ = (s) => document.querySelector(s);
const INST_LABEL = { guitar: "Guitarra", bass: "Bajo", rhythm: "Rhythm", keys: "Teclado", drums: "Batería", vocals: "Voz" };
const INST_ICO = { guitar: "🎸", bass: "🎸", rhythm: "🎸", keys: "🎹", drums: "🥁", vocals: "🎤" };
const DIFF_LABEL = { expert: "Expert", hard: "Hard", medium: "Medium", easy: "Easy" };

// Si la página la sirve el propio GenerHero local, la API está en el mismo origen.
// Si está publicada (Vercel), la API es el GenerHero que corre en la PC del usuario.
const IS_LOCAL = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
const LOCAL_API = "http://127.0.0.1:8765";
const API = IS_LOCAL ? "" : LOCAL_API;

const state = {
  audio: null, midi: null, midiToken: null, midiTracks: [], midiAssign: {},
  audioMetadata: null, inferredMetadata: {},
  instruments: new Set(["guitar", "bass", "drums", "vocals"]),
  difficulties: new Set(["expert", "hard", "medium", "easy"]),
  jobId: null, caps: null, connected: false, objectUrls: [],
};

function store(k, v) { try { localStorage.setItem("gh_" + k, v); } catch (e) {} }
function load(k) { try { return localStorage.getItem("gh_" + k); } catch (e) { return null; } }
function api(path, opts = {}) {
  opts.headers = Object.assign({ "X-GenerHero": "1" }, opts.headers || {});
  return fetch(API + path, opts);
}

// ------------------------------------------------------------------ conexión con el generador
async function loadCaps() {
  try {
    const r = await api("/api/capabilities", { signal: AbortSignal.timeout(30000) });
    if (!r.ok) throw new Error(r.status);
    state.caps = await r.json();
    state.connected = true;
  } catch (e) {
    state.connected = false;
  }
  renderConnection();
  const c = state.caps;
  if (!c) return;
  $("#caps").innerHTML = [
    ["Demucs", c.demucs], ["basic-pitch", c.basic_pitch], ["Whisper", c.whisper], ["GPU", c.cuda],
  ].map(([n, on]) => `<span class="${on ? "on" : ""}" title="${on ? "disponible" : "no instalado"}">${on ? "✓" : "✗"} ${n}</span>`).join("");
  $("#songs-dir").value = load("songs_dir") || c.default_songs_dir;
  $("#o-stems").disabled = !c.demucs;
  if (!c.demucs) $("#o-stems").checked = false;
  syncStemOptions();
  if (!c.whisper) $("#o-whisper").checked = false;
}

function syncStemOptions() {
  $("#o-export-stems").disabled = !$("#o-stems").checked;
}
$("#o-stems").addEventListener("change", syncStemOptions);

function renderConnection() {
  const box = $("#conn");
  if (state.connected) {
    box.className = "conn ok";
    box.innerHTML = IS_LOCAL
      ? "● Generador listo"
      : "● Conectado al GenerHero de tu PC";
  } else {
    box.className = "conn off";
    box.innerHTML = `● Generador no conectado. Para crear charts abrí <b>GenerHero</b> en tu PC
      (doble clic en <code>iniciar.bat</code>) y <a href="#" id="retry">reintentá</a>.
      <small>El visor y la demo funcionan igual sin él.</small>`;
    const r = $("#retry");
    if (r) r.addEventListener("click", (e) => { e.preventDefault(); loadCaps(); });
  }
  $("#go").disabled = !state.connected;
  $("#install-box").classList.toggle("hidden", !state.connected);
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
function setupDrop(dropSel, inputSel, onFiles) {
  const drop = $(dropSel), input = $(inputSel);
  input.addEventListener("change", () => input.files.length && onFiles([...input.files]));
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => { const fs = [...e.dataTransfer.files]; if (fs.length) onFiles(fs); });
}
setupDrop("#audio-drop", "#audio", ([f]) => {
  state.audio = f;
  $("#audio-name").textContent = f.name;
  state.audioMetadata = fillAudioMetadata(f);
  // duración (para elegir la versión correcta de la letra)
  state.audioDuration = null;
  try {
    const probe = new Audio();
    probe.preload = "metadata";
    probe.onloadedmetadata = () => {
      if (state.audio === f) state.audioDuration = probe.duration;
      URL.revokeObjectURL(probe.src);
    };
    probe.onerror = () => URL.revokeObjectURL(probe.src);
    probe.src = URL.createObjectURL(f);
  } catch (e) {}
});

const AUDIO_FIELDS = { title: "#m-name", artist: "#m-artist", album: "#m-album" };
for (const [key, selector] of Object.entries(AUDIO_FIELDS)) {
  $(selector).addEventListener("input", () => { delete state.inferredMetadata[key]; });
}

async function fillAudioMetadata(file) {
  let metadata;
  try {
    const q = new URLSearchParams({ filename: file.name });
    const r = await api(`/api/audio/metadata?${q}`, { signal: AbortSignal.timeout(3000) });
    if (!r.ok) throw new Error(r.status);
    metadata = await r.json();
  } catch {
    // Autocompletado básico cuando el generador local todavía no responde.
    const base = file.name.replace(/\.[^.]+$/, "").replace(/\s*[([].*?(video|official|oficial|audio|lyric).*?[)\]]/gi, "").trim();
    const [first, ...rest] = base.split(" - ");
    metadata = rest.length ? { artist: first.trim(), title: rest.join(" - ").trim() } : { title: base };
  }
  if (state.audio !== file) return;
  for (const [key, selector] of Object.entries(AUDIO_FIELDS)) {
    const field = $(selector);
    if (!field.value || field.value === state.inferredMetadata[key]) {
      field.value = metadata[key] || "";
      state.inferredMetadata[key] = field.value;
    }
  }
  updateMidiLinks();
}

// ------------------------------------------------------------------ letra original
async function searchLyrics() {
  const st = $("#lyrics-status");
  $("#lyrics-search").disabled = true;
  try {
    const audio = state.audio;
    await state.audioMetadata;
    if (state.audio !== audio) return;
    const title = $("#m-name").value.trim(), artist = $("#m-artist").value.trim();
    if (!title) { st.textContent = "Completá el título (y mejor también el artista) para buscar la letra."; return; }
    if (!state.connected) { st.textContent = "La búsqueda de letras la hace el GenerHero de tu PC: abrilo primero."; return; }
    st.textContent = "Buscando la letra…";
    const q = new URLSearchParams({ artist, title });
    if (state.audioDuration) q.set("duration", Math.round(state.audioDuration));
    const r = await api(`/api/lyrics?${q}`);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const d = await r.json();
    if (state.audio !== audio) return;
    if (!d.found) {
      const song = [d.artist ?? artist, d.title].filter(Boolean).join(" - ");
      st.textContent = `No se encontró «${song}». Revisá título/artista o pegá la letra a mano.`;
      return;
    }
    $("#o-lyrics").value = d.text;
    st.textContent = `✓ ${d.lines} líneas de ${d.source}${d.synced ? " (sincronizada por línea)" : ""}. Podés corregirla antes de generar.`;
  } catch (e) {
    st.textContent = `No se pudo buscar la letra: ${e.message}`;
  } finally {
    $("#lyrics-search").disabled = false;
  }
}
$("#lyrics-search").addEventListener("click", searchLyrics);
setupDrop("#midi-drop", "#midi", async ([f]) => {
  state.midi = f;
  if (!state.connected) {
    $("#midi-name").innerHTML = `${escapeHtml(f.name)} · <span class="err">abrí GenerHero en tu PC para usarlo</span>`;
    return;
  }
  $("#midi-name").textContent = f.name + " · leyendo pistas…";
  const fd = new FormData(); fd.append("midi", f);
  const r = await api("/api/midi/inspect", { method: "POST", body: fd });
  if (!r.ok) { $("#midi-name").innerHTML = `<span class="err">${escapeHtml((await r.json()).detail)}</span>`; return; }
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
  if (!state.connected) { loadCaps(); return; }
  if (!state.audio) { alert("Primero cargá el audio de la canción."); return; }
  if (!state.instruments.size || !state.difficulties.size) { alert("Elegí al menos un instrumento y una dificultad."); return; }
  const audio = state.audio;
  $("#go").disabled = true;
  await state.audioMetadata;
  if (state.audio !== audio) { $("#go").disabled = false; return; }
  const formats = [];
  if ($("#f-mid").checked) formats.push("mid");
  if ($("#f-chart").checked) formats.push("chart");
  if (!formats.length) formats.push("mid");
  const options = {
    instruments: [...state.instruments], difficulties: [...state.difficulties], formats,
    use_stems: $("#o-stems").checked, export_stems: !$("#o-export-stems").disabled && $("#o-export-stems").checked,
    double_kick: $("#o-double-kick").checked, drum_dynamics: $("#o-dynamics").checked,
    open_notes: $("#o-open").checked, taps: $("#o-taps").checked, lead_in: $("#o-leadin").checked,
    use_whisper: $("#o-whisper").checked, fetch_lyrics: $("#o-fetch-lyrics").checked,
    language: $("#o-lang").value || null,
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
  $("#progress").classList.remove("hidden");
  setProgress(1, "Subiendo archivos…");
  let r;
  try { r = await api("/api/jobs", { method: "POST", body: fd }); }
  catch (e) { setProgress(0, `<span class="err">No se pudo conectar con GenerHero en tu PC.</span>`); $("#go").disabled = false; return; }
  if (!r.ok) { setProgress(0, `<span class="err">${escapeHtml((await r.json()).detail)}</span>`); $("#go").disabled = false; return; }
  state.jobId = (await r.json()).id;
  poll();
});

function setProgress(p, msg) { $("#bar-fill").style.width = p + "%"; $("#progress-msg").innerHTML = msg; }

async function poll() {
  let j;
  try { j = await (await api(`/api/jobs/${state.jobId}`)).json(); }
  catch (e) { setTimeout(poll, 2000); return; }
  if (j.status === "error") {
    setProgress(0, `<span class="err">Error: ${escapeHtml(j.error)}</span>`);
    $("#go").disabled = false; return;
  }
  setProgress(j.progress, escapeHtml(j.message || ""));
  if (j.status === "done") { $("#go").disabled = false; showJobResult(j); return; }
  setTimeout(poll, 800);
}

// ------------------------------------------------------------------ resultado
async function showJobResult(job) {
  const pv = await (await api(`/api/jobs/${job.id}/preview`)).json();
  let sources = null;
  try {
    const base = `/api/jobs/${job.id}`;
    const r = await api(`${base}/tracks`);
    if (r.ok) {
      const tracks = await r.json();
      sources = { instruments: tracks.instruments, fetch: api,
        stem: (i) => `${base}/stem/${i}`, backing: (i) => `${base}/backing/${i}` };
    }
  } catch (e) { /* trabajos anteriores o servidor sin pistas separadas */ }
  showResult({ sources, report: job.report, preview: pv, audioUrl: `${API}/api/jobs/${job.id}/audio`, zip: `${API}/api/jobs/${job.id}/download`, local: true });
}

function showResult({ report: rep, preview, audioUrl, zip, local, sources }) {
  $("#step-result").classList.remove("hidden");
  $("#result-actions").classList.toggle("hidden", !local);
  if (zip) $("#dl").href = zip;
  if (rep) {
    const m = rep.methods || {};
    const counts = rep.counts || {};
    const estimated = new Set(rep.audio_estimated_parts || []);
    const estimateNotice = (inst) => estimated.has(inst)
      ? '<br><small class="err">Notas estimadas desde audio: pueden contener errores u omisiones.</small>' : '';
    const stats = [];
    stats.push(`<div class="stat"><b>Tempo</b><span>${escapeHtml(m.tempo || "")}</span></div>`);
    stats.push(`<div class="stat"><b>Separación</b><span>${escapeHtml(m.stems || "—")}</span></div>`);
    for (const [inst, byDiff] of Object.entries(counts)) {
      stats.push(`<div class="stat"><b>${INST_ICO[inst]} ${INST_LABEL[inst]} · dif. ${rep.tiers?.[inst] ?? "?"}/6</b><span>${Object.entries(byDiff).map(([d, n]) => `${DIFF_LABEL[d][0]}:${n}`).join(" · ")}</span><br><small class="hint">${escapeHtml(m[inst] || "")}</small>${estimateNotice(inst)}</div>`);
    }
    if (rep.vocal_notes) stats.push(`<div class="stat"><b>🎤 Voz · dif. ${rep.tiers?.vocals ?? "?"}/6</b><span>${rep.vocal_notes} notas</span><br><small class="hint">${escapeHtml(m.lyrics || "sin letra automática")}</small>${estimateNotice("vocals")}</div>`);
    const s = rep.issues_summary || {};
    stats.push(`<div class="stat"><b>Validación</b><span>${s.error || 0} errores · ${s.warning || 0} avisos</span></div>`);
    if (rep.warnings?.length) stats.push(`<div class="warnbox">⚠ ${rep.warnings.map(escapeHtml).join("<br>⚠ ")}</div>`);
    $("#summary").innerHTML = stats.join("");
    $("#issues-title").textContent = `Informe de validación (${(s.error || 0) + (s.warning || 0)})`;
    $("#issues").innerHTML = (rep.issues || []).map((i) =>
      `<div class="issue"><span class="sev-${i.severity}">${i.severity}</span> · ${i.instrument}/${i.difficulty} · ${fmtTime(i.seconds)} — ${escapeHtml(i.message)}</div>`).join("") || `<p class="hint">Sin problemas 🎉</p>`;
    $(".issues-box").classList.remove("hidden");
  } else {
    $("#summary").innerHTML = "";
    $(".issues-box").classList.add("hidden");
  }
  Demo.load(preview, audioUrl, sources);
  $("#step-result").scrollIntoView({ behavior: "smooth" });
}
function fmtTime(s) { const m = Math.floor(s / 60); return `${m}:${String(Math.floor(s % 60)).padStart(2, "0")}`; }

$("#install").addEventListener("click", async () => {
  const dir = $("#songs-dir").value.trim();
  store("songs_dir", dir);
  const fd = new FormData(); fd.append("songs_dir", dir);
  const r = await api(`/api/jobs/${state.jobId}/install`, { method: "POST", body: fd });
  const j = await r.json();
  alert(r.ok ? `Copiado a:\n${j.installed}\n\nEn Clone Hero: Settings → Scan Songs.` : j.detail);
});

// ------------------------------------------------------------------ abrir un chart existente (en el navegador)
$("#open-existing").addEventListener("click", (e) => { e.preventDefault(); $("#existing").click(); });
$("#existing").addEventListener("change", () => openExisting([...$("#existing").files]));
setupDrop("#existing-drop", "#existing", openExisting);

async function openExisting(files) {
  const chart = files.find((f) => /^notes\.(mid|chart)$/i.test(f.name)) || files.find((f) => /\.(mid|midi|chart)$/i.test(f.name));
  if (!chart) { alert("Elegí el notes.mid o notes.chart (y, si querés, el audio song.ogg / .opus / .mp3)."); return; }
  const audio = files.find((f) => /^song\.(ogg|opus|mp3|wav)$/i.test(f.name)) || files.find((f) => /\.(ogg|opus|mp3|wav|m4a)$/i.test(f.name));
  let preview;
  try { preview = await ChartIO.previewFromFile(chart); }
  catch (err) { alert("No se pudo leer el chart: " + err.message); return; }
  state.objectUrls.forEach((u) => URL.revokeObjectURL(u));
  state.objectUrls = [];
  let audioUrl = "";
  if (audio) { audioUrl = URL.createObjectURL(audio); state.objectUrls.push(audioUrl); }
  showResult({ report: null, preview, audioUrl, local: false });
}

renderChips();
updateMidiLinks();
loadCaps();
