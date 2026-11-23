# PROMPT — GenerHero: generador automático de charts para Clone Hero / YARG / Rock Band

> Prompt de trabajo para un agente de programación (Claude). Describe QUÉ construir, CÓMO
> deben verse los charts para parecer hechos por la comunidad, y los formatos exactos.
> Investigado en noviembre 2026 a partir de la documentación de formatos de la comunidad
> (GuitarGame_ChartFormats), las convenciones RBN/C3 de "reducciones" y los trabajos recientes
> de auto-charting (STRUM 2026, audio2chart 2025).

---

## 1. Objetivo

Construir **GenerHero**, una aplicación local (Windows primero, multiplataforma) que a partir de
una canción (audio y/o MIDI) genera un **chart jugable** para Clone Hero, YARG y (vía .mid
estilo RBN) juegos tipo Rock Band / Guitar Hero.

El usuario debe poder:

1. Cargar un audio (`.mp3`, `.ogg`, `.wav`, `.flac`, `.opus`) y opcionalmente un **MIDI de
   referencia** (transcripción, export de Guitar Pro/MuseScore, etc.). Con MIDI la calidad
   sube muchísimo: el audio se usa para sincronizar y el MIDI para las notas.
   El paso del MIDI tiene que ser **sencillo y opcional**: la UI incluye un **buscador de
   MIDIs** que, con "artista + título" ya completados, abre búsquedas en los sitios más usados
   (BitMidi, FreeMIDI, MIDIWorld, MuseScore, Ultimate Guitar/Songsterr para Guitar Pro) y
   explica brevemente qué tipo de archivo sirve (MIDI multipista con batería en canal 10).
   El usuario baja el archivo y lo arrastra a la app; las pistas se asignan solas a cada
   instrumento (con opción de corregir).
2. Elegir **instrumentos**: Guitarra (lead), Bajo, Rhythm, Batería (4-lane Pro), Teclado
   (5-lane), Voz (incluye letras) y Armonías (HARM1-3) cuando haya datos.
3. Elegir **dificultades**: Expert, Hard, Medium, Easy (cualquier subconjunto).
4. Elegir formato de salida: `notes.mid` (recomendado, máxima compatibilidad: CH, YARG, RB
   customs) y/o `notes.chart`.
5. Completar metadatos (título, artista, álbum, año, género, charter) y obtener una carpeta
   lista para copiar en `Songs/` (o un `.zip`): `notes.mid|notes.chart`, `song.ini`,
   `song.ogg` (+ stems opcionales `guitar.ogg`, `bass.ogg`, `drums.ogg`, `vocals.ogg`,
   `keys.ogg`).
6. Previsualizar el resultado en una **autopista (highway)** en el navegador sincronizada con el
   audio, y ver un **informe de validación** (lint) del chart.

Interfaces: **UI web local** (FastAPI + HTML/JS sin build) y **CLI** (`generhero generate ...`).

---

## 2. Principios de "realismo" (lo más importante)

Los charts de la comunidad (C3, Harmonix/RBN, charters de CH) siguen principios que el
generador DEBE imitar:

1. **Expert es una transcripción rítmica literal** de lo que toca el instrumento. Nada de notas
   inventadas para "rellenar"; nada de omitir notas audibles en Expert.
2. **Las dificultades menores son REDUCCIONES de Expert**, nunca charts independientes. Cada
   nota de Hard/Medium/Easy debe existir (en tiempo) en Expert. Se conservan los acentos
   musicales: tiempos fuertes, notas largas, cambios de acorde, notas acentuadas.
3. **Contorno relativo de altura (guitarra/bajo/teclas)**: el carril no representa una nota
   absoluta, representa movimiento. Si la nota sube, el carril sube (derecha); si baja, baja;
   si repite altura, repite carril. Saltos grandes de altura ⇒ saltos de carril más grandes.
4. **Consistencia de patrones**: un riff que se repite se chartea IGUAL cada vez (memoizar
   patrones por contenido de alturas+ritmo y reutilizar el mapeo).
5. **Mapeo de acordes con sentido**: power chords ⇒ acordes de 2 notas (adyacentes o con un
   carril de separación); acordes abiertos/llenos ⇒ 3 notas; el "color" del acorde sigue la
   altura de su raíz respecto del contexto. Cambios de acorde ⇒ cambio de forma.
6. **Batería = lo que toca el baterista**, mapeado por pieza: bombo→kick, caja→rojo,
   hi-hat→amarillo platillo, ride→azul platillo, crash→verde platillo (segundo crash→azul),
   tom agudo→amarillo tom, tom medio→azul tom, tom de piso→verde tom.
