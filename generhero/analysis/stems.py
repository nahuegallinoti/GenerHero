"""Separación de stems.

Preferido: Demucs htdemucs_6s (drums, bass, vocals, guitar, piano, other) en GPU.
Fallback sin ML: HPSS + filtros (calidad notablemente menor, se avisa en el informe).
"""
from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger(__name__)

STEM_NAMES = ["drums", "bass", "vocals", "guitar", "piano", "other"]


def demucs_available() -> bool:
    try:
        import demucs.pretrained  # noqa: F401
        import torch  # noqa: F401
        return True
    except Exception:
        return False


def separate_demucs(y: np.ndarray, sr: int, device: str | None = None,
                    progress=None) -> dict[str, np.ndarray]:
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    model = get_model("htdemucs_6s")
    model.eval()
    wav = torch.from_numpy(y)
    if model.samplerate != sr:
        import julius
        wav = julius.resample_frac(wav, sr, model.samplerate)
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    wav = (wav - mean) / std
    with torch.no_grad():
        try:
            out = apply_model(model, wav[None], device=device, shifts=1, split=True,
                              overlap=0.25, progress=False, segment=None)[0]
        except RuntimeError as e:  # típicamente falta de VRAM
            if device != "cpu":
                log.warning("Demucs en %s falló (%s); reintentando en CPU", device, e)
                torch.cuda.empty_cache()
                out = apply_model(model, wav[None], device="cpu", shifts=1, split=True,
                                  overlap=0.25, progress=False)[0]
            else:
                raise
    out = out * std + mean
    if model.samplerate != sr:
        import julius
        out = julius.resample_frac(out, model.samplerate, sr)
    stems = {}
    for name, src in zip(model.sources, out):
        stems[name] = src.cpu().numpy().astype(np.float32)
    return stems


def separate_fallback(y: np.ndarray, sr: int) -> dict[str, np.ndarray]:
    """Aproximación clásica: HPSS para percusión/armónico y filtros por banda."""
    import librosa
    from scipy.signal import butter, sosfiltfilt

    mono = y.mean(0)
    D = librosa.stft(mono, n_fft=2048, hop_length=512)
    H, P = librosa.decompose.hpss(D, margin=(1.0, 2.0))
    harm = librosa.istft(H, hop_length=512, length=len(mono))
    perc = librosa.istft(P, hop_length=512, length=len(mono))
    low = sosfiltfilt(butter(4, 220, "lowpass", fs=sr, output="sos"), harm)
    mid = sosfiltfilt(butter(4, [70, 5000], "bandpass", fs=sr, output="sos"), harm)
    vocal = sosfiltfilt(butter(4, [150, 4000], "bandpass", fs=sr, output="sos"), harm)

    def st(x):
        return np.stack([x, x]).astype(np.float32)

    return {"drums": st(perc), "bass": st(low), "guitar": st(mid), "piano": st(mid),
            "vocals": st(vocal), "other": st(harm)}


def separate(y: np.ndarray, sr: int, use_demucs: bool = True, device: str | None = None
             ) -> tuple[dict[str, np.ndarray], str]:
    if use_demucs and demucs_available():
        try:
            return separate_demucs(y, sr, device), "demucs htdemucs_6s"
        except Exception as e:  # pragma: no cover - depende del hardware
            log.warning("Demucs falló: %s. Usando separación clásica.", e)
    return separate_fallback(y, sr), "hpss (aproximado)"
