"""Speech models. To add one, write a class with the same method and register it below."""
from typing import Protocol

from lurker.config import SttConfig, TtsConfig

STT_RATE = 16000
TTS_RATE = 48000


class SpeechToText(Protocol):
    def transcribe(self, pcm: bytes) -> str:
        """16 kHz mono s16le in, text out. Empty when there was no speech."""

    def set_repos(self, names: list[str]) -> None:
        """Names to expect in what people say."""


class TextToSpeech(Protocol):
    def synthesize(self, text: str) -> bytes:
        """Text in, 48 kHz stereo s16le out."""


def make_stt(cfg: SttConfig) -> SpeechToText:
    if cfg.provider == "whisper-mlx":
        from lurker.speech.whisper_mlx import WhisperMLX
        return WhisperMLX(cfg)
    raise ValueError(f"unknown stt provider: {cfg.provider!r}")


def make_tts(cfg: TtsConfig) -> TextToSpeech:
    if cfg.provider == "kokoro":
        from lurker.speech.kokoro import KokoroTTS
        return KokoroTTS(cfg)
    raise ValueError(f"unknown tts provider: {cfg.provider!r}")