7. **Jugabilidad física**: nunca más de 2 golpes de mano simultáneos (+ bombo); sin platillo y
   tom del mismo color a la vez; nada de acordes imposibles o cambios de mano imposibles en
   la dificultad dada.
8. **No sobrechartear** (overcharting): cuando el audio es dudoso, mejor menos notas en
   dificultades bajas; en Expert, priorizar las notas con onset claro.
9. **Star Power / Overdrive** en frases musicales cortas (1–2 compases) cada ~15–30 s, en los
   MISMOS lugares en todas las dificultades, y cada frase debe contener al menos una nota en
   cada dificultad.
10. **Secciones de práctica** (`[section ...]`) en los cambios estructurales de la canción.

---

## 3. Formatos de salida (especificación concreta)

Fuente: GuitarGame_ChartFormats (TheNathannator) — referencia usada por Clone Hero, YARG,
Moonscraper y scan-chart.

### 3.1 Carpeta de la canción
- `notes.mid` (MIDI tipo 1, división ticks/negra; **480 TPQ**) o `notes.chart` (Resolution
  192 o 480), `song.ini`, audio `song.ogg` (+ stems con nombres reservados).
- La metadata va en `song.ini`, no en el .mid.

### 3.2 notes.mid — pistas
- Pista 0: tempo map (`set_tempo`, `time_signature`), nombre = título.
- `PART GUITAR`, `PART BASS`, `PART RHYTHM`, `PART KEYS`, `PART DRUMS`, `PART VOCALS`,
  `HARM1`, `HARM2`, `HARM3`, `EVENTS`, `BEAT`. El nombre es el primer meta-evento (0x03).

**5-fret (guitarra/bajo/rhythm/keys):** una octava por dificultad.

| Dif. | Open | G | R | Y | B | O | Force HOPO | Force strum |
|---|---|---|---|---|---|---|---|---|
| Easy | 59 | 60 | 61 | 62 | 63 | 64 | 65 | 66 |
| Medium | 71 | 72 | 73 | 74 | 75 | 76 | 77 | 78 |
| Hard | 83 | 84 | 85 | 86 | 87 | 88 | 89 | 90 |
| Expert | 95 | 96 | 97 | 98 | 99 | 100 | 101 | 102 |

- 103 solo, 104 tap (preferir SysEx PS para tap), 116 Star Power/Overdrive, 120–124 BRE,
  126 tremolo, 127 trill.
- Opens por nota requieren el evento de texto `[ENHANCED_OPENS]` al inicio de la pista.
- HOPO natural si la distancia a la nota anterior ≤ `floor(res/3)+1` ticks (161 @480) y no es
  el mismo carril ni acorde. Forzar con 101/102 (Expert) etc.
- Sustains más cortos que un "1/12 step" (tresillo de corchea = 160 ticks @480) se cortan
  ⇒ las notas sin sustain se escriben con largo 1/32 (60 ticks) y los sustains reales ≥ 1/8.
- No generar notas a <10 ticks de distancia (se "fusionan" en acorde).

**Drums (`PART DRUMS`):** 60/72/84/96 kick, +1 rojo, +2 amarillo, +3 azul, +4 verde
(4-lane). 95 = kick 2x (Expert+). En .mid las notas amarillo/azul/verde son **platillos por
defecto**; los toms se marcan con 110 (amarillo), 111 (azul), 112 (verde). Rojo siempre tom.
109 flam, 116 overdrive, 120–124 fills de activación / BRE, 126/127 rolls. Accent/ghost por
velocity (127/1) con `[ENABLE_CHART_DYNAMICS]`. Eventos de mezcla `[mix <d> drums<cfg>]`
(cfg 0 = una pista stereo).

**Vocals (`PART VOCALS`, `HARM1-3`):** altura 36–84; 105 frase (línea de letra); 116 overdrive;
96 percusión. Letras con meta-evento de lyric, una sílaba por nota. Símbolos: `-` une con la
siguiente sílaba, `+` slide (nota sin sílaba que continúa), `#` talky (no afinado), `^` talky
leniente, `=` guion literal, `$` sílaba oculta (armonías).

**EVENTS:** `[music_start]`, `[section <nombre>]` (o `[prc_<nombre>]`), `[coda]` (inicio BRE),
`[music_end]`, `[end]`.

**BEAT:** 12 = primer tiempo de compás, 13 = resto de tiempos (14 débil, opcional).

