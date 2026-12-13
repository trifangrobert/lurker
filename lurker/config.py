import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class AgentConfig:
    backend: str = "claude-code"
    model: str | None = None
    effort: str | None = None
    timeout_s: float = 120


@dataclass
class SttConfig:
    provider: str = "whisper-mlx"
    model: str = "mlx-community/whisper-large-v3-turbo"
    language: str = "auto"
    hint: str = ""


@dataclass
class TtsConfig:
    provider: str = "kokoro"
    voice: str = "af_bella"
    speed: float = 1.0


@dataclass
class DiscordConfig:
    servers: list[str] = field(default_factory=list)


@dataclass
class Config:
    agent: AgentConfig
    stt: SttConfig
    tts: TtsConfig
    discord: DiscordConfig
    projects_dir: Path
    exclude: list[str]
    path: Path

    @property
    def repos_file(self) -> Path:
        return self.path.parent / "repos.yaml"


def load_config(path: str | Path = "config.yaml") -> Config:
    if not Path(path).exists():
        sys.exit(f"No {path} here. Run from the lurker folder, after: cp config.example.yaml config.yaml")
    raw = yaml.safe_load(Path(path).read_text())
    discord = DiscordConfig(**raw.get("discord", {}))
    if not all(isinstance(s, str) for s in discord.servers):
        raise ValueError("discord.servers: put quotes around the ids")
    return Config(AgentConfig(**raw.get("agent", {})), SttConfig(**raw.get("stt", {})),
                  TtsConfig(**raw.get("tts", {})), discord,
                  Path(raw.get("projects_dir", "~")).expanduser(), raw.get("exclude", []), Path(path).resolve())
