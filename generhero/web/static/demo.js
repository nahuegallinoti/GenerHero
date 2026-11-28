"use strict";
/* Demo jugable: autopista estilo Guitar Hero / Rock Band sincronizada con el audio.
   Modo Autoplay (ver cómo quedó) y modo Jugar (con el teclado).

   Audio, dos modos:
   - "stems": si el generador exportó el stem del instrumento elegido y su backing
     (mezcla − stem, misma fuente y ganancia; ver /api/jobs/{id}/tracks), se reproducen los dos
     con Web Audio, arrancados en el mismo instante de contexto. Backing + stem ≈ la canción
     original. En modo Jugar, al fallar una nota se silencia SÓLO tu instrumento (el sonido
     real de la grabación, no un sintetizador) y vuelve al acertar.
   - "mezcla": un <audio> con la mezcla completa (sin stems, charts abiertos del disco, voz).
     No reacciona a aciertos/fallos. */
const Demo = (() => {
  const LANE_COLORS = ["#2ecc40", "#ff4136", "#ffdc00", "#2f8cff", "#ff851b"];
  const DRUM_COLORS = { 1: "#ff4136", 2: "#ffdc00", 3: "#2f8cff", 4: "#2ecc40" };
  const OPEN_COLOR = "#b45cff";
  const SP_COLOR = "#7ff3ff";
  const KEYS_FIVE = ["KeyA", "KeyS", "KeyD", "KeyF", "KeyG"];
  const KEYS_DRUM = { Space: 0, KeyS: 1, KeyD: 2, KeyF: 3, KeyG: 4, KeyJ: 1, KeyK: 2, KeyL: 3, Semicolon: 4 };
  const WINDOW = 0.1; // ventana de acierto (s)
  const NAMES = { guitar: "Guitarra", bass: "Bajo", rhythm: "Rhythm", keys: "Teclado", drums: "Batería", vocals: "Voz" };
  const DIFFS = { expert: "Expert", hard: "Hard", medium: "Medium", easy: "Easy" };

  let pv = null, canvas, ctx, audio;
  let inst = null, diff = "expert", mode = "auto";
  let notes = [], sp = [], playing = false, clockStart = 0, clockOffset = 0;
  let score = 0, streak = 0, hits = 0, misses = 0, held = new Set(), flashes = {};
  let duration = 0;
  const $ = (s) => document.querySelector(s);

  // stem exportado que corresponde a cada parte del chart (rhythm no tiene stem propio)
  const STEM_OF = { guitar: "guitar", rhythm: "guitar", bass: "bass", keys: "keys", drums: "drums" };
  // fuentes de la demo: null o { instruments: [...], fetch(path) -> Promise<Response>,
  // stem(i) -> path, backing(i) -> path }
  let sources = null;
  const wa = {
    ctx: null, key: undefined, token: 0, loading: false, error: "",
    player: null, backing: null, duration: 0,   // AudioBuffers decodificados
    nodes: [], gain: null,                       // nodos de la reproducción en curso
    playing: false, t0: 0, pos0: 0, last: 0,     // reloj: ver waPos()
  };

  function init() {
    canvas = $("#highway"); ctx = canvas.getContext("2d"); audio = $("#d-audio");
    $("#d-inst").addEventListener("change", () => { inst = $("#d-inst").value; fillDiffs(); select(); });
    $("#d-diff").addEventListener("change", () => { diff = $("#d-diff").value; select(); });
    $("#d-play").addEventListener("click", toggle);
    document.querySelectorAll("#d-mode button").forEach((b) => b.addEventListener("click", () => {
      document.querySelectorAll("#d-mode button").forEach((x) => x.classList.toggle("on", x === b));
      mode = b.dataset.mode; resetScore(); updateKeysHelp(); setPlayerAudible(true);
    }));
    $("#d-seek").addEventListener("input", () => seek($("#d-seek").value / 1000 * duration));
    audio.addEventListener("loadedmetadata", () => { duration = Math.max(duration, audio.duration || 0); });
    audio.addEventListener("ended", () => { playing = false; $("#d-play").textContent = "▶ Play"; });
    window.addEventListener("keydown", onKey);
    window.addEventListener("keyup", (e) => held.delete(e.code));
    try { $("#d-latency").value = localStorage.getItem("gh_latency") || 0; } catch (e) {}
    $("#d-latency").addEventListener("change", () => { try { localStorage.setItem("gh_latency", $("#d-latency").value); } catch (e) {} });
    window.addEventListener("resize", fit);
    fit();
    requestAnimationFrame(frame);
  }

  function fit() {
    const w = canvas.clientWidth || 900;
    canvas.width = Math.round(w * devicePixelRatio);
    canvas.height = Math.round(w * 0.6 * devicePixelRatio);
    canvas.style.height = Math.round(w * 0.6) + "px";
  }

  function load(preview, audioUrl, src) {
    pause();
    waReset();
    sources = src && Array.isArray(src.instruments) && src.instruments.length ? src : null;
    pv = preview;
    const insts = Object.keys(pv.tracks || {});
    if (pv.vocals && pv.vocals.length) insts.push("vocals");
    $("#d-inst").innerHTML = insts.map((i) => `<option value="${i}">${NAMES[i] || i}</option>`).join("");
    inst = insts[0] || null;
    fillDiffs();
    duration = 0;
    for (const t of Object.values(pv.tracks || {})) for (const ns of Object.values(t)) if (ns.length) duration = Math.max(duration, ns[ns.length - 1][0] + 3);
    if (pv.vocals && pv.vocals.length) duration = Math.max(duration, pv.vocals[pv.vocals.length - 1][1] + 3);
    if (audioUrl) { audio.src = audioUrl; audio.load(); }
    else { audio.removeAttribute("src"); audio.load(); }
    pause(); seek(0); select(); updateKeysHelp();
  }

  function fillDiffs() {
    if (!inst || inst === "vocals") { $("#d-diff").innerHTML = ""; $("#d-diff").disabled = true; return; }
    $("#d-diff").disabled = false;
    const ds = Object.keys(pv.tracks[inst] || {});
    $("#d-diff").innerHTML = ds.map((d) => `<option value="${d}">${DIFFS[d]}</option>`).join("");
    diff = ds.includes(diff) ? diff : ds[0];
    $("#d-diff").value = diff;
  }

  function select() {
    sp = (pv.star_power || {})[inst] || [];
    if (inst === "vocals") notes = (pv.vocals || []).map((n) => ({ t: n[0], end: n[1], pitch: n[2], lyric: n[3] }));
    else if (inst === "drums") notes = (pv.tracks.drums[diff] || []).map((n) => ({ t: n[0], pad: n[1], cym: !!n[2], dk: !!n[3] }));
    else notes = ((pv.tracks || {})[inst]?.[diff] || []).map((n) => ({ t: n[0], lanes: n[1], sus: n[2], flag: n[3] }));
    for (const n of notes) n.sp = sp.some(([a, b]) => n.t >= a - 1e-3 && n.t < b);
    resetScore(); updateKeysHelp();
    prepareAudio();
  }

  function resetScore() {
    score = 0; streak = 0; hits = 0; misses = 0;
    for (const n of notes) { n.hit = false; n.missed = false; }
    const now = time();
    for (const n of notes) if (n.t < now - WINDOW) n.done = true; else n.done = false;
  }

  function updateKeysHelp() {
    let h = "";
    if (mode === "play") {
      if (inst === "drums") h = "Bombo: <kbd>Espacio</kbd> · Rojo <kbd>S</kbd> · Amarillo <kbd>D</kbd> · Azul <kbd>F</kbd> · Verde <kbd>G</kbd>";
      else if (inst === "vocals") h = "La voz se muestra en modo Autoplay (no se puede cantar acá).";
      else h = "Trastes: <kbd>A</kbd> <kbd>S</kbd> <kbd>D</kbd> <kbd>F</kbd> <kbd>G</kbd> (verde → naranja) · Open: <kbd>Espacio</kbd>. Tocá la nota cuando llega a la línea.";
    } else h = "Autoplay: mirá cómo quedó el chart. <kbd>Espacio</kbd> fuera del modo Jugar = play/pausa.";
    $("#d-keys").innerHTML = h;
  }

  // ------------------------------------------------------------------ motor de audio (stems)
  function stemsActive() { return !!(wa.key && wa.player && wa.backing); }
  function wantedStem() {
    const s = STEM_OF[inst];
    return sources && s && sources.instruments.includes(s) ? s : null;
  }
  function ensureCtx() {
    if (!wa.ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) throw new Error("Web Audio no disponible");
      wa.ctx = new AC({ latencyHint: "interactive" });
    }
    return wa.ctx;
  }
  function waReset() {
    waStop();
    wa.token++; wa.key = undefined; wa.loading = false; wa.error = "";
    wa.player = wa.backing = null; wa.duration = 0; wa.pos0 = wa.last = 0;
    updateAudioMode();
  }
  async function decode(path) {
    const r = await sources.fetch(path);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.arrayBuffer();
    // forma con callbacks: Safari viejo no devuelve promesa
    return await new Promise((ok, ko) => wa.ctx.decodeAudioData(data, ok, ko));
  }
  /* Elige el modo de audio para el instrumento actual. Mantiene la posición (si estaba
     sonando queda en pausa en el mismo punto). */
  async function prepareAudio() {
    const key = wantedStem();
    if (key === wa.key) return;
    const at = audioPos();
    pause();
    waStop();
    const token = ++wa.token;
    wa.key = key; wa.player = wa.backing = null; wa.error = ""; wa.loading = false;
    if (!key) { updateAudioMode(); seekTo(at, false); return; }
    wa.loading = true; updateAudioMode();
    try {
      ensureCtx();
      const [p, b] = await Promise.all([decode(sources.stem(key)), decode(sources.backing(key))]);
      if (token !== wa.token) return;
      wa.player = p; wa.backing = b;
      wa.duration = Math.min(p.duration, b.duration);
      duration = Math.max(duration, wa.duration);
    } catch (e) {
      if (token !== wa.token) return;
      wa.key = null; wa.error = `No se pudieron cargar las pistas separadas (${e.message}); se usa la mezcla.`;
    }
    wa.loading = false;
    updateAudioMode();
    seekTo(at, false);
  }
  /* Instante de contexto que el dispositivo está reproduciendo AHORA (lo que se oye).
     getOutputTimestamp: contextTime = muestra que sale por el dispositivo, performanceTime =
     cuándo (MDN). Respaldo: currentTime menos las latencias que el navegador informe. */
  function heardCtxTime() {
    const c = wa.ctx;
    if (c.getOutputTimestamp) {
      const ts = c.getOutputTimestamp();
      if (ts && ts.contextTime > 0 && ts.performanceTime > 0) {
        // nunca por delante de lo ya renderizado
        return Math.min(c.currentTime, ts.contextTime + (performance.now() - ts.performanceTime) / 1000);
      }
    }
    return c.currentTime - (c.baseLatency || 0) - (c.outputLatency || 0);
  }
  /* Posición (s) del audio que se está oyendo. Antes de que el inicio llegue al parlante
     queda en pos0; nunca retrocede mientras suena. */
  function waPos() {
    if (!wa.playing || !wa.ctx || wa.ctx.state !== "running") return wa.playing ? wa.last : wa.pos0;
    const p = wa.pos0 + (heardCtxTime() - wa.t0);
    wa.last = Math.min(wa.duration, Math.max(wa.last, p));
    return wa.last;
  }
  function waStart() {
    const c = ensureCtx();
    if (c.state !== "running") c.resume().catch(() => {});
    const off = Math.min(Math.max(0, wa.pos0), wa.duration);
    const when = c.currentTime + 0.06; // mismo instante para las dos fuentes
    wa.gain = c.createGain();
    wa.gain.gain.value = playerTarget();
    wa.gain.connect(c.destination);
    const mk = (buf, dest) => {
      const s = c.createBufferSource();
      s.buffer = buf; s.connect(dest); s.start(when, off);
      return s;
    };
    const back = mk(wa.backing, c.destination);
    wa.nodes = [mk(wa.player, wa.gain), back];
    back.onended = () => { if (wa.playing && wa.nodes[1] === back) { pause(); } };
    wa.t0 = when; wa.pos0 = wa.last = off; wa.playing = true;
  }
  function waStop() {
    if (wa.playing) { wa.pos0 = waPos(); wa.last = wa.pos0; }  // reanudar desde lo oído
    wa.playing = false;
    for (const s of wa.nodes) { try { s.onended = null; s.stop(); } catch (e) {} try { s.disconnect(); } catch (e) {} }
    wa.nodes = [];
    if (wa.gain) { try { wa.gain.disconnect(); } catch (e) {} wa.gain = null; }
  }
  // tu instrumento suena siempre en Autoplay; en Jugar se apaga al fallar y vuelve al acertar
  let playerOn = true;
  function playerTarget() { return mode === "play" && !playerOn ? 0 : 1; }
  function setPlayerAudible(on) {
    playerOn = on;
    if (!wa.gain || !wa.ctx) return;
    const g = wa.gain.gain, t = wa.ctx.currentTime;
    g.cancelScheduledValues(t);
    g.setValueAtTime(g.value, t);
    g.setTargetAtTime(playerTarget(), t, on ? 0.004 : 0.015); // fundidos cortos: sin clicks
  }
  function updateAudioMode() {
    const el = $("#d-audio-mode");
    if (!el) return;
    let s;
    if (wa.loading) s = "Audio: cargando pistas separadas…";
    else if (stemsActive()) s = `Audio: canción original con ${NAMES[inst] || inst} separado (en Jugar se silencia si fallás)`;
    else if (wa.error) s = wa.error;
    else if (inst === "vocals") s = "Audio: mezcla original";
    else if (sources) s = "Audio: mezcla original (no hay stem para esta parte)";
    else s = "Audio: mezcla original (sin stems: tu instrumento no se silencia al fallar)";
    el.textContent = s;
  }

  // ------------------------------------------------------------------ reloj
  function audioPos() {
    if (stemsActive()) return waPos();
    if (audio.getAttribute("src") && !isNaN(audio.duration) && audio.readyState >= 2) return audio.currentTime;
    return playing ? (performance.now() - clockStart) / 1000 + clockOffset : clockOffset;
  }
  function time() {
    const lat = (parseFloat($("#d-latency").value) || 0) / 1000;
    return audioPos() - lat;
  }
  function toggle() { playing ? pause() : play(); }
  function play() {
    if (wa.loading) return; // se puede dar Play cuando terminan de cargar las pistas
    playing = true; $("#d-play").textContent = "❚❚ Pausa";
    if (stemsActive()) { waStart(); return; }
    clockStart = performance.now();
    if (audio.getAttribute("src")) audio.play().catch(() => {});
  }
  function pause() {
    if (playing && !stemsActive()) clockOffset = audioPos();
    if (stemsActive()) waStop();
    playing = false; $("#d-play").textContent = "▶ Play";
    audio.pause();
  }
  function seekTo(t, reset) {
    t = Math.max(0, t || 0);
    if (stemsActive()) {
      const was = wa.playing;
      waStop();
      wa.pos0 = wa.last = Math.min(t, wa.duration);
      if (was) waStart();
    } else {
      clockOffset = t; clockStart = performance.now();
      try { audio.currentTime = t; } catch (e) {}
    }
    if (reset) resetScore();
  }
  function seek(t) { seekTo(t, true); setPlayerAudible(true); }

  // ------------------------------------------------------------------ input
  function onKey(e) {
    if (e.target.matches("input, textarea, select")) return;
    if (!$("#step-result") || $("#step-result").classList.contains("hidden")) return;
    if (mode !== "play" || inst === "vocals") {
      if (e.code === "Space") { e.preventDefault(); toggle(); }
      return;
    }
    if (!playing) return;
    if (e.repeat) return;
    const now = time();
    if (inst === "drums") {
      const pad = KEYS_DRUM[e.code];
      if (pad === undefined) return;
      e.preventDefault();
      flashes["d" + pad] = performance.now();
      const n = nearest((n) => n.pad === pad && !n.dk, now);
      if (n) registerHit(n); else breakStreak();
      return;
    }
    let lane = KEYS_FIVE.indexOf(e.code);
    if (e.code === "Space") lane = 7;
    if (lane < 0) return;
    e.preventDefault();
    held.add(e.code);
    flashes["l" + lane] = performance.now();
    const heldLanes = new Set(KEYS_FIVE.map((k, i) => (held.has(k) ? i : -1)).filter((i) => i >= 0));
    if (held.has("Space")) heldLanes.add(7);
    const n = nearest((n) => n.lanes.includes(lane) && n.lanes.every((l) => heldLanes.has(l)), now);
    if (n) registerHit(n);
  }
  function nearest(pred, now) {
    let best = null, bd = WINDOW;
    for (const n of notes) {
      if (n.hit || n.missed || n.done) continue;
      const d = Math.abs(n.t - now);
      if (d <= bd && pred(n)) { best = n; bd = d; }
      if (n.t > now + WINDOW) break;
    }
    return best;
  }
  function multiplier() { return Math.min(4, 1 + Math.floor(streak / 10)); }
  function registerHit(n) { n.hit = true; hits++; streak++; score += 50 * multiplier() * (n.sp ? 2 : 1); setPlayerAudible(true); }
  function breakStreak() { streak = 0; setPlayerAudible(false); }

  // ------------------------------------------------------------------ dibujo
  function frame() {
    requestAnimationFrame(frame);
    if (!ctx) return;
    const now = time();
    if (pv) {
      if (mode === "auto") {
        for (const n of notes) if (!n.hit && n.t <= now && n.t > now - 0.15) { n.hit = true; flash(n); }
      } else {
        for (const n of notes) if (playing && !n.done && !n.hit && !n.missed && n.t < now - WINDOW && !n.dk) { n.missed = true; misses++; breakStreak(); }
      }
      if (duration) $("#d-seek").value = Math.round((now / duration) * 1000);
    }
    draw(now);
  }
  function flash(n) {
    const t = performance.now();
    if (inst === "drums") flashes["d" + n.pad] = t;
    else if (n.lanes) for (const l of n.lanes) flashes["l" + l] = t;
  }

  function draw(now) {
    const W = canvas.width, H = canvas.height;
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = "#07080b"; ctx.fillRect(0, 0, W, H);
    if (!pv || !inst) { text("Generá un chart para verlo acá", W / 2, H / 2, 22, "#9aa3b2"); return; }
    if (inst === "vocals") { drawVocals(now, W, H); hud(now); return; }
    const speed = parseFloat($("#d-speed").value) || 1.2;
    const ahead = 2.0 / speed;
    const nl = inst === "drums" ? 4 : 5;
    const strikeY = H * 0.86, horizon = H * 0.02, hw = W * 0.30;
    const cam = 1, depth = 2.0;
    const proj = (dt) => {
      const z = Math.max(-0.08, dt / ahead) * depth;
      const s = cam / (cam + z);
      return { y: horizon + (strikeY - horizon) * s, s };
    };
    const laneX = (lane, s) => W / 2 + ((lane - (nl - 1) / 2) * (2 * hw / nl)) * s;
    // pista
    const far = proj(ahead), near = proj(-0.08);
    ctx.fillStyle = "#141821";
    ctx.beginPath();
    ctx.moveTo(W / 2 - hw * far.s, far.y); ctx.lineTo(W / 2 + hw * far.s, far.y);
    ctx.lineTo(W / 2 + hw * near.s, near.y); ctx.lineTo(W / 2 - hw * near.s, near.y); ctx.fill();
    // star power activo
    if (sp.some(([a, b]) => now >= a && now < b)) {
      ctx.fillStyle = "rgba(127,243,255,0.07)"; ctx.fill();
    }
    ctx.strokeStyle = "#2a2f3a"; ctx.lineWidth = 1 * devicePixelRatio;
    for (let i = 0; i <= nl; i++) {
      const xf = W / 2 - hw * far.s + (2 * hw * far.s) * i / nl, xn = W / 2 - hw * near.s + (2 * hw * near.s) * i / nl;
      ctx.beginPath(); ctx.moveTo(xf, far.y); ctx.lineTo(xn, near.y); ctx.stroke();
    }
    // tiempos
    for (const [t, down] of pv.beats || []) {
      const dt = t - now;
      if (dt < -0.08 || dt > ahead) continue;
      const p = proj(dt);
      ctx.strokeStyle = down ? "#4a5263" : "#262b35";
      ctx.lineWidth = (down ? 3 : 1.5) * devicePixelRatio * p.s;
      ctx.beginPath(); ctx.moveTo(W / 2 - hw * p.s, p.y); ctx.lineTo(W / 2 + hw * p.s, p.y); ctx.stroke();
    }
    // línea de golpe
    const ps = proj(0);
    for (let i = 0; i < nl; i++) {
      const c = inst === "drums" ? DRUM_COLORS[i + 1] : LANE_COLORS[i];
      const key = inst === "drums" ? "d" + (i + 1) : "l" + i;
      const lit = performance.now() - (flashes[key] || 0) < 120;
      gem(laneX(i, ps.s), ps.y, ps.s, c, lit ? "lit" : "ring");
    }
    // sustains primero
    if (inst !== "drums") {
      for (const n of notes) {
        if (!n.sus) continue;
        const d0 = n.t - now, d1 = n.t + n.sus - now;
        if (d1 < -0.08 || d0 > ahead) continue;
        const a = proj(Math.max(d0, n.hit ? 0 : d0)), b = proj(Math.min(d1, ahead));
        for (const l of n.lanes) {
          if (l === 7) continue;
          ctx.strokeStyle = n.sp ? SP_COLOR : LANE_COLORS[l];
          ctx.globalAlpha = 0.75;
          ctx.lineWidth = 9 * devicePixelRatio * a.s;
          ctx.beginPath(); ctx.moveTo(laneX(l, a.s), a.y); ctx.lineTo(laneX(l, b.s), b.y); ctx.stroke();
          ctx.globalAlpha = 1;
        }
      }
    }
    // notas (de lejos a cerca)
    const vis = notes.filter((n) => n.t - now <= ahead && n.t - now >= -0.08 && !n.hit);
    for (let k = vis.length - 1; k >= 0; k--) {
      const n = vis[k], p = proj(n.t - now);
      if (inst === "drums") {
        if (n.pad === 0) bar(W, hw, p, n.dk ? OPEN_COLOR : "#ff851b", n.sp, n.dk ? 0.55 : 1);
        else gem(laneX(n.pad - 1, p.s), p.y, p.s, n.sp ? SP_COLOR : DRUM_COLORS[n.pad], n.cym ? "cym" : "tom");
      } else if (n.lanes.includes(7)) {
        bar(W, hw, p, n.sp ? SP_COLOR : OPEN_COLOR, false, 1);
      } else {
        for (const l of n.lanes) gem(laneX(l, p.s), p.y, p.s, n.sp ? SP_COLOR : LANE_COLORS[l], n.flag === "tap" ? "tap" : (isHopo(n) ? "hopo" : "strum"));
      }
    }
    hud(now);
  }

  function isHopo(n) {
    if (n.flag === "hopo") return true;
    if (n.flag === "strum" || n.lanes.length > 1) return false;
    const i = notes.indexOf(n);
    if (i <= 0) return false;
    const p = notes[i - 1];
    const gap = n.t - p.t;
    return gap > 0 && !p.lanes.includes(n.lanes[0]) && gap <= hopoSec(n.t);
  }
  function hopoSec(t) {
    // ~1/12 de negra con el tempo local (aprox. desde las líneas de tiempo)
    const bs = pv.beats || [];
    for (let i = 1; i < bs.length; i++) if (bs[i][0] > t) return (bs[i][0] - bs[i - 1][0]) / 3 + 0.002;
    return 0.17;
  }

  function gem(x, y, s, color, kind) {
    const r = 22 * devicePixelRatio * s;
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(1, 0.55);
    if (kind === "ring") {
      ctx.strokeStyle = color; ctx.lineWidth = 4 * devicePixelRatio * s;
      ctx.beginPath(); ctx.arc(0, 0, r, 0, Math.PI * 2); ctx.stroke();
    } else if (kind === "lit") {
      ctx.fillStyle = color; ctx.shadowColor = color; ctx.shadowBlur = 25 * s;
      ctx.beginPath(); ctx.arc(0, 0, r * 1.05, 0, Math.PI * 2); ctx.fill();
    } else if (kind === "cym") {
      ctx.fillStyle = color;
      ctx.beginPath(); ctx.ellipse(0, -r * 0.2, r * 1.15, r * 0.6, 0, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 2 * s * devicePixelRatio; ctx.stroke();
    } else {
      ctx.fillStyle = "#111"; ctx.beginPath(); ctx.arc(0, 4 * s, r, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = color; ctx.beginPath(); ctx.arc(0, 0, r * (kind === "hopo" ? 0.78 : 1), 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = kind === "hopo" ? "#fff" : "rgba(255,255,255,.35)";
      ctx.beginPath(); ctx.arc(0, 0, r * (kind === "hopo" ? 0.35 : 0.45), 0, Math.PI * 2); ctx.fill();
      if (kind === "tap") { ctx.strokeStyle = OPEN_COLOR; ctx.lineWidth = 5 * s; ctx.stroke(); }
    }
    ctx.restore();
  }
  function bar(W, hw, p, color, spn, alpha) {
    ctx.globalAlpha = alpha;
    ctx.fillStyle = spn ? SP_COLOR : color;
    const h = 8 * devicePixelRatio * p.s;
    ctx.fillRect(W / 2 - hw * p.s * 0.98, p.y - h / 2, 2 * hw * p.s * 0.98, h);
    ctx.globalAlpha = 1;
  }
  function text(s, x, y, size, color, align = "center") {
    ctx.fillStyle = color; ctx.font = `${size * devicePixelRatio}px Segoe UI, sans-serif`;
    ctx.textAlign = align; ctx.fillText(s, x, y);
  }

  function drawVocals(now, W, H) {
    const span = 4.0 / (parseFloat($("#d-speed").value) || 1.2) * 1.4;
    const x0 = W * 0.18;
    const toX = (t) => x0 + (t - now) / span * (W - x0);
    const vis = notes.filter((n) => n.end > now - span * 0.2 && n.t < now + span);
    const ps = vis.filter((n) => n.pitch != null).map((n) => n.pitch);
    const lo = Math.min(...ps, 55) - 2, hi = Math.max(...ps, 70) + 2;
    const top = H * 0.1, bot = H * 0.7;
    const toY = (p) => bot - (p - lo) / (hi - lo) * (bot - top);
    ctx.fillStyle = "#11141b"; ctx.fillRect(0, top - 10, W, bot - top + 20);
    ctx.strokeStyle = "#ff7a1a"; ctx.lineWidth = 2 * devicePixelRatio;
    ctx.beginPath(); ctx.moveTo(x0, top - 10); ctx.lineTo(x0, bot + 10); ctx.stroke();
    // Letra como en el juego: las sílabas de una palabra van pegadas (sin el "-"), las palabras
    // separadas por un espacio, y ninguna se pisa con la anterior.
    ctx.font = `${15 * devicePixelRatio}px Segoe UI, sans-serif`;
    const space = ctx.measureText(" ").width;
    let penX = -Infinity, prevJoined = false;
    const labels = [];
    for (const n of vis) {
      const xa = toX(n.t), xb = toX(n.end);
      const y = n.pitch == null ? (top + bot) / 2 : toY(n.pitch);
      const active = now >= n.t && now < n.end;
      ctx.fillStyle = n.pitch == null ? "#9aa3b2" : active ? "#ffb36b" : "#2f8cff";
      ctx.fillRect(xa, y - 6 * devicePixelRatio, Math.max(4, xb - xa), 12 * devicePixelRatio);
      if (!n.lyric || n.lyric === "+") continue;
      let s = n.lyric.replace(/[#^$]+$/, "").replace(/^\+/, "");
      const joins = s.endsWith("-") || s.endsWith("=");
      if (joins) s = s.slice(0, -1);
      const x = Math.max(xa, penX + (prevJoined ? 0 : space));
      const w = ctx.measureText(s).width;
      labels.push({ s, x, w, joins, active });
      penX = x + w;
      prevJoined = joins;
    }
    // si una sílaba queda separada de la siguiente de su palabra, lleva guion (ú- ni- co)
    labels.forEach((l, i) => {
      const nx = labels[i + 1];
      const s = l.joins && nx && nx.x - (l.x + l.w) > 1 ? l.s + "-" : l.s;
      text(s, l.x, bot + 34 * devicePixelRatio, 15, l.active ? "#fff" : "#9aa3b2", "left");
    });
    // frase actual completa abajo
    const ph = (pv.vocal_phrases || []).find(([a, b]) => now >= a - 0.5 && now < b) || null;
    if (ph) {
      const words = notes.filter((n) => n.t >= ph[0] && n.t < ph[1] && n.lyric && n.lyric !== "+");
      let line = "";
      for (const w of words) { const s = w.lyric.replace(/[#^]$/, ""); line += s.endsWith("-") ? s.slice(0, -1) : s + " "; }
      text(line.trim(), W / 2, H * 0.92, 24, "#e8eaf0");
    }
  }

  function hud(now) {
    $("#hud-score").textContent = mode === "play" ? score.toLocaleString() : "";
    $("#hud-streak").textContent = mode === "play" && streak >= 4 ? `racha ${streak} · x${multiplier()}` : "";
    const tot = hits + misses;
    $("#hud-acc").textContent = mode === "play" && tot ? `${Math.round(hits / tot * 100)}% (${hits}/${tot})` : (mode === "auto" ? `${notes.length} notas · ${DIFFS[diff] || ""}` : "");
    const sec = (pv.sections || []).filter(([t]) => t <= now + 0.05).pop();
    $("#hud-section").textContent = sec ? sec[1] : "";
  }

  document.addEventListener("DOMContentLoaded", init);
  return { load };
})();