### 3.3 notes.chart
- Secciones `[Song]` (Resolution obligatoria), `[SyncTrack]` (`TS n [exp]`, `B bpm*1000`),
  `[Events]` (`E "section X"`), y `[<Dif><Inst>]`: `Single`, `DoubleBass`, `DoubleRhythm`,
  `Keyboard`, `Drums`.
- Guitarra: `N 0..4` frets, `N 5` force, `N 6` tap, `N 7` open; `S 2 len` star power;
  `E solo`/`E soloend`. HOPO threshold `floor(65/192*res)`.
- Drums: `N 0` kick, `1..4` R/Y/B/G, `N 32` 2x kick; **en .chart los colores son TOMS por
  defecto** y los platillos se marcan con `N 66/67/68` (Y/B/G). `S 64` fill de activación,
  `S 65/66` rolls. (Es la trampa clásica al convertir .mid↔.chart.)
- Eventos ordenados por tick dentro de cada sección.

### 3.4 song.ini
`[song]` con `name, artist, album, genre, year, charter, song_length, preview_start_time,
diff_guitar, diff_bass, diff_rhythm, diff_drums, diff_drums_real, diff_keys, diff_vocals,
diff_vocals_harm, diff_band, pro_drums=True, delay=0, icon, loading_phrase`.
Dificultades 0–6, -1 = sin pista. Calcularlas a partir de densidad de notas (NPS) de Expert.

---

## 4. Reglas de reducción por dificultad (convenciones RBN / C3)

Todas las reglas viven en **perfiles configurables (JSON)** para poder afinarlas, y el
generador corre un **validador** que verifica cada regla y reporta violaciones.

### 4.1 Guitarra / bajo / rhythm / keys 5-lane

| Regla | Expert | Hard | Medium | Easy |
|---|---|---|---|---|
| Carriles | G R Y B O (+open opcional) | G R Y B O | G R Y B | G R Y |
| Acordes | 2–3 notas | máx. 2 notas (3→2) | máx. 2 notas | sin acordes (raíz) |
| Ritmo mínimo | literal (hasta 1/32, trinos con marcador) | 1/8 (1/16 solo en tempos lentos, máx. ~7 corcheas seguidas sin pausa) | 1/4 con algunas 1/8 | 1/2–1/4 |
| HOPO/tap | sí | sí (más conservador) | no (todo strum) | no |
| Sustain tras gap | ≥ 1/16 | ≥ 1/8 | ≥ 1/4 | ≥ 1/4 |
| Marcadores trill/tremolo | sí | solo si se marcan (vel 41–50) | no | no |

- Al reducir se mantiene el **contorno relativo**: re-mapear carriles al rango permitido
  comprimiendo (O→B en Medium, B/O→Y en Easy) y preservando direcciones de movimiento.
- Al eliminar notas: priorizar onsets en tiempos fuertes, notas largas, inicio de frase,
  cambios de altura/acorde; eliminar primero las notas de paso y repeticiones rápidas.
- Notas largas = sustain; si la siguiente nota está demasiado cerca, recortar el sustain para
  dejar el gap mínimo de la dificultad.
- Notas rápidas repetidas (tremolo picking) en dificultades menores ⇒ una nota con sustain o
  corcheas.

### 4.2 Batería (4-lane Pro)

| Regla | Expert | Hard | Medium | Easy |
|---|---|---|---|---|
| Kick | literal (2x kick en Expert+ si > ~5–6 golpes/s) | sin dobles rápidos, máx. 1/8 | principalmente en negras y tiempos fuertes | casi sin kick; nunca kick + mano a la vez |
| Manos | literal | sin quitar golpes de 2 manos en grooves | máx. 1 mano + kick o 2 manos sin kick | 1 golpe a la vez |
| Hi-hat 1/16 | literal | 1/8 | 1/4 | 1/2–1/4 |
| Golpes simultáneos | máx. 2 manos + kick | máx. 2 manos, no 2 manos + kick en grooves rápidos | máx. 2 gemas | 1 gema |
| Fills | literales | simplificados | ritmo de 1/8 máx. | ritmo de negra |

- Fills de activación (Overdrive): 1–2 compases, solo donde no hay frase de SP, separados
  ≥ 4 compases, no en los primeros compases, terminan en un platillo (crash) que actúa como
  nota de activación.
- Gap tras rolls/sustains de kick: una negra completa en Medium/Easy.

### 4.3 Voz
- Frases = líneas de letra, separadas por silencios (≥ ~0.3 s o respiración).
- Una nota por sílaba; melismas ⇒ notas `+`; partes habladas/gritadas ⇒ `#`.
- Las letras en voz NO se reducen por dificultad (en RB la dificultad es la tolerancia de
  afinación). Solo se genera una pista (`PART VOCALS`) y, si hay armonías detectables,
  `HARM1-3`.

