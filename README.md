# GenerHero

Generador automático de charts para **Clone Hero**, **YARG** y juegos tipo **Rock Band / Guitar Hero**.
Subís una canción, elegís instrumentos y dificultades, y obtenés una carpeta lista para copiar a
`Songs/` (`notes.mid` / `notes.chart`, `song.ini`, `song.ogg`), con una **demo jugable** en el
navegador para ver cómo quedó.

El diseño y las reglas de charting están en [PROMPT.md](PROMPT.md).

## Instalación (Windows, desde cero)

Requiere Python 3.10+ (probado con 3.11). Con GPU NVIDIA la separación de instrumentos es
mucho más rápida.

**Forma rápida:** doble clic en **`iniciar.bat`**. Si no existe `.venv` (por ejemplo al clonar
el repo en otra PC) o está roto, lo crea e instala las dependencias solo. Para los extras de IA,
doble clic en **`instalar-ia.bat`**: detecta la GPU y elige la build de PyTorch (CUDA 12.8
para la serie RTX 50, CUDA 12.1 para las anteriores, CPU si no hay NVIDIA).

Manual:

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Extras de IA (opcionales pero recomendados; varios GB):

```powershell
.\.venv\Scripts\python.exe -m pip install torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cu121
```

```powershell
.\.venv\Scripts\python.exe -m pip install demucs safetensors sphn dora-search einops julius lameenc openunmix pyyaml tqdm onnxruntime mir_eval pretty_midi resampy faster-whisper
```

```powershell
.\.venv\Scripts\python.exe -m pip install basic-pitch --no-deps
```

(`basic-pitch` va sin dependencias para que use ONNX en vez de TensorFlow.)

## Iniciar

Doble clic en **`iniciar.bat`**, o en PowerShell:

```powershell
.\.venv\Scripts\python.exe -m generhero.cli ui
```

Se abre `http://127.0.0.1:8765`. Los charts generados quedan en `output\`.

GenerHero procesa el audio en tu PC. Demucs y Whisper descargan modelos públicos de forma
anónima y reutilizan la caché local. La búsqueda de letras usa LRCLIB, que es gratuito y
accesible sin cuenta.

## Cómo funciona

1. **Canción**: arrastrás el audio (mp3/ogg/wav/flac/opus). Título y artista se completan
   desde el nombre del archivo `Artista - Título.mp3`.
2. **MIDI de referencia (opcional)**: un MIDI adecuado puede mejorar la transcripción, pero su
   contenido y alineación también requieren revisión. La app trae
   búsquedas ya armadas (BitMidi, FreeMIDI, MIDIWorld, MuseScore, Songsterr, Ultimate Guitar).
   La app intenta alinear el MIDI con el audio. Las pistas se asignan
   automáticamente a cada instrumento (podés corregirlo).
3. **Instrumentos y dificultades**: Guitarra, Bajo, Rhythm, Teclado, Batería (Pro), Voz ×
   Expert/Hard/Medium/Easy.
4. **Probalo**: autopista con el audio sincronizado, en **Autoplay** o **Jugar** con el teclado
   (`A S D F G` trastes, `Espacio` open/bombo). Desde ahí descargás el `.zip` o lo copiás
   directo a la carpeta `Songs` del juego. También podés abrir **cualquier chart existente**
   para probarlo.

Por dentro:

| Paso | Con IA (instalado) | Sin IA (fallback) |
|---|---|---|
| Analizar la mezcla | Demucs `htdemucs_6s` (GPU o CPU) | HPSS y filtros por banda |
| Tempo map | beat tracking + ajuste por tramos + refinado de fase | igual |
| Guitarra/bajo/teclado | basic-pitch (polifónico) | pYIN |
| Batería | clasificación por bandas sobre el stem de batería | clasificación por bandas sobre la parte percusiva de HPSS |
| Letra | letra original de [LRCLIB](https://lrclib.net) (o pegada) sincronizada palabra por palabra con Whisper | tiempos por línea del .lrc + voz detectada |
| Voz | una nota por sílaba con la altura cantada (pYIN), melismas con `+`, una frase por línea | igual |

El tempo elige el nivel métrico correcto (p.ej. 75 BPM en semicorcheas y no 100 BPM en
tresillos, que tienen el mismo pulso) mirando en qué pulso caen bombo y caja.

El charting sigue las prácticas de la comunidad: Expert representa la transcripción estimada (los rasgueos
se juntan en un solo ataque y el acorde mantiene la forma mientras no cambia la armonía);
Hard/Medium/Easy son **reducciones** de Expert (perfiles en `generhero/profiles/default.json`):
Hard con semicorcheas sólo en ráfagas cortas, Medium en corcheas/negras con acordes en los
tiempos fuertes y sin saltos grandes, Easy en negras con notas simples; carriles por
**contorno** (sube la nota → sube el carril, riffs repetidos idénticos); batería con mapeo Pro
estándar (hi-hat amarillo, ride azul, crash verde, toms marcados); Overdrive cada ~20 s en los
mismos lugares en todas las dificultades; fills de activación al final de secciones; validador
de reglas incluido.

## Versión web (Vercel)

La carpeta `generhero/web/static` se publica tal cual en Vercel (ver `vercel.json`). La web
publicada:

- lee y reproduce charts **en el navegador** (`chartio.js`), sin servidor: buscador de MIDIs,
  visor y demo jugable funcionan siempre;
- para **generar**, se conecta al GenerHero que corre en tu PC (`iniciar.bat`,
  `http://127.0.0.1:8765`), que usa tu GPU.

