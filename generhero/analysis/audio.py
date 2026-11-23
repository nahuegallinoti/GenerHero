"""Carga y escritura de audio."""
from __future__ import annotations

from pathlib import Path

import numpy as np

SR = 44100


def load_audio(path: str | Path, sr: int = SR) -> tuple[np.ndarray, int]:
    """Devuelve audio estéreo float32 (2, n) a `sr`."""
    import librosa
    y, _ = librosa.load(str(path), sr=sr, mono=False)
    if y.ndim == 1:
        y = np.stack([y, y])
    return y.astype(np.float32), sr


def to_mono(y: np.ndarray) -> np.ndarray:
    return y.mean(axis=0) if y.ndim == 2 else y


def pad_start(y: np.ndarray, sr: int, seconds: float) -> np.ndarray:
    if seconds <= 0:
        return y
    n = int(round(seconds * sr))
    pad = np.zeros((y.shape[0], n) if y.ndim == 2 else n, dtype=y.dtype)
    return np.concatenate([pad, y], axis=-1)


def write_ogg(path: str | Path, y: np.ndarray, sr: int) -> Path:
    import soundfile as sf
    data = y.T if y.ndim == 2 else y
    peak = float(np.max(np.abs(data))) if data.size else 0
    if peak > 1.0:
        data = data / peak
    data = np.ascontiguousarray(data, dtype=np.float32)
    channels = 1 if data.ndim == 1 else data.shape[1]
    # libsndfile desborda la pila en Windows si se escribe un OGG grande de una vez:
    # escribir en bloques chicos.
    block = 8192
    with sf.SoundFile(str(path), "w", samplerate=sr, channels=channels, format="OGG",
                      subtype="VORBIS") as f:
        for i in range(0, len(data), block):
            f.write(data[i:i + block])
    return Path(path)
