"""On-device Japanese ASR. Local MLX weights only."""
import asyncio
import gc
import os
import re
import sys
import threading
from pathlib import Path

_ROOT = Path.home() / "Library/Application Support/Freefall/Models"
SIZE = "1.7B"
DEFAULT_IDLE_TIMEOUT_S = 300.0
_WARMUP_SAMPLES = 3200  # 0.2 s at 16 kHz

_state_lock = threading.Lock()
_infer_lock = threading.Lock()
_model = None
_warmed = False
_generation = 0
_waiters = 0
_holders = 0
_idle_timer: threading.Timer | None = None
_resampler = None


def _idle_timeout_s() -> float:
    raw = os.environ.get("FREEFALL_QWEN_ASR_IDLE_S")
    if raw is None or not raw.strip():
        return DEFAULT_IDLE_TIMEOUT_S
    try:
        return max(0.0, float(raw))
    except ValueError:
        return DEFAULT_IDLE_TIMEOUT_S


def _model_dir() -> Path:
    return _ROOT / f"Qwen3-ASR-{SIZE}-8bit"


def _weights_available() -> bool:
    return (_model_dir() / "model.safetensors").is_file()


def _load_weights():
    os.environ.update(
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
        TOKENIZERS_PARALLELISM="false",
    )
    model = _model_dir()
    if not (model / "model.safetensors").is_file():
        raise FileNotFoundError(f"Missing local Qwen ASR weights: {model}")
    from mlx_audio.stt.utils import load_model

    return load_model(str(model))


def _get_resampler():
    global _resampler
    fn = _resampler
    if fn is None:
        from scipy.signal import resample_poly

        _resampler = resample_poly
        fn = resample_poly
    return fn


def _clear_mlx_cache() -> None:
    mx = sys.modules.get("mlx.core")
    if mx is not None:
        clear = getattr(mx, "clear_cache", None)
        if callable(clear):
            try:
                clear()
            except Exception:
                pass


def _release_memory() -> None:
    gc.collect()
    _clear_mlx_cache()


def _cancel_idle_timer_locked() -> None:
    global _idle_timer
    if _idle_timer is not None:
        _idle_timer.cancel()
        _idle_timer = None


def _idle_unload(expected_gen: int) -> None:
    global _model, _warmed, _generation, _idle_timer
    had_model = False
    with _state_lock:
        if _generation != expected_gen or _waiters > 0 or _model is None:
            return
        _idle_timer = None
        _generation += 1
        _model = None
        _warmed = False
        had_model = True
    if had_model:
        _release_memory()


def _arm_idle_timer_locked(timeout_s: float | None = None) -> None:
    global _idle_timer
    _cancel_idle_timer_locked()
    delay = _idle_timeout_s() if timeout_s is None else timeout_s
    if delay <= 0 or _model is None:
        return
    timer = threading.Timer(delay, _idle_unload, args=(_generation,))
    timer.daemon = True
    _idle_timer = timer
    timer.start()


def unload() -> bool:
    """Release cached ASR weights and MLX cache immediately."""
    global _model, _warmed, _generation
    with _state_lock:
        _cancel_idle_timer_locked()
        _generation += 1
        had_model = _model is not None
        _model = None
        _warmed = False
    if had_model:
        _release_memory()
    return had_model


def is_ready(*, warmed: bool = True) -> bool:
    with _state_lock:
        return _model is not None and (_warmed or not warmed)


def acquire() -> None:
    global _holders
    with _state_lock:
        _holders += 1


def release() -> bool:
    global _holders
    should_unload = False
    with _state_lock:
        if _holders > 0:
            _holders -= 1
        should_unload = _holders == 0
    return unload() if should_unload else False


def _load():
    global _model
    with _state_lock:
        if _model is not None:
            return _model
    with _infer_lock:
        with _state_lock:
            if _model is not None:
                return _model
            gen = _generation
        loaded = _load_weights()
        with _state_lock:
            if _generation == gen:
                _model = loaded
                _arm_idle_timer_locked()
                return _model
        return loaded


