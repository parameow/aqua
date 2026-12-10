"""Voice messages: turn speech into text on this computer.

Two ways, tried in order:
1. Your own command (config "voice_command"), e.g. whisper.cpp:
   "whisper-cli -m ~/models/ggml-base.bin -f {input} -nt" -- it gets the audio file in {input}
   and prints the words.
2. faster-whisper, if installed (`skein gateway voice` or Connections → Voice messages installs
   it). It runs OpenAI's Whisper speech model locally: the "base" model is about 150 MB and runs
   fine without a graphics card. Nothing is sent anywhere.

The idea follows the local transcription in Nous Research's Hermes Agent (MIT licence).
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from .config import Config

MAX_AUDIO = 20 * 1024 * 1024
_model = None
_model_name = ""
_lock = threading.Lock()


def available(config: Config) -> str:
    """How voice messages will be understood: "command", "whisper" or "" (not set up)."""
    if (config.voice_command or "").strip():
        return "command"
    try:
        import importlib.util

        if importlib.util.find_spec("faster_whisper") is not None:
            return "whisper"
    except (ImportError, ValueError):
        pass
    return ""


def transcribe(config: Config, audio: bytes, suffix: str = ".ogg") -> str | None:
    """The words in the recording, or None if voice isn't set up. Raises RuntimeError on failure."""
    how = available(config)
    if not how:
        return None
    if len(audio) > MAX_AUDIO:
        raise RuntimeError("That recording is too long for me.")
    fd, name = tempfile.mkstemp(suffix=suffix if suffix.startswith(".") else "." + suffix, prefix="skein-voice-")
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(audio)
        if how == "command":
            return _by_command(config.voice_command, path)
        return _by_whisper(config, path)
    finally:
        path.unlink(missing_ok=True)


def _by_command(template: str, path: Path) -> str:
    parts = [p.replace("{input}", str(path)) for p in shlex.split(template, posix=os.name != "nt")]
    try:
        out = subprocess.run(parts, capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"The voice command didn't run: {e}") from None
    if out.returncode != 0:
        raise RuntimeError(f"The voice command failed: {(out.stderr or out.stdout).strip()[-300:]}")
    return " ".join(out.stdout.split())


def _by_whisper(config: Config, path: Path) -> str:
    global _model, _model_name
    from faster_whisper import WhisperModel  # type: ignore[import-not-found]

    name = config.voice_model or "base"
    with _lock:
        if _model is None or _model_name != name:
            try:
                _model = WhisperModel(name, device="auto", compute_type="default")
            except Exception:  # noqa: BLE001 - e.g. a graphics card without the right libraries
                _model = WhisperModel(name, device="cpu", compute_type="int8")
            _model_name = name
        segments, _info = _model.transcribe(str(path), vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()


def install(say=print) -> bool:
    """Install faster-whisper into the Python that runs Skein."""
    say("Installing speech recognition (faster-whisper)…")
    proc = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "faster-whisper"],
                          capture_output=True, text=True, timeout=1800)
    if proc.returncode != 0:
        say("It didn't install: " + (proc.stderr or proc.stdout).strip()[-500:])
        return False
    say("Done. The speech model (about 150 MB) downloads the first time someone sends a voice message.")
    return True