### 4.4 Overdrive / Star Power
- Misma posición en todas las dificultades e instrumentos que coinciden musicalmente.
- Duración 1–2 compases, sobre una frase musical "destacada" (riff, fill, línea vocal).
- Frecuencia objetivo: ~1 frase cada 15–30 s; nunca solapar con solos de forma excesiva.

---

## 5. Pipeline técnico

```
audio ──► carga/resample ──► (opcional) separación de stems (Demucs htdemucs_6s, GPU)
      ──► beat tracking + tempo map (librosa, refinado, BPM variable)
      ──► por instrumento:
            guitarra/bajo/teclas: onsets + transcripción de altura
                (basic-pitch ONNX polifónico si está; fallback: pYIN monofónico / chroma)
            batería: onsets + clasificación espectral por banda (kick/snare/hat/toms/crash)
            voz: pYIN + segmentación por energía; letras con Whisper si está instalado
MIDI de referencia (opcional) ──► notas por pista (GM: canal 10 = batería) — reemplaza la
                                  transcripción de audio para esa pista
      ──► cuantización al grid del tempo map (1/16, 1/12, 1/24, 1/32 según contexto)
      ──► charter Expert por instrumento (contorno, patrones, acordes, sustains, HOPO)
      ──► reductor Hard/Medium/Easy (perfiles)
      ──► overdrive, solos, fills, secciones, BEAT, EVENTS
      ──► validador (lint) ──► writers .mid / .chart / song.ini / audio ──► carpeta + zip
```

Todo componente pesado (Demucs, basic-pitch, Whisper) es **opcional**: si no está instalado,
la app funciona con algoritmos clásicos (HPSS, filtros de banda, pYIN) y lo informa en la UI.

## 6. Estructura del proyecto

```
generhero/
  model.py          # TempoMap, Note, Chart, Track, Phrase (ticks @480)
  config.py         # perfiles de dificultad (JSON) + opciones
  analysis/         # audio, stems, beats, onsets, pitch, drums, vocals, lyrics
  symbolic/         # lectura de MIDI de referencia (GM)
  charting/         # quantize, guitar, drums, vocals, reductions, starpower, sections
  io/               # mid_writer, chart_writer, ini_writer, chart_reader (para eval)
  validate.py       # reglas de lint
  evaluate.py       # comparar contra un chart humano (F1 onsets ±50ms, precisión de carril)
  corpus.py         # estadísticas de charts existentes para calibrar perfiles
  pipeline.py       # orquestación
  cli.py            # CLI
  web/              # FastAPI + static (UI + highway preview)
tests/
```

## 7. Calidad y verificación
- Tests unitarios: tempo map (tick↔seg), writers (round-trip leyendo con mido / parser
  propio), reducciones (cada nota reducida existe en Expert; límites de carriles/acordes;
  densidad), batería (límite de manos, sin color tom+platillo), voz (frases, símbolos).
- Test de punta a punta con audio sintético (click + bajo + batería sintetizados).
- `evaluate`: comparar contra charts reales de la comunidad (el usuario apunta a su carpeta
  `Songs/`): F1 de onsets por instrumento/dificultad, precisión de carril relativa, y
  densidad Expert vs reducciones. `corpus calibrate` ajusta los perfiles a partir de esos
  charts (densidades, uso de acordes, distribución de carriles por dificultad).

## 8. Limitaciones conocidas (decirlas en la UI)
- La transcripción desde audio mezclado es imperfecta (estado del arte 2026: F1 de onsets
  ≈0.84 batería, ≈0.65–0.69 guitarra/bajo, ≈0.54 voz; precisión de carril de guitarra ≈0.2
  respecto a humanos). Los charts generados son un **punto de partida muy bueno** para
  pulir en Moonscraper/REAPER, no un reemplazo de un charter humano.
- Con un MIDI de referencia la calidad sube al nivel de las reducciones automáticas.

## Fuentes
- GuitarGame_ChartFormats — https://thenathannator.github.io/GuitarGame_ChartFormats
- STRUM (2026) — https://arxiv.org/html/2605.12135
- audio2chart (2025) — https://arxiv.org/abs/2511.03337
- C3 Automation Tools (reducciones como punto de partida) — https://rhythmgamingworld.com/forums/topic/c3-automation-tools-2/
- scan-chart (parser de referencia de CH) — https://github.com/Geomitron/scan-chart
