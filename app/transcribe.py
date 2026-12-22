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


PIECE = 300.0  # seconds listened to at a time. The speech library needs about 3.4 GB of memory per hour of sound
               # when it gets it all at once: a 3-hour stream ran Docker out of memory and restarted the app.
SLACK = 20.0   # each piece ends at the quietest moment of its last seconds, so no word is cut in half
RATE = 16000


def load_audio(path: Path, start: float = 0.0, length: float | None = None):
    """16 kHz mono float samples, decoded by FFmpeg. (faster-whisper's own decoder depends on PyAV, whose
    newer versions removed an option it passes; decoding here avoids that and any PyAV version issue.)"""
    import numpy as np
    from app.media import FFMPEG
    proc = subprocess.run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}",
                           *(["-t", f"{length:.3f}"] if length else []), "-i", str(path),
                           "-f", "s16le", "-ac", "1", "-ar", "16000", "-"], capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError("Couldn't read the audio: " + proc.stderr.decode(errors="replace")[-300:])
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def _quiet_cut(samples) -> int:
    """Where to end a piece: the middle of the quietest 0.4 s in its last SLACK seconds."""
    import numpy as np
    hop = RATE // 10
    first = len(samples) - int(SLACK * RATE)
    tail = samples[first:]
    n = len(tail) // hop
    level = np.abs(tail[: n * hop]).reshape(n, hop).mean(axis=1)
    i = int(np.convolve(level, np.ones(4), "valid").argmin())
    return first + (i + 2) * hop


def transcribe(audio: Path, accuracy: str, models_dir: Path, duration: float, offset: float,
               on_progress: Callable[[float], None], on_status: Callable[[str], None]) -> dict:
    """Returns {"segments": [{start, end, text, words: [{start, end, word}]}], "language": str}.
    Times are shifted by `offset` so they match the source video's timeline."""
    name = MODEL_NAMES.get(accuracy, "base")
    on_status(f"Loading speech model ({name}); the first time it downloads once")
    model = _model(name, models_dir)
    on_status("Transcribing speech")
    out, language, at, last = [], None, 0.0, False
    while not last:
        samples = load_audio(audio, at, PIECE + SLACK)
        last = len(samples) < int((PIECE + SLACK) * RATE) - RATE // 10
        if not last:
            samples = samples[: _quiet_cut(samples)]
        if not len(samples):
            break
        segments, info = model.transcribe(samples, language=language, word_timestamps=True, vad_filter=True,
                                          beam_size=1, condition_on_previous_text=False)
        shift = offset + at
        for seg in segments:
            words = [{"start": round(w.start + shift, 3), "end": round(w.end + shift, 3), "word": w.word.strip()}
                     for w in (seg.words or []) if w.word.strip()]
            out.append({"start": round(seg.start + shift, 3), "end": round(seg.end + shift, 3),
                        "text": seg.text.strip(), "words": words})
            if duration > 0:
                on_progress(min(1.0, (at + seg.end) / duration))
        # Keep the language once it's clear, so a stretch of music later can't be heard as another one.
        if language is None and out and getattr(info, "language_probability", 0) > 0.7:
            language = info.language
        at += len(samples) / RATE
        if duration > 0:
            on_progress(min(1.0, at / duration))
    return {"segments": out, "language": language or (getattr(info, "language", None) if out else None)}
