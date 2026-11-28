"""Charter de voz: notas con altura, frases (líneas de letra) y letras por sílaba.

Convenciones RB/CH: una nota por sílaba; las sílabas de una misma palabra terminan en "-"
excepto la última; notas extra de un melisma llevan "+"; partes habladas llevan "#".
"""
from __future__ import annotations

import re
import unicodedata

from ..model import LyricWord, NoteEvent, Phrase, TempoMap, VocalNote, VocalTrack
from .metric import Metric

_TAG = re.compile(r"[\[\]{}<>]")
_VOWELS = set("aeiouyáéíóúàèìòùäëïöüâêîôû")
_ONSETS_COMMON = {"bl", "br", "cl", "cr", "dr", "fl", "fr", "gl", "gr", "pl", "pr", "tr", "ch",
                  "qu", "gu"}
_ONSETS = {
    "es": _ONSETS_COMMON | {"ll", "rr"},
    "en": _ONSETS_COMMON | {"th", "sh", "ph", "wh", "kn", "wr", "sc", "sk", "sp", "st"},
}
_ES_HINTS = {"que", "de", "el", "la", "y", "en", "no", "me", "te", "lo", "mi", "tu", "es", "por",
             "con", "los", "las", "una", "pero", "como", "yo", "se"}


def guess_language(words: list[str]) -> str:
    text = " ".join(words).lower()
    if any(c in text for c in "ñáéíóú¿¡"):
        return "es"
    toks = text.split()
    es = sum(1 for t in toks if t in _ES_HINTS)
    return "es" if toks and es / len(toks) > 0.12 else "en"


def syllabify(word: str, lang: str = "es") -> list[str]:
    """Separación en sílabas heurística (español/inglés), suficiente para karaoke."""
    onsets = _ONSETS.get(lang, _ONSETS["es"])
    if len(word) <= 2:
        return [word]
    low = word.lower()
    groups = []  # índices (inicio, fin) de grupos vocálicos
    i = 0
    while i < len(low):
        if low[i] in _VOWELS:
            j = i
            while j < len(low) and low[j] in _VOWELS:
                j += 1
            groups.append((i, j))
            i = j
        else:
            i += 1
    # 'e' muda final en inglés
    if lang == "en" and len(groups) > 1 and low.endswith("e") and groups[-1] == (len(low) - 1, len(low)) \
            and low[-2] not in _VOWELS and low[-2] != "l":
        groups.pop()
    if len(groups) <= 1:
        return [word]
    cuts = []
    for (s1, e1), (s2, _) in zip(groups, groups[1:]):
        cons = low[e1:s2]
        if len(cons) <= 1:
            cuts.append(e1)
        elif len(cons) == 2:
            cuts.append(e1 if cons in onsets else e1 + 1)
        else:
            cuts.append(s2 - 2 if cons[-2:] in onsets else s2 - 1)
    parts, last = [], 0
    for c in cuts:
        if c > last:
            parts.append(word[last:c])
            last = c
    parts.append(word[last:])
    return [p for p in parts if p]


def _clean_word(w: str) -> str:
    w = _TAG.sub("", unicodedata.normalize("NFC", w.strip()))
    return w.replace("-", "=").replace("+", "").replace("#", "").replace("^", "")


def words_to_syllables(words: list[str], lang: str | None = None) -> list[str]:
    lang = lang or guess_language(words)
    out = []
    for w in words:
        w = _clean_word(w)
        if not w:
            continue
        syl = syllabify(w, lang)
        for k, s in enumerate(syl):
            out.append(s + ("-" if k < len(syl) - 1 else ""))
    return out


