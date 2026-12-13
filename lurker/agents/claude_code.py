"""Runs Claude Code in the background, using the login already on this machine."""
import asyncio
import json
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

from lurker.agents import SYSTEM_PROMPT, Answer, build_prompt
from lurker.config import Config

log = logging.getLogger(__name__)

SEARCH_TOOLS = ("Read", "Grep", "Glob")

SCHEMA = {
    "type": "object",
    "properties": {"spoken": {"type": "string"}, "chat": {"type": "string"}},
    "required": ["spoken", "chat"],
    "additionalProperties": False,
}


class ClaudeCodeAgent:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg.agent
        self._repo_tools = {"command": sys.executable, "args": ["-m", "lurker.repo_tools", str(cfg.path)]}
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()

    async def start(self, workspace: Path) -> None:
        self._workspace = workspace
        cmd = [
            "claude", "--print", "--verbose",
            "--input-format", "stream-json", "--output-format", "stream-json",
            "--restricted", "--strict-mcp-config", "--disable-slash-commands",  # no commands, files confined to workspace
            "--mcp-config", json.dumps({"mcpServers": {"repo": self._repo_tools}}),
            "--tools", ",".join(SEARCH_TOOLS), "--allowedTools", ",".join((*SEARCH_TOOLS, "mcp__repo")),
            "--no-session-persistence",  # keep the call's transcript off disk
            "--system-prompt", SYSTEM_PROMPT,
            "--json-schema", json.dumps(SCHEMA),
        ]
        if self.cfg.model:
            cmd += ["--model", self.cfg.model]
        if self.cfg.effort:
            cmd += ["--effort", self.cfg.effort]
        # an API key in the environment would be billed instead of using the plan
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        self._proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=workspace, env=env, limit=16 * 1024 * 1024, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)

    async def ask(self, question: str, repos: list[str], new_context: str = "",
                  on_search: Callable[[], Awaitable[None]] | None = None) -> Answer:
        async with self._lock:
            if self._proc is None or self._proc.returncode is not None:
                await self.start(self._workspace)
            text = build_prompt(question, repos, new_context)
            try:
                return await asyncio.wait_for(self._turn(text, on_search), self.cfg.timeout_s)
            except BaseException:
                await self.close()  # a half-finished turn would leak into the next answer
                raise

    async def _turn(self, text: str, on_search: Callable[[], Awaitable[None]] | None) -> Answer:
        msg = {"type": "user", "message": {"role": "user", "content": text}}
        self._proc.stdin.write(json.dumps(msg).encode() + b"\n")
        await self._proc.stdin.drain()
        while line := await self._proc.stdout.readline():
            event = json.loads(line)
            if event["type"] == "system" and event.get("subtype") == "init":
                log.debug("tools=%s mcp=%s model=%s", event.get("tools"), event.get("mcp_servers"), event.get("model"))
            elif event["type"] == "assistant":
                for block in event["message"]["content"]:
                    if block["type"] == "tool_use":
                        log.debug("%s %s", block["name"], json.dumps(block["input"])[:200])
                        if on_search and block["name"].startswith((*SEARCH_TOOLS, "mcp__")):
                            await on_search()
                            on_search = None
            elif event["type"] == "result":
                out = event.get("structured_output")
                if event.get("is_error") or not out:
                    raise RuntimeError(f"Claude Code failed: {event.get('subtype')}: {event.get('result')}")
                return Answer(out["spoken"].strip(), out["chat"].strip())
        raise RuntimeError("Claude Code exited before answering")

    async def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc and proc.returncode is None:
            proc.kill()
            await proc.wait()
