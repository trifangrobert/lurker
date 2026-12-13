"""Ask questions without a call: python -m lurker.ask "question" ["follow-up" ...] [--transcript FILE]"""
import argparse
import asyncio
import logging
import time
from pathlib import Path

from lurker.agents import make_agent
from lurker.config import load_config
from lurker.repos import WORKSPACE, RepoStore, sync_all


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("questions", nargs="+")
    ap.add_argument("--transcript", type=Path)
    ap.add_argument("--config", type=Path, default=Path("config.yaml"))
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(format="  . %(message)s")
    logging.getLogger("lurker").setLevel(logging.DEBUG if args.verbose else logging.WARNING)

    cfg = load_config(args.config)
    repos = RepoStore(cfg.repos_file, cfg.projects_dir).available()
    context = args.transcript.read_text() if args.transcript else ""
    agent = make_agent(cfg)

    async def on_search() -> None:
        print(f"\n[{time.time() - t:.1f}s] Let me look.", end="")

    t = time.time()
    print(f"copied {sync_all(repos, cfg.exclude)} in {time.time() - t:.1f}s")
    await agent.start(WORKSPACE)
    try:
        for q in args.questions:
            sync_all(repos, cfg.exclude)
            t = time.time()
            a = await agent.ask(q, list(repos), context, on_search)
            context = ""
            print(f"\nQ: {q}\n[{time.time() - t:.1f}s] SPOKEN: {a.spoken}\nCHAT:\n{a.chat}")
    finally:
        await agent.close()


if __name__ == "__main__":
    asyncio.run(main())