# --------------------------------------------------------------------------------------
def chart_vocals(events: list[NoteEvent], tm: TempoMap, metric: Metric, prof: dict,
                 words: list[LyricWord] | None = None,
                 lyrics_text: str | None = None) -> VocalTrack:
    res = metric.res
    step = res // 8  # grilla de fusa para voz
    events = sorted([e for e in events if e.end - e.start >= prof.get("min_note_sec", 0.08)],
                    key=lambda e: e.start)
    notes: list[VocalNote] = []
    for e in events:
        t0 = int(round(tm.sec_to_tick(e.start) / step)) * step
        t1 = int(round(tm.sec_to_tick(e.end) / step)) * step
        if t1 - t0 < step:
            t1 = t0 + step
        pitch = e.pitch
        while pitch < 36:
            pitch += 12
        while pitch > 84:
            pitch -= 12
        if notes and t0 < notes[-1].tick + notes[-1].length:
            # sin solapamientos: recortar la anterior
            prev = notes[-1]
            if t0 <= prev.tick:
                continue
            prev.length = t0 - prev.tick
        notes.append(VocalNote(t0, t1 - t0, pitch if e.label != "talky" else None))
    vt = VocalTrack("PART VOCALS", notes)
    if not notes:
        return vt
    vt.phrases = _phrases(notes, tm, metric, prof)
    if lyrics_text and lyrics_text.strip():
        _lyrics_from_text(vt, lyrics_text)
    elif words:
        _lyrics_from_words(vt, words, tm)
    else:
        for n in vt.notes:
            n.lyric = "ah"
    return vt


def _phrases(notes: list[VocalNote], tm: TempoMap, metric: Metric, prof: dict) -> list[Phrase]:
    res = metric.res
    max_len = prof.get("max_phrase_beats", 16) * res
    gap_sec = prof.get("phrase_gap_sec", 0.45)
    groups: list[list[VocalNote]] = [[notes[0]]]
    for a, b in zip(notes, notes[1:]):
        gap = tm.tick_to_sec(b.tick) - tm.tick_to_sec(a.tick + a.length)
        cur = groups[-1]
        if gap >= gap_sec or (b.tick + b.length - cur[0].tick > max_len and gap > 0.12):
            groups.append([b])
        else:
            cur.append(b)
    phrases = []
    for i, g in enumerate(groups):
        start = g[0].tick
        end = g[-1].tick + g[-1].length + res // 8
        if i + 1 < len(groups):
            end = min(end, groups[i + 1][0].tick - 1)
        phrases.append(Phrase(start, max(1, end - start)))
    return phrases


def _notes_in(vt: VocalTrack, p: Phrase) -> list[VocalNote]:
    return [n for n in vt.notes if p.tick <= n.tick < p.end]


def _assign_proportional(notes: list[VocalNote], syllables: list[str]) -> None:
    """Reparte sílabas sobre notas: sobran notas => '+', sobran sílabas => se juntan."""
    if not notes:
        return
    if not syllables:
        for n in notes:
            n.lyric = "+"
        return
    N, S = len(notes), len(syllables)
    if S >= N:
        for i, n in enumerate(notes):
            a, b = i * S // N, (i + 1) * S // N
            chunk = syllables[a:b]
            text = "".join(s[:-1] if s.endswith("-") else s + " " for s in chunk[:-1]) + chunk[-1]
            n.lyric = text.strip()
    else:
        idx = [round(k * (N - 1) / max(1, S - 1)) if S > 1 else 0 for k in range(S)]
        # asegurar índices crecientes y únicos
        used = []
        for k, ix in enumerate(idx):
            ix = max(ix, used[-1] + 1 if used else 0)
            ix = min(ix, N - (S - k))
            used.append(ix)
        for n in notes:
            n.lyric = "+"
        for s, ix in zip(syllables, used):
            notes[ix].lyric = s
        # la primera nota de un bloque no puede ser "+"
        if notes[0].lyric == "+":
            notes[0].lyric = syllables[0]


def _lyrics_from_text(vt: VocalTrack, text: str) -> None:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    lang = guess_language(" ".join(lines).split())
    if len(lines) and abs(len(lines) - len(vt.phrases)) <= max(1, 0.25 * len(vt.phrases)):
        # una línea por frase (las que sobren se juntan con la última)
        for i, p in enumerate(vt.phrases):
            if i < len(lines):
                line = lines[i] if i < len(vt.phrases) - 1 else " ".join(lines[i:])
            else:
                line = ""
            _assign_proportional(_notes_in(vt, p), words_to_syllables(line.split(), lang))
    else:
        syl = words_to_syllables(" ".join(lines).split(), lang)
        _assign_proportional(vt.notes, syl)


