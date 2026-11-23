"use strict";
/* Lectura de charts en el navegador (sin servidor): notes.mid y notes.chart -> preview JSON
   con el mismo formato que genera el backend (pipeline.chart_to_preview). */
const ChartIO = (() => {
  const MID_TRACKS = { "PART GUITAR": "guitar", "T1 GEMS": "guitar", "PART BASS": "bass", "PART RHYTHM": "rhythm",
    "PART KEYS": "keys", "PART DRUMS": "drums", "PART DRUM": "drums" };
  const DIFF_BASE = { easy: 60, medium: 72, hard: 84, expert: 96 };
  const CHART_INST = { Single: "guitar", DoubleBass: "bass", SingleBass: "bass", DoubleRhythm: "rhythm", Keyboard: "keys", Drums: "drums" };
  const CHART_DIFF = { Expert: "expert", Hard: "hard", Medium: "medium", Easy: "easy" };
  const OPEN = 7;
  // Texto de MIDI: Rock Band / Clone Hero usan Latin-1 (Windows-1252) para acentos; algunos
  // editores escriben UTF-8. Se intenta UTF-8 estricto y si no es válido, Windows-1252.
  const utf8 = new TextDecoder("utf-8", { fatal: true });
  const cp1252 = new TextDecoder("windows-1252");
  const dec = { decode: (b) => { try { return utf8.decode(b); } catch (e) { return cp1252.decode(b); } } };

  // ------------------------------------------------------------------ tempo map
  class TempoMap {
    constructor(res, tempos, sigs) {
      this.res = res;
      tempos = [...(tempos || [])].sort((a, b) => a.tick - b.tick);
      if (!tempos.length || tempos[0].tick !== 0) tempos.unshift({ tick: 0, us: tempos.length ? tempos[0].us : 500000 });
      this.tempos = tempos;
      this.secs = [0];
      for (let i = 1; i < tempos.length; i++)
        this.secs.push(this.secs[i - 1] + (tempos[i].tick - tempos[i - 1].tick) / res * tempos[i - 1].us / 1e6);
      sigs = [...(sigs || [])].sort((a, b) => a.tick - b.tick);
      if (!sigs.length || sigs[0].tick !== 0) sigs.unshift({ tick: 0, num: 4, den: 4 });
      this.sigs = sigs;
    }
    sec(tick) {
      let lo = 0, hi = this.tempos.length - 1;
      while (lo < hi) { const m = (lo + hi + 1) >> 1; if (this.tempos[m].tick <= tick) lo = m; else hi = m - 1; }
      const t = this.tempos[lo];
      return this.secs[lo] + (tick - t.tick) / this.res * t.us / 1e6;
    }
    beats(endTick) {
      const out = [];
      for (let i = 0; i < this.sigs.length; i++) {
        const s = this.sigs[i], next = i + 1 < this.sigs.length ? this.sigs[i + 1].tick : endTick + 1;
        const bl = this.res * 4 / s.den, ml = bl * s.num;
        for (let t = s.tick; t < next && t <= endTick; t += bl) out.push([this.sec(t), (t - s.tick) % ml === 0 ? 1 : 0]);
      }
      return out;
    }
  }

  // ------------------------------------------------------------------ MIDI (SMF)
  function parseMidi(buf) {
    const dv = new DataView(buf);
    let p = 0;
    const u8 = () => dv.getUint8(p++);
    const u16 = () => { const v = dv.getUint16(p); p += 2; return v; };
    const u32 = () => { const v = dv.getUint32(p); p += 4; return v; };
    const id = () => { let s = ""; for (let i = 0; i < 4; i++) s += String.fromCharCode(dv.getUint8(p + i)); p += 4; return s; };
    const vlq = () => { let v = 0, b; do { b = u8(); v = v * 128 + (b & 0x7f); } while (b & 0x80); return v; };
    if (id() !== "MThd") throw new Error("No es un archivo MIDI");
    const hl = u32(); u16(); const ntr = u16(); const div = u16(); p = 8 + hl;
    if (div & 0x8000) throw new Error("MIDI con división SMPTE no soportado");
    const tracks = [];
    for (let k = 0; k < ntr && p < buf.byteLength; k++) {
      const tid = id(), len = u32(), end = p + len;
      if (tid !== "MTrk") { p = end; continue; }
      let tick = 0, status = 0, name = null;
      const events = [];
      while (p < end) {
        tick += vlq();
        const b = dv.getUint8(p);
        if (b === 0xff) {
          p++;
          const type = u8(), l = vlq(), bytes = new Uint8Array(buf, p, l); p += l;
          if (type === 0x03 && name === null) name = dec.decode(bytes).trim();
          else if (type >= 0x01 && type <= 0x0f) events.push({ tick, kind: "text", meta: type, text: dec.decode(bytes) });
          else if (type === 0x51) events.push({ tick, kind: "tempo", us: (bytes[0] << 16) | (bytes[1] << 8) | bytes[2] });
          else if (type === 0x58) events.push({ tick, kind: "ts", num: bytes[0], den: 2 ** bytes[1] });
          status = 0;
        } else if (b === 0xf0 || b === 0xf7) {
          p++;
          const l = vlq(); events.push({ tick, kind: "sysex", data: new Uint8Array(buf, p, l) }); p += l;
          status = 0;
        } else {
          if (b & 0x80) { status = b; p++; }
          const hi = status & 0xf0;
          if (hi === 0x90 || hi === 0x80) {
            const note = u8(), vel = u8();
            events.push({ tick, kind: hi === 0x90 && vel > 0 ? "on" : "off", note, vel });
          } else if (hi === 0xc0 || hi === 0xd0) u8();
          else { u8(); u8(); }
        }
      }
      p = end;
      tracks.push({ name: name || "", events });
    }
    return { div, tracks };
  }

  function spans(events) {
    const open = new Map(), out = [];
    for (const e of events) {
      if (e.kind === "on") { if (!open.has(e.note)) open.set(e.note, []); open.get(e.note).push(e); }
      else if (e.kind === "off") { const q = open.get(e.note); if (q && q.length) { const s = q.shift(); out.push({ s: s.tick, e: e.tick, n: e.note, v: s.vel }); } }
    }
    return out.sort((a, b) => a.s - b.s || a.n - b.n);
  }
  const phrasesOf = (sp, note) => sp.filter((x) => x.n === note).map((x) => [x.s, Math.max(x.e, x.s + 1)]);
  const inAny = (t, ph) => ph.some(([a, b]) => t >= a && t < b);

  function naturalHopo(notes, thr) {
    let prev = null;
    return notes.map((n) => {
      let h = false;
      if (prev && n.lanes.length === 1) { const g = n.tick - prev.tick; h = g > 0 && g <= thr && !prev.lanes.includes(n.lanes[0]); }
      prev = n; return h;
    });
  }

  function readMid(buf) {
    const { div: res, tracks } = parseMidi(buf);
    const tempos = [], sigs = [];
    for (const tr of tracks) for (const e of tr.events) {
      if (e.kind === "tempo") tempos.push({ tick: e.tick, us: e.us });
      else if (e.kind === "ts") sigs.push({ tick: e.tick, num: e.num, den: e.den });
    }
    const chart = { res, tm: new TempoMap(res, tempos, sigs), tracks: {}, vocals: null, sections: [], end: 0 };
    for (const tr of tracks) {
      const sp = spans(tr.events);
      for (const x of sp) chart.end = Math.max(chart.end, x.e);
      const inst = MID_TRACKS[tr.name];
      const texts = tr.events.filter((e) => e.kind === "text");
      if (inst) {
        const t = { notes: {}, sp: phrasesOf(sp, 116) };
        if (inst === "drums") {
          const toms = { 2: phrasesOf(sp, 110), 3: phrasesOf(sp, 111), 4: phrasesOf(sp, 112) };
          for (const [d, base] of Object.entries(DIFF_BASE)) {
            const ns = [];
            for (const x of sp) {
              const pad = x.n - base;
              if (pad >= 0 && pad <= 4) ns.push({ tick: x.s, pad, cym: pad >= 2 && !inAny(x.s, toms[pad]), dk: false });
              else if (d === "expert" && x.n === 95) ns.push({ tick: x.s, pad: 0, cym: false, dk: true });
            }
            if (ns.length) t.notes[d] = ns;
          }
        } else {
          const enhanced = texts.some((e) => e.text.includes("ENHANCED_OPENS"));
          const taps = phrasesOf(sp, 104);
          let tapStart = null;
          for (const e of tr.events) if (e.kind === "sysex" && e.data.length >= 7 && e.data[0] === 0x50 && e.data[1] === 0x53 && e.data[5] === 4) {
            if (e.data[6] === 1) tapStart = e.tick; else if (tapStart !== null) { taps.push([tapStart, Math.max(e.tick, tapStart + 1)]); tapStart = null; }
          }
          for (const [d, base] of Object.entries(DIFF_BASE)) {
            const fh = phrasesOf(sp, base + 5), fs = phrasesOf(sp, base + 6);
            const by = new Map();
            for (const x of sp) {
              let lane = x.n - base;
              if (lane === -1 && enhanced) lane = OPEN; else if (lane < 0 || lane > 4) continue;
              if (!by.has(x.s)) by.set(x.s, []);
              by.get(x.s).push([lane, x.e - x.s]);
            }
            const ns = [...by.keys()].sort((a, b) => a - b).map((tick) => {
              let lanes = [...new Set(by.get(tick).map((l) => l[0]))].sort((a, b) => a - b);
              if (lanes.length > 1) lanes = lanes.filter((l) => l !== OPEN);
              const len = Math.max(...by.get(tick).map((l) => l[1]));
              let flag = "natural";
              if (inAny(tick, taps)) flag = "tap"; else if (inAny(tick, fh)) flag = "hopo"; else if (inAny(tick, fs)) flag = "strum";
              return { tick, lanes, len: len > res / 3 ? len : 0, flag };
            });
            if (ns.length) t.notes[d] = ns;
          }
        }
        chart.tracks[inst] = t;
      } else if (/^(PART )?VOCALS$|^(PART )?HARM1$/.test(tr.name) && !chart.vocals) {
        const lyr = new Map();
        for (const e of texts) if (!e.text.startsWith("[")) lyr.set(e.tick, e.text);
        const notes = sp.filter((x) => x.n >= 36 && x.n <= 84).map((x) => {
          const text = lyr.get(x.s) || "";
          return { tick: x.s, len: x.e - x.s, pitch: /[#^]$/.test(text) ? null : x.n, lyric: text };
        });
        chart.vocals = { notes, phrases: phrasesOf(sp, 105).length ? phrasesOf(sp, 105) : phrasesOf(sp, 106) };
      } else if (tr.name === "EVENTS") {
        for (const e of texts) {
          const m = e.text.trim().match(/^\[?(?:section|prc)[ _](.+?)\]?$/);
          if (m) chart.sections.push([e.tick, m[1].replace(/_/g, " ")]);
          else if (e.text.replace(/[[\]]/g, "") === "end") chart.end = Math.max(chart.end, e.tick);
        }
      }
    }
    return chart;
  }

  // ------------------------------------------------------------------ .chart
  function readChart(text) {
    const secs = {};
    let cur = null;
    for (let line of text.split(/\r?\n/)) {
      line = line.trim().replace(/^﻿/, "");
      const m = line.match(/^\[(.+)\]$/);
      if (m) { cur = m[1]; secs[cur] = []; } else if (cur && line && line !== "{" && line !== "}") secs[cur].push(line);
    }
    const row = (l) => { const m = l.match(/^(\d+)\s*=\s*(\w+)\s+(.*)$/); return m ? [parseInt(m[1], 10), m[2], m[3]] : null; };
    let res = 192;
    for (const l of secs.Song || []) { const m = l.match(/^Resolution\s*=\s*"?(\d+)/); if (m) res = parseInt(m[1], 10); }
    const tempos = [], sigs = [];
    for (const l of secs.SyncTrack || []) {
      const r = row(l); if (!r) continue;
      const a = r[2].split(/\s+/);
      if (r[1] === "B") tempos.push({ tick: r[0], us: Math.round(60e9 / parseInt(a[0], 10)) });
      else if (r[1] === "TS") sigs.push({ tick: r[0], num: parseInt(a[0], 10), den: a[1] ? 2 ** parseInt(a[1], 10) : 4 });
    }
    const chart = { res, tm: new TempoMap(res, tempos, sigs), tracks: {}, vocals: null, sections: [], end: 0 };
    const vnotes = [], vphr = [];
    let ps = null;
    for (const l of secs.Events || []) {
      const r = row(l); if (!r) continue;
      const t = r[2].replace(/^"|"$/g, "");
      chart.end = Math.max(chart.end, r[0]);
      if (t.startsWith("section ")) chart.sections.push([r[0], t.slice(8)]);
      else if (t.startsWith("prc_")) chart.sections.push([r[0], t.slice(4).replace(/_/g, " ")]);
      else if (t.startsWith("lyric ")) vnotes.push({ tick: r[0], len: res / 4, pitch: 60, lyric: t.slice(6) });
      else if (t === "phrase_start") ps = r[0];
      else if (t === "phrase_end" && ps !== null) { vphr.push([ps, r[0]]); ps = null; }
    }
    if (vnotes.length) chart.vocals = { notes: vnotes, phrases: vphr };
    const thr = Math.floor(65 / 192 * res);
    for (const [name, rows] of Object.entries(secs)) {
      const dk = Object.keys(CHART_DIFF).find((k) => name.startsWith(k));
      if (!dk) continue;
      const inst = CHART_INST[name.slice(dk.length)];
      if (!inst) continue;
      const diff = CHART_DIFF[dk];
      const t = chart.tracks[inst] || (chart.tracks[inst] = { notes: {}, sp: [] });
      const by = new Map(), sp = [];
      for (const l of rows) {
        const r = row(l); if (!r) continue;
        const a = r[2].split(/\s+/).map((x) => parseInt(x, 10));
        chart.end = Math.max(chart.end, r[0] + (a[1] || 0));
        if (r[1] === "N") { if (!by.has(r[0])) by.set(r[0], []); by.get(r[0]).push([a[0], a[1] || 0]); }
        else if (r[1] === "S" && a[0] === 2) sp.push([r[0], r[0] + a[1]]);
      }
      if (!t.sp.length) t.sp = sp;
      const ticks = [...by.keys()].sort((a, b) => a - b);
      if (inst === "drums") {
        const ns = [];
        for (const tick of ticks) {
          const types = new Set(by.get(tick).map((x) => x[0]));
          for (const ty of [...types].sort((a, b) => a - b)) {
            if (ty >= 0 && ty <= 4) ns.push({ tick, pad: ty, cym: ty >= 2 && types.has(64 + ty), dk: false });
            else if (ty === 32) ns.push({ tick, pad: 0, cym: false, dk: true });
          }
        }
        t.notes[diff] = ns;
      } else {
        const ns = [], forced = [], tap = [];
        for (const tick of ticks) {
          const items = by.get(tick).filter((x) => x[0] <= 4 || x[0] === 7);
          if (!items.length) continue;
          const types = new Set(by.get(tick).map((x) => x[0]));
          ns.push({ tick, lanes: [...new Set(items.map((x) => x[0]))].sort((a, b) => a - b), len: Math.max(...items.map((x) => x[1])), flag: "natural" });
          forced.push(types.has(5)); tap.push(types.has(6));
        }
        const nat = naturalHopo(ns, thr);
        ns.forEach((n, i) => { if (tap[i]) n.flag = "tap"; else if (forced[i]) n.flag = nat[i] ? "strum" : "hopo"; });
        t.notes[diff] = ns;
      }
    }
    return chart;
  }

  // ------------------------------------------------------------------ preview
  function toPreview(chart) {
    const tm = chart.tm, s = (t) => Math.round(tm.sec(t) * 1e4) / 1e4;
    const out = { tracks: {}, star_power: {}, vocals: [], vocal_phrases: [], sections: [], beats: [] };
    for (const [inst, t] of Object.entries(chart.tracks)) {
      out.tracks[inst] = {};
      for (const [d, ns] of Object.entries(t.notes)) {
        out.tracks[inst][d] = inst === "drums"
          ? ns.map((n) => [s(n.tick), n.pad, n.cym ? 1 : 0, n.dk ? 1 : 0])
          : ns.map((n) => [s(n.tick), n.lanes, n.len ? s(n.tick + n.len) - s(n.tick) : 0, n.flag]);
      }
      out.star_power[inst] = t.sp.map(([a, b]) => [s(a), s(b)]);
    }
    if (chart.vocals) {
      out.vocals = chart.vocals.notes.map((n) => [s(n.tick), s(n.tick + n.len), n.pitch, n.lyric]);
      out.vocal_phrases = chart.vocals.phrases.map(([a, b]) => [s(a), s(b)]);
    }
    out.sections = chart.sections.map(([t, n]) => [s(t), n]);
    out.beats = tm.beats(chart.end);
    return out;
  }

  async function previewFromFile(file) {
    const name = file.name.toLowerCase();
    if (name.endsWith(".chart")) return toPreview(readChart(await file.text()));
    return toPreview(readMid(await file.arrayBuffer()));
  }

  return { parseMidi, readMid, readChart, toPreview, previewFromFile, TempoMap };
})();
