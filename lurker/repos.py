"""Which repos lurker knows, and their filtered copies. The agent only sees the copies, never the originals."""
import logging
import re
import shutil
import subprocess
from fnmatch import fnmatch
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

WORKSPACE = Path("~/Library/Caches/lurker/workspace").expanduser()
MAX_FILE_BYTES = 2_000_000

# Second line of defence: literal secrets inside ordinary files are masked in the copy.
_SECRETS = re.compile(
    rb"""(?ix)
    (?P<keep> (?:api[_-]?key|secret|token|passw(?:or)?d)\w* ['"]? \s* [:=] \s* ['"] ) [A-Za-z0-9_\-+/=.]{12,} (?=['"])
    | (?P<hook> discord(?:app)?\.com/api/webhooks/ ) [0-9]+/[\w-]+
    | (?P<url> ://[^/\s:@{}'"]+: ) [^@\s{}'"]{6,} (?=@)
    | -----BEGIN\ [A-Z ]*PRIVATE\ KEY-----.*?-----END\ [A-Z ]*PRIVATE\ KEY-----
    """, re.DOTALL)


def mask_secrets(data: bytes) -> bytes:
    if b"\0" in data[:8000]:
        return data
    return _SECRETS.sub(lambda m: (m["keep"] or m["hook"] or m["url"] or b"") + b"<hidden>", data)


def is_excluded(rel: str, patterns: list[str]) -> bool:
    parts = [p.lower() for p in Path(rel).parts]
    return ".git" in parts or any(fnmatch(part, pat.lower()) for part in parts for pat in patterns)


class RepoStore:
    """The repos people added, saved as name -> path."""

    def __init__(self, file: Path, projects_dir: Path) -> None:
        self._file, self._projects_dir = file, projects_dir
        saved = yaml.safe_load(file.read_text()) if file.exists() else None
        self._all = {name: Path(p) for name, p in (saved or {}).items()}

    def available(self) -> dict[str, Path]:
        found = {name: p for name, p in self._all.items() if (p / ".git").exists()}
        for name in self._all.keys() - found.keys():
            log.warning("skipping %s: no git repository at %s", name, self._all[name])
        return found

    def add(self, where: str, name: str | None = None) -> str:
        """Add a repo by path, or by folder name inside projects_dir. Returns its name."""
        path = Path(where).expanduser()
        path = (path if path.is_absolute() else self._projects_dir / path).resolve()
        if not (path / ".git").exists():
            raise ValueError(f"there's no git repository at `{path}`")
        name = (name or path.name).lower()
        if not re.fullmatch(r"\w[\w.-]*", name):
            raise ValueError(f"`{name}` can't be used as a name, so add ` as <name>` at the end")
        if self._all.get(name, path) != path:
            raise ValueError(f"`{name}` is already `{self._all[name]}`, so add ` as <name>` to pick another name")
        self._all[name] = path
        self._save()
        return name

    def remove(self, name: str) -> None:
        if name.lower() not in self._all:
            raise ValueError(f"I don't have a repo called `{name}`")
        del self._all[name.lower()]
        self._save()

    def _save(self) -> None:
        self._file.write_text(yaml.safe_dump({name: str(p) for name, p in self._all.items()}))


def sync_repo(name: str, source: Path, exclude: list[str], workspace: Path = WORKSPACE) -> int:
    """Bring the copy up to date, including uncommitted edits. Returns the number of files in it."""
    listed = subprocess.run(
        ["git", "-C", str(source), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True, capture_output=True).stdout.decode().split("\0")
    dest = workspace / name
    wanted: set[Path] = set()
    for rel in filter(None, listed):
        src = source / rel
        # a symlink could lead to an excluded file, so neither the file nor its folders may be one
        if (is_excluded(rel, exclude) or not src.is_file() or src.resolve() != source.resolve() / rel
                or src.stat().st_size > MAX_FILE_BYTES):
            continue
        out = dest / rel
        wanted.add(out)
        data = mask_secrets(src.read_bytes())
        if not out.is_file() or out.read_bytes() != data:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
    for old in list(dest.rglob("*")) if dest.exists() else []:
        if old.is_file() and old not in wanted:
            old.unlink()
    return len(wanted)


def sync_all(repos: dict[str, Path], exclude: list[str], workspace: Path = WORKSPACE) -> dict[str, int]:
    workspace.mkdir(parents=True, exist_ok=True)
    for old in workspace.iterdir():
        if old.name not in repos:
            shutil.rmtree(old) if old.is_dir() else old.unlink()
    return {name: sync_repo(name, src, exclude, workspace) for name, src in repos.items()}