def _lyrics_from_words(vt: VocalTrack, words: list[LyricWord], tm: TempoMap) -> None:
    """Asigna palabras con timestamps (Whisper) a las notas."""
    note_secs = [(tm.tick_to_sec(n.tick), tm.tick_to_sec(n.tick + n.length)) for n in vt.notes]
    owner: list[int | None] = []
    wi = 0
    for (s, e) in note_secs:
        best, best_ov = None, 0.0
        for k in range(max(0, wi - 2), min(len(words), wi + 6)):
            w = words[k]
            ov = min(e, w.end + 0.05) - max(s, w.start - 0.05)
            if ov > best_ov:
                best, best_ov = k, ov
        owner.append(best)
        if best is not None:
            wi = best
    by_word: dict[int, list[int]] = {}
    for i, o in enumerate(owner):
        if o is not None:
            by_word.setdefault(o, []).append(i)
    for n in vt.notes:
        n.lyric = ""
    lang = guess_language([w.text for w in words])
    for k, idxs in by_word.items():
        syl = words_to_syllables([words[k].text], lang)
        if not syl:
            continue
        _assign_proportional([vt.notes[i] for i in idxs], syl)
    # notas sin palabra: melisma de la anterior o vocal genérica
    for i, n in enumerate(vt.notes):
        if not n.lyric:
            prev = vt.notes[i - 1] if i else None
            if prev is not None and n.tick - (prev.tick + prev.length) <= tm.res // 4:
                n.lyric = "+"
            else:
                n.lyric = "ah"
    # una frase nunca empieza con "+"
    for p in vt.phrases:
        ns = _notes_in(vt, p)
        if ns and ns[0].lyric == "+":
            ns[0].lyric = "ah"

# --------------------------------------------------------------------------------------
# Voz a partir de la letra alineada (palabra por palabra)
# --------------------------------------------------------------------------------------
def _overlaps(events: list[NoteEvent], a: float, b: float) -> list[tuple[NoteEvent, float]]:
    out = []
    for e in events:
        ov = min(b, e.end) - max(a, e.start)
        if ov > 0:
            out.append((e, ov))
    return out


PITCH_SNAP_SEC = 0.15  # tolerancia de alineación letra/voz para tomar una altura vecina


def _fit_pitch(p: int) -> int:
    while p < 36:
        p += 12
    while p > 84:
        p -= 12
    return p


def _split_word(w: LyricWord, n_syl: int, events: list[NoteEvent]) -> list[tuple[float, float]]:
    """Reparte la palabra en sílabas: los cortes van donde empieza una nota cantada nueva
    (cambio de altura / ataque) si las hay; si no, proporcional."""
    if n_syl <= 1:
        return [(w.start, w.end)]
    dur = w.end - w.start
    ideal = [w.start + dur * k / n_syl for k in range(1, n_syl)]
    cands = sorted(e.start for e in events if w.start + 0.05 < e.start < w.end - 0.05)
    cuts: list[float] = []
    for t in ideal:
        near = [c for c in cands if abs(c - t) <= max(0.12, dur / n_syl / 2)
                and (not cuts or c > cuts[-1] + 0.04)]
        cuts.append(min(near, key=lambda c: abs(c - t)) if near else max(t, (cuts[-1] + 0.04) if cuts else t))
    bounds = [w.start] + cuts + [w.end]
    return [(bounds[i], bounds[i + 1]) for i in range(n_syl)]


