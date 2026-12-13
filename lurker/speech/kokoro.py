"""Kokoro, a small local voice. No Romanian."""
import logging
import urllib.request
from pathlib import Path

import numpy as np
from kokoro_onnx import Kokoro

from lurker.config import TtsConfig
from lurker.speech import TTS_RATE

log = logging.getLogger(__name__)
MODELS = Path("~/Library/Caches/lurker/models").expanduser()
URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"


def _model(name: str) -> str:
    path = MODELS / name
    if not path.exists():
        log.info("downloading %s", name)
        MODELS.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        urllib.request.urlretrieve(URL + name, part)
        part.rename(path)
    return str(path)


class KokoroTTS:
    def __init__(self, cfg: TtsConfig) -> None:
        self.cfg = cfg
        self._kokoro = Kokoro(_model("kokoro-v1.0.onnx"), _model("voices-v1.0.bin"))

    def synthesize(self, text: str) -> bytes:
        mono, rate = self._kokoro.create(text, voice=self.cfg.voice, speed=self.cfg.speed)
        n = int(len(mono) * TTS_RATE / rate)
        up = np.interp(np.arange(n) * rate / TTS_RATE, np.arange(len(mono)), mono)
        return np.repeat((np.clip(up, -1, 1) * 32767).astype(np.int16), 2).tobytes()
