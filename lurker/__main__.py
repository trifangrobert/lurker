"""Start lurker: python -m lurker"""
import argparse
import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
from pathlib import Path

from lurker.app import App
from lurker.config import load_config
from lurker.repos import RepoStore
from lurker.speech import make_stt, make_tts

log = logging.getLogger("lurker")
BRIDGE = Path(__file__).parent.parent / "bridge"


class NodeBridge:
    """The Discord side, running as a child process."""

    async def start(self, token: str) -> None:
        self._proc = await asyncio.create_subprocess_exec(
            "node", "bridge.mjs", cwd=BRIDGE, env={**os.environ, "DISCORD_TOKEN": token},
            limit=256 * 1024 * 1024, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)

    def send(self, cmd: str, **data) -> None:
        if not self._proc.stdin.is_closing():
            self._proc.stdin.write(json.dumps({"cmd": cmd, **data}).encode() + b"\n")

    async def events(self):
        while line := await self._proc.stdout.readline():
            yield json.loads(line)

    async def close(self) -> None:
        self._proc.stdin.close()
        try:
            await asyncio.wait_for(self._proc.wait(), 5)
        except TimeoutError:
            self._proc.kill()


def read_token(path: Path) -> str:
    # read here instead of exporting it, so the coding agent never has it in its environment
    if path.exists():
        for line in path.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "DISCORD_TOKEN" and value.strip():
                return value.strip().strip("'\"")
    sys.exit(f"Put DISCORD_TOKEN=... in {path}")


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", type=Path, default=Path("config.yaml"))
    ap.add_argument("-v", "--verbose", action="store_true", help="show timings and which files the agent reads")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    log.setLevel(logging.DEBUG if args.verbose else logging.INFO)

    cfg = load_config(args.config)
    home = args.config.resolve().parent
    token = read_token(home / ".env")
    repos = RepoStore(cfg.repos_file, cfg.projects_dir)
    if not (BRIDGE / "node_modules").exists():
        sys.exit("Run this once first: cd bridge && npm install")
    log.info("loading speech models...")
    bridge = NodeBridge()
    app = App(cfg, bridge, make_stt(cfg.stt), make_tts(cfg.tts), repos)
    await bridge.start(token)
    task = asyncio.create_task(app.run(bridge.events()))
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, task.cancel)
    try:
        with contextlib.suppress(asyncio.CancelledError):
            await task
            log.error("the Discord bridge stopped")
    finally:
        await bridge.close()


if __name__ == "__main__":
    asyncio.run(main())
