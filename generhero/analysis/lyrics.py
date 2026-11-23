"""Letras con timestamps por palabra (faster-whisper, opcional)."""
from __future__ import annotations

import logging

import numpy as np

from ..model import LyricWord

log = logging.getLogger(__name__)


def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def transcribe_lyrics(vocals_mono: np.ndarray, sr: int, model_size: str = "small",
                      language: str | None = None, device: str | None = None) -> list[LyricWord]:
    import librosa
    from faster_whisper import WhisperModel

    y = librosa.resample(vocals_mono, orig_sr=sr, target_sr=16000).astype(np.float32)
    attempts = [(device or "cuda", "float16"), ("cpu", "int8")]
    last_err = None
    for dev, ctype in attempts:
        try:
            model = WhisperModel(model_size, device=dev, compute_type=ctype)
            segments, _info = model.transcribe(y, language=language, word_timestamps=True,
                                               vad_filter=True, beam_size=5)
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