El servidor local sólo acepta pedidos de la propia PC y de los dominios publicados
(`PUBLISHED_ORIGINS` en `generhero/web/server.py`, o la variable de entorno
`GENERHERO_ALLOWED_ORIGINS`). Chrome puede pedir permiso para que la web acceda a la red
local: hay que aceptarlo.

## Línea de comandos

```powershell
.\.venv\Scripts\python.exe -m generhero.cli generate "Artista - Tema.mp3" -i guitar,bass,drums,vocals -d expert,hard,medium,easy -f mid,chart
```

```powershell
.\.venv\Scripts\python.exe -m generhero.cli generate "Artista - Tema.mp3" --midi tema.mid
```

```powershell
.\.venv\Scripts\python.exe -m generhero.cli evaluate "output\Artista - Tema" "C:\ruta\al\chart\humano"
```

```powershell
.\.venv\Scripts\python.exe -m generhero.cli corpus "$env:USERPROFILE\Documents\Clone Hero\Songs" -o mi_perfil.json
```

`corpus` lee tus charts de la comunidad y sugiere un perfil de reducciones calibrado con
ellos (usalo con `--profile mi_perfil.json`). `evaluate` compara un chart generado contra uno
humano (F1 de onsets, precisión de carril, acuerdo de contorno).

## MP3, separación y audio de la demo

Para generar partes desde un MP3 sin MIDI, instalá los extras de IA indicados arriba y dejá
activada en la web la opción **Separar instrumentos con IA (Demucs)**. Demucs `htdemucs_6s`
puede usar CPU o GPU; necesita sus dependencias, pesos disponibles y recursos suficientes. La
primera ejecución puede requerir descargar pesos. Basic Pitch es opcional: sin él se usa pYIN
para las partes con altura, con sus propias limitaciones. La transcripción de batería usa bandas
de frecuencia. La separación, las notas, el tempo y las letras son estimaciones, no resultados
verificados; el informe identifica las partes generadas desde audio. Los filtros y el mínimo de
ocho eventos son heurísticos sin calibrar: no garantizan precisión y pueden descartar partes reales.

Si Demucs no está disponible, falla o se desactiva, HPSS y pYIN estiman notas a partir de
la mezcla. Estas pistas pueden recoger notas de otros instrumentos. Un MIDI asignado sigue
teniendo prioridad. Rhythm sin MIDI se omite si también se pidió guitarra. En el análisis
clásico, el teclado también se omite si comparte fuente con la guitarra o con Rhythm.

Para generar completamente sin conexión, desactivá Demucs, Whisper y la búsqueda de
letras, o usá `--no-stems --no-whisper --no-lyrics-search` en la consola.

En la web, **Exportar stems** está activado por defecto. Con Demucs operativo escribe stems y
el acompañamiento de la demo; si no se obtienen, se conserva la mezcla completa y se muestra
un aviso. En CLI la exportación está desactivada por defecto: agregá `--export-stems` al comando
`generate` para activarla. `--no-stems` desactiva Demucs y, por lo tanto, impide esa exportación.

Con stems exportados, la demo reproduce el acompañamiento y el stem elegido sincronizados.
En modo Jugar, un fallo silencia el **stem completo** hasta el siguiente acierto; no dispara
sonidos individuales. En Autoplay permanece audible. Sin los archivos necesarios se reproduce
la mezcla completa sin respuesta sonora a los fallos. La voz se muestra en Autoplay y no se
evalúa al cantar. La separación puede dejar filtraciones y artefactos; la sincronía percibida
depende además del dispositivo y de la calibración. Probá pausa, búsqueda y ajuste de latencia.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## Límites honestos

- Desde audio mezclado no se pueden recuperar siempre notas, instrumentos o técnicas de forma
  inequívoca. Revisá y corregí los charts antes de considerarlos fieles.
- Armonías vocales: sólo se duplica la voz principal en HARM1.
- Para dejar un chart perfecto, abrilo en [Moonscraper](https://github.com/FireFox2000000/Moonscraper-Chart-Editor).