def chart_vocals_aligned(events: list[NoteEvent], words: list[LyricWord], line_of: list[int],
                         tm: TempoMap, metric: Metric, prof: dict, lang: str | None = None) -> VocalTrack:
    """Una nota por sílaba de la letra original, con la altura cantada (pYIN). Si dentro de
    una sílaba la voz cambia de nota y la sostiene, se agregan notas '+' (melisma), como en
    los charts de Rock Band. Una frase por línea de la letra."""
    res = metric.res
    step = res // 8
    lang = lang or guess_language([w.text for w in words])
    events = sorted(events, key=lambda e: e.start)
    raw: list[tuple[float, float, int | None, str, int]] = []  # (ini, fin, altura, texto, línea)
    last_pitch: int | None = None
    for w, li in zip(words, line_of):
        syls = words_to_syllables([w.text], lang) or [w.text]
        for (a, b), syl in zip(_split_word(w, len(syls), events), syls):
            ovs = _overlaps(events, a, b)
            segs = [(e, ov) for e, ov in ovs if ov >= 0.12]
            if len(segs) >= 2 and len({e.pitch for e, _ in segs}) >= 2:
                # melisma: la sílaba en la primera nota, '+' en las siguientes
                parts = []
                for e, _ in segs:
                    s0, s1 = max(a, e.start), min(b, e.end)
                    if parts and _fit_pitch(e.pitch) == parts[-1][2]:
                        parts[-1] = (parts[-1][0], s1, parts[-1][2])
                    else:
                        parts.append((s0, s1, _fit_pitch(e.pitch)))
                parts[0] = (a, parts[0][1], parts[0][2])
                for k, (s0, s1, p) in enumerate(parts):
                    raw.append((s0, s1, p, syl if k == 0 else "+", li))
                last_pitch = parts[-1][2]
                continue
            if ovs:
                tot: dict[int, float] = {}
                for e, ov in ovs:
                    tot[e.pitch] = tot.get(e.pitch, 0) + ov
                pitch = _fit_pitch(max(tot, key=tot.get))
            else:
                # Sin voz detectada en la sílaba: sólo se toma la altura de una nota cantada
                # que empiece/termine a <= PITCH_SNAP_SEC (desfase de alineación). Si no hay,
                # la sílaba queda hablada ("#", sin altura) en vez de inventar una altura que
                # no se oye (antes se heredaba de hasta 1 s o de la nota anterior).
                near = min(events, key=lambda e: min(abs(e.start - a), abs(e.end - a)), default=None)
                if near is not None and min(abs(near.start - a), abs(near.end - a)) <= PITCH_SNAP_SEC:
                    pitch = _fit_pitch(near.pitch)
                else:
                    pitch = None
            last_pitch = pitch if pitch is not None else last_pitch
            raw.append((a, b, pitch, syl, li))

    notes: list[VocalNote] = []
    lines: list[int] = []
    for a, b, p, syl, li in raw:
        t0 = int(round(tm.sec_to_tick(a) / step)) * step
        t1 = int(round(tm.sec_to_tick(b) / step)) * step
        if notes and t0 <= notes[-1].tick:
            t0 = notes[-1].tick + step
        t1 = max(t1, t0 + step)
        if notes and notes[-1].tick + notes[-1].length > t0:
            notes[-1].length = max(step // 2, t0 - notes[-1].tick)
        lyric = syl
        notes.append(VocalNote(t0, t1 - t0, p, lyric if p is not None else lyric + "#"))
        lines.append(li)
    vt = VocalTrack("PART VOCALS", notes)
    if not notes:
        return vt
    # frases = líneas de la letra (si una línea es muy larga, se parte en un silencio)
    max_len = prof.get("max_phrase_beats", 16) * res * 2
    groups: list[list[int]] = []
    for i, li in enumerate(lines):
        new = not groups or lines[groups[-1][-1]] != li
        if not new:
            cur = groups[-1]
            prev = notes[cur[-1]]
            gap = tm.tick_to_sec(notes[i].tick) - tm.tick_to_sec(prev.tick + prev.length)
            if notes[i].tick + notes[i].length - notes[cur[0]].tick > max_len and gap > 0.25:
                new = True
        if new:
            groups.append([i])
        else:
            groups[-1].append(i)
    phrases = []
    for gi, g in enumerate(groups):
        start = notes[g[0]].tick
        end = notes[g[-1]].tick + notes[g[-1]].length + res // 8
        if gi + 1 < len(groups):
            end = min(end, notes[groups[gi + 1][0]].tick - 1)
        phrases.append(Phrase(start, max(1, end - start)))
        if notes[g[0]].lyric.startswith("+"):
            notes[g[0]].lyric = notes[g[0]].lyric[1:] or "ah"
    vt.phrases = phrases
    return vt
