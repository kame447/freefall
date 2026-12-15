"""Japanese on-device push-to-talk. No network or cloud fallback."""
import asyncio
import threading
from functools import lru_cache
from pathlib import Path

from .sources import resample

MODEL_PATH = Path.home() / "Library/Application Support/Freefall/Models/ggml-small-q5_1.bin"
_lock = threading.Lock()


@lru_cache(maxsize=1)
def _load():
    if not MODEL_PATH.is_file():
        raise RuntimeError("Whisper model not installed")
    from pywhispercpp.model import Model

    return Model(str(MODEL_PATH), n_threads=3, language="ja", no_context=True,
                 print_realtime=False, print_progress=False, print_timestamps=False)


def _recognize(pcm, rate):
    import numpy as np

    if not pcm or rate <= 0 or len(pcm) < rate // 2:
        return ""
    samples = np.frombuffer(resample(pcm, rate, 16000), dtype="<i2").astype(np.float32) / 32768
    if np.sqrt(np.mean(samples * samples)) < 0.002:
        return ""
    with _lock:
        segments = _load().transcribe(samples)
    return "".join(seg.text for seg in segments).strip()


class LocalWhisper:
    name = "whisper-local:ja"

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        return await asyncio.to_thread(_recognize, pcm, rate)
