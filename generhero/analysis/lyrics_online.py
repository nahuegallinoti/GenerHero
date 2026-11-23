"""Letra original de la canción desde LRCLIB (lrclib.net: base abierta, sin clave, con
letras sincronizadas por línea) y alineación palabra por palabra con el audio.

Flujo:
1. `fetch_lyrics(artista, título, duración)` busca la letra (prefiere la versión
   sincronizada .lrc y la de duración más parecida, evitando versiones en vivo).
2. `align_lyrics(líneas, palabras_whisper, eventos_de_voz)` usa la letra ORIGINAL como texto
   y toma los tiempos de: las palabras que Whisper reconoció (alineación por similitud), los
   tiempos de línea del .lrc (corregidos por el desfase entre la versión del .lrc y tu audio)
   y, para lo que falte, las zonas donde realmente hay voz.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import dataclass
from difflib import SequenceMatcher

import numpy as np

from ..model import LyricWord, NoteEvent

log = logging.getLogger(__name__)

LRCLIB = "https://lrclib.net/api"
USER_AGENT = "GenerHero/0.2 (generador de charts para Clone Hero/YARG)"

_JUNK = re.compile(r"\s*[\(\[][^\)\]]*(video|vídeo|oficial|official|lyric|letra|audio|hd|4k|"
                   r"remaster|visualizer|mv|clip)[^\)\]]*[\)\]]", re.I)
_LRC_TIME = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")
_LIVE = re.compile(r"live|en vivo|unplugged|ac[uú]stico|directo|karaoke|instrumental", re.I)


@dataclass
class LyricLine:
    start: float | None  # segundos según el .lrc (None si la letra no está sincronizada)
    text: str


@dataclass
class OnlineLyrics:
    lines: list[LyricLine]
    synced: bool
    source: str  # p.ej. "LRCLIB #1887960 (Cuatro Caminos)"
    plain: str


def clean_title(title: str) -> str:
    t = _JUNK.sub("", title or "")
    t = re.sub(r"\s*[-–|]\s*(video|lyric|letra|audio).*$", "", t, flags=re.I)
    return t.strip()


def parse_lrc(text: str) -> list[LyricLine]:
    """Acepta .lrc ([mm:ss.xx] texto) o texto plano (una línea por frase)."""
    out: list[LyricLine] = []
    for raw in (text or "").splitlines():
        stamps = _LRC_TIME.findall(raw)
        body = _LRC_TIME.sub("", raw).strip()
        if re.match(r"^\[[a-z]+:.*\]$", raw.strip(), re.I):  # [ar:...] [ti:...] metadatos
            continue
        if stamps:
            for m, s in stamps:
                out.append(LyricLine(int(m) * 60 + float(s), body))
        elif body:
            out.append(LyricLine(None, body))
    if any(l.start is not None for l in out):
        out = sorted([l for l in out if l.start is not None], key=lambda l: l.start)
    return out


def lines_to_text(lines: list[LyricLine]) -> str:
    def stamp(s):
        return f"[{int(s // 60):02d}:{s % 60:05.2f}] "
    return "\n".join((stamp(l.start) if l.start is not None else "") + l.text for l in lines)


def _get(path: str, params: dict, timeout: float) -> object | None:
    url = f"{LRCLIB}/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def _score(c: dict, duration: float | None, title: str) -> float:
    s = 0.0
    if c.get("syncedLyrics"):
        s += 3
    elif c.get("plainLyrics"):
        s += 1
    else:
        return -99
    if c.get("instrumental"):
        return -99
    if duration and c.get("duration"):
        d = abs(float(c["duration"]) - duration)
        s += 2 if d <= 4 else 1 if d <= 12 else -1 if d > 30 else 0
    if _LIVE.search(f"{c.get('albumName') or ''} {c.get('trackName') or ''}") and \
            not _LIVE.search(title):
        s -= 2
    if (c.get("trackName") or "").strip().lower() == title.lower():
        s += 0.5
    return s


def fetch_lyrics(artist: str, title: str, duration: float | None = None,
                 timeout: float = 8.0) -> OnlineLyrics | None:
    """Busca la letra en LRCLIB. Devuelve None si no la encuentra (o no hay internet)."""
    title = clean_title(title)
    artist = (artist or "").strip()
    if not title or title.lower() == "unknown":
        return None
    cands: list[dict] = []
    try:
        params = {"track_name": title, "artist_name": artist}
        if duration:
            params["duration"] = int(round(duration))
        got = _get("get", params, timeout)
        if isinstance(got, dict):
            cands.append(got)
        found = _get("search", {"track_name": title, "artist_name": artist}, timeout)
        if isinstance(found, list):
            cands += found
        if not any(c.get("syncedLyrics") or c.get("plainLyrics") for c in cands):
            found = _get("search", {"q": f"{artist} {title}".strip()}, timeout)
            if isinstance(found, list):
                cands += found
    except Exception as e:  # sin internet, timeout, etc.
        log.warning("No se pudo consultar LRCLIB: %s", e)
        return None
    if not cands:
        return None
    best = max(cands, key=lambda c: _score(c, duration, title))
    if _score(best, duration, title) < 0:
        return None
    text = best.get("syncedLyrics") or best.get("plainLyrics") or ""
    lines = [l for l in parse_lrc(text)]
    if not any(l.text for l in lines):
        return None
    synced = bool(best.get("syncedLyrics"))
    album = best.get("albumName") or ""
    if album.strip().lower() in ("null", "none"):
        album = ""
    return OnlineLyrics(lines, synced, f"LRCLIB #{best.get('id')}" + (f" ({album})" if album else ""),
                        best.get("plainLyrics") or "\n".join(l.text for l in lines))


# --------------------------------------------------------------------------------------
# Alineación
# --------------------------------------------------------------------------------------
def _norm(w: str) -> str:
    w = unicodedata.normalize("NFD", w.lower())
    w = "".join(c for c in w if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9']", "", w)


def _sim(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def _align_tokens(ref: list[str], hyp: list[str]) -> list[int | None]:
    """Needleman-Wunsch con similitud difusa: para cada palabra de la letra, el índice de la
    palabra de Whisper que le corresponde (o None)."""
    n, m = len(ref), len(hyp)
    gap = -0.4
    score = np.zeros((n + 1, m + 1))
    score[:, 0] = gap * np.arange(n + 1)
    score[0, :] = gap * np.arange(m + 1)
    move = np.zeros((n + 1, m + 1), dtype=np.int8)  # 0 diag, 1 arriba (ref), 2 izq (hyp)
    sims = {}
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            s = _sim(ref[i - 1], hyp[j - 1])
            sims[(i, j)] = s
            d = score[i - 1, j - 1] + (2 * s if s >= 0.6 else -0.8)
            u = score[i - 1, j] + gap
            l = score[i, j - 1] + gap
            best = max(d, u, l)
            score[i, j] = best
            move[i, j] = 0 if best == d else 1 if best == u else 2
    out: list[int | None] = [None] * n
    i, j = n, m
    while i > 0 and j > 0:
        mv = move[i, j]
        if mv == 0:
            if sims[(i, j)] >= 0.6:
                out[i - 1] = j - 1
            i, j = i - 1, j - 1
        elif mv == 1:
            i -= 1
        else:
            j -= 1
    return out


def _syl_count(word: str) -> int:
    w = _norm(word)
    return max(1, len(re.findall(r"[aeiouy]+", w)))


def _voiced_spans(events: list[NoteEvent], t0: float, t1: float) -> list[tuple[float, float]]:
    spans = sorted((max(t0, e.start), min(t1, e.end)) for e in events if e.end > t0 and e.start < t1)
    merged: list[list[float]] = []
    for a, b in spans:
        if b <= a:
            continue
        if merged and a - merged[-1][1] < 0.12:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def _spread(tokens: list[int], t0: float, t1: float, weights: list[int],
            voiced: list[tuple[float, float]], starts: list, ends: list) -> None:
    """Reparte tokens en [t0, t1) proporcional a sus sílabas, sobre el tiempo con voz."""
    if not tokens or t1 <= t0:
        return
    spans = voiced or [(t0, t1)]
    total = sum(b - a for a, b in spans)
    if total < 0.05:
        spans, total = [(t0, t1)], t1 - t0

    def at(frac: float) -> float:
        x = frac * total
        for a, b in spans:
            if x <= b - a:
                return a + x
            x -= b - a
        return spans[-1][1]

    W = float(sum(weights))
    acc = 0.0
    for k, w in zip(tokens, weights):
        starts[k] = at(acc / W)
        acc += w
        ends[k] = at(acc / W)


def align_lyrics(lines: list[LyricLine], whisper: list[LyricWord],
                 vocal_events: list[NoteEvent] | None = None,
                 duration: float | None = None) -> tuple[list[LyricWord], list[int], dict]:
    """Devuelve (palabras con tiempo, índice de línea de cada palabra, info)."""
    vocal_events = vocal_events or []
    toks: list[str] = []
    line_of: list[int] = []
    for li, l in enumerate(lines):
        for w in l.text.split():
            if _norm(w):
                toks.append(w)
                line_of.append(li)
    info = {"words": len(toks), "matched": 0, "lrc_offset": None}
    if not toks:
        return [], [], info
    ref = [_norm(t) for t in toks]
    hyp = [_norm(w.text) for w in whisper]
    match = _align_tokens(ref, hyp) if hyp else [None] * len(ref)
    starts: list[float | None] = [None] * len(toks)
    ends: list[float | None] = [None] * len(toks)
    for k, j in enumerate(match):
        if j is not None:
            starts[k], ends[k] = whisper[j].start, whisper[j].end
    info["matched"] = sum(1 for j in match if j is not None)

    # Tiempos de línea del .lrc corregidos por el desfase con este audio
    synced = any(l.start is not None for l in lines)
    line_start: list[float | None] = [l.start for l in lines]
    if synced:
        offs = [starts[k] - lines[line_of[k]].start for k in range(len(toks))
                if starts[k] is not None and (k == 0 or line_of[k - 1] != line_of[k])]
        off = float(np.median(offs)) if len(offs) >= 2 else 0.0
        info["lrc_offset"] = round(off, 2)
        line_start = [None if s is None else s + off for s in line_start]
        # Descarta anclas de Whisper absurdas (fuera de su línea)
        for k in range(len(toks)):
            li = line_of[k]
            lo = (line_start[li] or 0) - 0.8
            nxt = next((line_start[x] for x in range(li + 1, len(lines)) if line_start[x] is not None), None)
            hi = (nxt + 0.3) if nxt is not None else float("inf")
            if starts[k] is not None and not (lo <= starts[k] <= hi):
                starts[k] = ends[k] = None
    # anclas monótonas: se descartan las que retroceden
    last = -1.0
    for k in range(len(toks)):
        if starts[k] is not None:
            if starts[k] < last:
                starts[k] = ends[k] = None
            else:
                last = starts[k]

    # Completar los huecos entre anclas (dentro de cada línea, y usando la voz real)
    end_all = duration or max([e.end for e in vocal_events] + [w.end for w in whisper] + [0]) + 1
    k = 0
    n = len(toks)
    while k < n:
        if starts[k] is not None:
            k += 1
            continue
        j = k
        while j < n and starts[j] is None and line_of[j] == line_of[k]:
            j += 1
        li = line_of[k]
        # límites del hueco
        prev_end = ends[k - 1] if k > 0 and ends[k - 1] is not None and line_of[k - 1] == li else None
        t0 = prev_end if prev_end is not None else (line_start[li] if line_start[li] is not None
                                                     else (ends[k - 1] if k > 0 and ends[k - 1] else 0.0))
        if j < n and starts[j] is not None and line_of[j] == li:
            t1 = starts[j]
        else:
            nxt_line = next((line_start[x] for x in range(li + 1, len(lines))
                             if line_start[x] is not None), None)
            nxt_word = next((starts[x] for x in range(j, n) if starts[x] is not None), None)
            cands = [c for c in (nxt_line, nxt_word) if c is not None and c > t0]
            t1 = min(cands) if cands else end_all
            # una línea no dura más de lo razonable para sus sílabas
            syl = sum(_syl_count(toks[x]) for x in range(k, j))
            t1 = min(t1, t0 + 0.45 * syl + 0.6)
        syl_gap = sum(_syl_count(toks[x]) for x in range(k, j))
        if t1 - t0 < 0.12 * syl_gap:
            # el hueco no alcanza (la línea del .lrc empieza tarde): las palabras van justo
            # antes de la siguiente ancla
            before = max((ends[x] for x in range(k) if ends[x] is not None), default=0.0)
            t0 = max(before, t1 - 0.3 * syl_gap)
        voiced = _voiced_spans(vocal_events, t0, t1)
        _spread(list(range(k, j)), t0, t1, [_syl_count(toks[x]) for x in range(k, j)], voiced,
                starts, ends)
        k = j
    # Primera palabra de una línea separada del resto por un silencio largo: Whisper la
    # pegó al final de la frase anterior. Se acerca a la palabra siguiente.
    for k in range(n - 1):
        first = k == 0 or line_of[k - 1] != line_of[k]
        if first and line_of[k + 1] == line_of[k] and starts[k] is not None and                 starts[k + 1] is not None and starts[k + 1] - (ends[k] or starts[k]) > 0.8:
            dur = min((ends[k] or starts[k] + 0.3) - starts[k], 0.3 * _syl_count(toks[k]) + 0.15)
            starts[k] = starts[k + 1] - dur - 0.03
            ends[k] = starts[k] + dur
    words: list[LyricWord] = []
    prev = -1.0
    for k in range(n):
        s = max(float(starts[k] or 0.0), prev + 0.02)
        e = float(ends[k] or s + 0.25)
        # Whisper suele empezar las palabras en el silencio previo y estirarlas: se ajustan
        # a donde realmente hay voz dentro de la palabra
        vs = _voiced_spans(vocal_events, s, e)
        if vs:
            if vs[0][0] - s > 0.06:
                s = vs[0][0]
            if e - vs[-1][1] > 0.15:
                e = vs[-1][1]
        nxt = starts[k + 1] if k + 1 < n and starts[k + 1] is not None else None
        if nxt is not None:
            e = min(e, max(s + 0.08, nxt - 0.02))
        e = max(e, s + 0.08)
        words.append(LyricWord(s, e, toks[k]))
        prev = s
    return words, line_of, info
