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

## Cómo funciona

1. **Canción**: arrastrás el audio (mp3/ogg/wav/flac/opus). Título y artista se completan
   desde el nombre del archivo `Artista - Título.mp3`.
2. **MIDI de referencia (opcional)**: con un MIDI las notas salen exactas. La app trae
   búsquedas ya armadas (BitMidi, FreeMIDI, MIDIWorld, MuseScore, Songsterr, Ultimate Guitar).
   El MIDI no necesita estar sincronizado: se alinea solo con el audio. Las pistas se asignan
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
| Separar instrumentos | Demucs `htdemucs_6s` (GPU) | HPSS + filtros |
| Tempo map | beat tracking + ajuste por tramos + refinado de fase | igual |
| Guitarra/bajo/teclado | basic-pitch (polifónico) | pYIN |
| Batería | clasificación por perfil de bandas + continuidad de hi-hat | igual |
| Letra | letra original de [LRCLIB](https://lrclib.net) (o pegada) sincronizada palabra por palabra con Whisper | tiempos por línea del .lrc + voz detectada |
| Voz | una nota por sílaba con la altura cantada (pYIN), melismas con `+`, una frase por línea | igual |

El tempo elige el nivel métrico correcto (p.ej. 75 BPM en semicorcheas y no 100 BPM en
tresillos, que tienen el mismo pulso) mirando en qué pulso caen bombo y caja.

El charting sigue las prácticas de la comunidad: Expert es transcripción literal (los rasgueos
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

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## Límites honestos

- Desde audio mezclado la transcripción no es perfecta (el estado del arte en 2026 ronda F1
  ≈0.84 en batería y ≈0.65–0.70 en guitarra/bajo). Con un **MIDI de referencia** la calidad
  sube muchísimo.
- Rhythm sin MIDI sale del mismo stem que la guitarra.
- Armonías vocales: sólo se duplica la voz principal en HARM1.
- Para dejar un chart perfecto, abrilo en [Moonscraper](https://github.com/FireFox2000000/Moonscraper-Chart-Editor).
