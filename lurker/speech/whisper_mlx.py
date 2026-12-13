"""Whisper on the Mac's GPU."""
import mlx_whisper
import numpy as np

from lurker.config import SttConfig
from lurker.speech import STT_RATE

# Whisper invents text from silence: skip quiet clips, and drop segments it doubts are speech
MIN_RMS = 0.003
MAX_NO_SPEECH = 0.6


class WhisperMLX:
    def __init__(self, cfg: SttConfig) -> None:
        self.cfg = cfg
        self._language = None if cfg.language == "auto" else cfg.language
        self.set_repos([])
        noise = np.random.default_rng(0).integers(-2000, 2000, STT_RATE).astype(np.int16)
        self.transcribe(noise.tobytes())  # load the model now, not on the first sentence

    def set_repos(self, names: list[str]) -> None:
        self._hint = self.cfg.hint.replace("{repos}", ", ".join(names) or "proiectul") or None

    def transcribe(self, pcm: bytes) -> str:
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
        if len(audio) == 0 or np.sqrt(np.mean(audio**2)) < MIN_RMS:
            return ""
        result = mlx_whisper.transcribe(
            audio, path_or_hf_repo=self.cfg.model, language=self._language, initial_prompt=self._hint,
            condition_on_previous_text=False, temperature=0.0)
        text = " ".join(s["text"].strip() for s in result["segments"] if s["no_speech_prob"] < MAX_NO_SPEECH).strip()
        return text if any(c.isalnum() for c in text) and text != self._hint else ""  # noise comes out as "..."
