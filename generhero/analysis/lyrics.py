"""Letras con timestamps por palabra (faster-whisper, opcional)."""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from ..model import LyricWord

log = logging.getLogger(__name__)


def _cuda_dlls() -> None:
    """faster-whisper (CTranslate2) busca cublas64_12.dll: en Windows usamos las de torch."""
    import os
    import sys
    if sys.platform != "win32":
        return
    try:
        import torch
        lib = Path(torch.__file__).parent / "lib"
        if lib.exists():
            os.add_dll_directory(str(lib))
            os.environ["PATH"] = str(lib) + os.pathsep + os.environ.get("PATH", "")
    except Exception:
        pass


def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def transcribe_lyrics(vocals_mono: np.ndarray, sr: int, model_size: str = "small",
                      language: str | None = None, device: str | None = None,
                      prompt: str | None = None) -> list[LyricWord]:
    """`prompt`: la letra original (si se conoce) para que Whisper reconozca esas palabras."""
    import librosa
    from faster_whisper import WhisperModel

    _cuda_dlls()
    y = librosa.resample(vocals_mono, orig_sr=sr, target_sr=16000).astype(np.float32)
    attempts = [(device or "cuda", "float16"), ("cpu", "int8")]
    last_err = None
    for dev, ctype in attempts:
        try:
            model = WhisperModel(model_size, device=dev, compute_type=ctype)
            segments, _info = model.transcribe(y, language=language, word_timestamps=True,
                                               vad_filter=True, beam_size=5,
                                               initial_prompt=(prompt or None) and prompt[:600],
                                               condition_on_previous_text=False)
            words = []
            for seg in segments:
                for w in seg.words or []:
                    text = w.word.strip()
                    if text:
                        words.append(LyricWord(float(w.start), float(w.end), text))
            return words
        except Exception as e:  # pragma: no cover - depende del hardware
            last_err = e
            log.warning("Whisper en %s falló: %s", dev, e)
    raise RuntimeError(f"No se pudo transcribir la letra: {last_err}")
