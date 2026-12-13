"""Free, local speech-to-text with faster-whisper. The model downloads once (no account needed)."""
from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path
from typing import Callable

MODEL_NAMES = {"fast": "base", "accurate": "small"}
_models: dict[str, object] = {}
_lock = threading.Lock()


def _model(name: str, models_dir: Path):
    from faster_whisper import WhisperModel
    with _lock:
        if name not in _models:
            _models[name] = WhisperModel(name, device="cpu", compute_type="int8",
                                         cpu_threads=os.cpu_count() or 4, download_root=str(models_dir))
        return _models[name]


def load_audio(path: Path):
    """16 kHz mono float samples, decoded by FFmpeg. (faster-whisper's own decoder depends on PyAV, whose
    newer versions removed an option it passes; decoding here avoids that and any PyAV version issue.)"""
    import numpy as np
    from app.media import FFMPEG
    proc = subprocess.run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(path),
                           "-f", "s16le", "-ac", "1", "-ar", "16000", "-"], capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError("Couldn't read the audio: " + proc.stderr.decode(errors="replace")[-300:])
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe(audio: Path, accuracy: str, models_dir: Path, duration: float, offset: float,
               on_progress: Callable[[float], None], on_status: Callable[[str], None]) -> dict:
    """Returns {"segments": [{start, end, text, words: [{start, end, word}]}], "language": str}.
    Times are shifted by `offset` so they match the source video's timeline."""
    name = MODEL_NAMES.get(accuracy, "base")
    on_status(f"Loading speech model ({name}); the first time it downloads once")
    model = _model(name, models_dir)
    on_status("Transcribing speech")
    samples = load_audio(audio)
    segments, info = model.transcribe(samples, word_timestamps=True, vad_filter=True, beam_size=1,
                                      condition_on_previous_text=False)
    out = []
    for seg in segments:
        words = [{"start": round(w.start + offset, 3), "end": round(w.end + offset, 3), "word": w.word.strip()}
                 for w in (seg.words or []) if w.word.strip()]
        out.append({"start": round(seg.start + offset, 3), "end": round(seg.end + offset, 3),
                    "text": seg.text.strip(), "words": words})
        if duration > 0:
            on_progress(min(1.0, seg.end / duration))
    return {"segments": out, "language": getattr(info, "language", None)}
