"""On-device Japanese ASR. Local MLX weights only."""
import asyncio
from functools import lru_cache
import os
import re
from pathlib import Path
import threading

_ROOT = Path.home() / "Library/Application Support/Freefall/Models"
_lock = threading.Lock()
SIZE = "1.7B"


@lru_cache(maxsize=1)
def _load():
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      HF_HUB_DISABLE_IMPLICIT_TOKEN="1", TOKENIZERS_PARALLELISM="false")
    model = _ROOT / f"Qwen3-ASR-{SIZE}-8bit"
    if not (model / "model.safetensors").is_file():
        raise FileNotFoundError(f"Missing local Qwen ASR weights: {model}")
    from mlx_audio.stt.utils import load_model
    return load_model(str(model))


def _recognize(pcm, rate):
    import numpy as np
    if not pcm or rate <= 0 or len(pcm) < rate // 2:
        return ""
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    if np.sqrt(np.mean(x*x)) < .001:
        return ""
    if rate != 16000:
        from scipy.signal import resample_poly
        x = resample_poly(x, 16000, rate)
    with _lock:
        result = _load().generate(x, language="Japanese", max_tokens=min(1024, 24+len(x)//800),
                                  temperature=0.0)
    return command_text(result.text)


def command_text(text):
    # Never prompt with an app list. Ignore a repeated call, cancellation or
    # the old leaked vocabulary even when it ends in the middle of a token.
    text = text.strip()
    if re.match(r"^(?:フリー[,、，\s]+)?フリーフォール[,、，\s]+フリーホール(?:[,、，\s]|$)", text):
        return ""
    if text.strip(" 。、!！?？,.") in {"はい", "フリー", "フリーフォール", "フリーホール",
                                      "やめて", "キャンセル", "なんでもない", "ご視聴ありがとうございました"}:
        return ""
    return text


class LocalQwen:
    name = "qwen-asr:ja"

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        return await asyncio.to_thread(_recognize, pcm, rate)