def _prepare_sync(warmup: bool = True) -> bool:
    """Low-overhead single-flight preparation: pre-import, load weights, and
    compile the Metal graph with a tiny 1-token pass unless a real transcription
    is already waiting."""
    global _model, _warmed
    with _state_lock:
        if _model is not None and (_warmed or not warmup):
            _arm_idle_timer_locked()
            return True
        if not _weights_available():
            return False
        gen = _generation

    import numpy as np

    _get_resampler()

    should_release = False
    ready = False
    with _infer_lock:
        with _state_lock:
            if _generation != gen:
                return False
            model = _model
        if model is None:
            loaded = _load_weights()
            with _state_lock:
                if _generation != gen:
                    should_release = True
                else:
                    _model = loaded
                    model = loaded
            loaded = None
        if not should_release and model is not None:
            with _state_lock:
                need_warm = warmup and not _warmed and _waiters == 0 and _generation == gen
            if need_warm:
                model.generate(
                    np.zeros(_WARMUP_SAMPLES, dtype=np.float32),
                    language="Japanese",
                    max_tokens=1,
                    temperature=0.0,
                )
                with _state_lock:
                    if _generation == gen and _model is model:
                        _warmed = True
            with _state_lock:
                if _generation == gen and _model is model:
                    _arm_idle_timer_locked()
                    ready = True
                else:
                    should_release = True
        model = None
    if should_release:
        _release_memory()
    return ready


def _recognize(pcm, rate):
    global _model, _warmed, _waiters
    import numpy as np

    if not pcm or rate <= 0 or len(pcm) < rate // 2:
        return ""
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    if np.sqrt(np.mean(x * x)) < 0.001:
        return ""
    if rate != 16000:
        x = _get_resampler()(x, 16000, rate)

    with _state_lock:
        _waiters += 1
        _cancel_idle_timer_locked()

    model = None
    ephemeral = False
    try:
        with _infer_lock:
            with _state_lock:
                model = _model
                gen = _generation
            if model is None:
                loaded = _load_weights()
                with _state_lock:
                    if _generation == gen:
                        _model = loaded
                        model = loaded
                    else:
                        model = loaded
                        ephemeral = True
                loaded = None
            result = model.generate(
                x,
                language="Japanese",
                max_tokens=min(1024, 24 + len(x) // 800),
                temperature=0.0,
            )
            with _state_lock:
                if not ephemeral and _generation == gen and _model is model:
                    _warmed = True
                else:
                    ephemeral = True
    finally:
        model = None
        with _state_lock:
            _waiters -= 1
            if _waiters == 0 and _model is not None and _idle_timer is None:
                _arm_idle_timer_locked()
        if ephemeral:
            _release_memory()
    return command_text(result.text)


_WAKE_PREFIX = re.compile(r"^(?:フリーフォール|フリーホール|フリー)[、，,\s]+")


def command_text(text):
    # Never prompt with an app list. Ignore a repeated call, cancellation or
    # the old leaked vocabulary even when it ends in the middle of a token.
    text = text.strip()
    if re.match(r"^(?:フリー[,、，\s]+)?フリーフォール[,、，\s]+フリーホール(?:[,、，\s]|$)", text):
        return ""
    stripped = _WAKE_PREFIX.sub("", text, count=1).strip()
    if stripped != text:
        text = stripped
    if text.strip(" 。、!！?？,.") in {
        "はい", "フリー", "フリーフォール", "フリーホール",
        "やめて", "キャンセル", "なんでもない", "ご視聴ありがとうございました",
    }:
        return ""
    return text


class LocalQwen:
    name = "qwen-asr:ja"

    def is_ready(self) -> bool:
        return is_ready(warmed=True)

    def acquire(self) -> None:
        acquire()

    def release(self) -> bool:
        return release()

    async def prepare(self, *, warmup: bool = True) -> bool:
        with _state_lock:
            if _model is not None and (_warmed or not warmup):
                _arm_idle_timer_locked()
                return True
        return await asyncio.to_thread(_prepare_sync, warmup)

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        return await asyncio.to_thread(_recognize, pcm, rate)
