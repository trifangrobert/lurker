"""Ties it together: hears the call, notices when it's addressed, asks the agent, and replies."""
import asyncio
import base64
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Protocol

from lurker.agents import Agent, Answer, make_agent
from lurker.config import Config
from lurker.repos import WORKSPACE, RepoStore, sync_all
from lurker.speech import SpeechToText, TextToSpeech
from lurker.wake import is_stop, parse_wake

log = logging.getLogger(__name__)

DISCORD_LIMIT = 2000
FOLLOW_UP_S = 10  # after just "hey lurker", how long to wait for the question
HELP = """\
**Ask me something**
In a call: say `hey lurker` and your question
In chat: `@lurker` and your question

**Calls**
`@lurker join`: join your voice channel
`@lurker leave`: leave and forget the conversation
`@lurker stop`: cancel the current answer (or say "lurker, stop")
`@lurker debug`: show or hide everything I hear

**Repos**
`@lurker repos`: list what I can read
`@lurker add repo <name or path>`: add one (owner only)
`@lurker add repo <name or path> as <short name>`: add it under another name (owner only)
`@lurker remove repo <name>`: remove one (owner only)"""
ADD_REPO = re.compile(r"add\s+(?:the\s+)?repo(?:sitory)?\s+(.+?)(?:\s+as\s+(\S+))?", re.I | re.S)
REMOVE_REPO = re.compile(r"(?:remove|delete)\s+(?:the\s+)?repo(?:sitory)?\s+(\S+)", re.I)


class Bridge(Protocol):
    def send(self, cmd: str, **data) -> None: ...


@dataclass
class Question:
    name: str
    text: str
    channel: str | None
    reply_to: str | None = None  # set for chat questions, which get a chat-only answer

    @property
    def by_voice(self) -> bool:
        return self.reply_to is None


def split_message(text: str, limit: int = DISCORD_LIMIT) -> list[str]:
    parts = []
    while len(text) > limit:
        cut = max(text.rfind("\n", 1, limit), 0) or max(text.rfind(" ", 1, limit), 0) or limit
        parts.append(text[:cut])
        text = text[cut:].lstrip()
    return [*parts, text] if text else parts


class App:
    def __init__(self, cfg: Config, bridge: Bridge, stt: SpeechToText, tts: TextToSpeech, repos: RepoStore,
                 make_agent=make_agent, sync=sync_all) -> None:
        self.cfg, self.bridge, self.stt, self.tts = cfg, bridge, stt, tts
        self._repos, self._make_agent, self._sync = repos, make_agent, sync
        self._sync_lock = asyncio.Lock()
        self._owner: str | None = None
        self.stt.set_repos(list(repos.available()))
        # one thread each: the models aren't safe to call in parallel, and this keeps sentences in order
        self._stt_pool, self._tts_pool = ThreadPoolExecutor(1), ThreadPoolExecutor(1)
        self._speech: asyncio.Queue[dict] = asyncio.Queue()
        self._questions: asyncio.Queue[Question] = asyncio.Queue()
        self._answering: asyncio.Task | None = None
        self._channel: str | None = None  # text channel of the current call
        self._join_request: dict | None = None
        self._reset()

    def _reset(self) -> None:
        self._agent: Agent | None = None
        self._transcript: list[tuple[str, str]] = []  # memory only, never saved
        self._sent = 0  # how much of it the agent has seen
        self._debug = False
        self._waiting: tuple[str, float] | None = None  # who said just "hey lurker", and until when

    async def run(self, events) -> None:
        workers = [asyncio.create_task(self._hear()), asyncio.create_task(self._answer())]
        try:
            async for event in events:
                try:
                    await self.handle(event)
                except Exception:
                    log.exception("failed to handle %s", event.get("type"))
        finally:
            for w in workers:
                w.cancel()
            await self._end()

    # --- events from Discord ---

    async def handle(self, e: dict) -> None:
        match e["type"]:
            case "ready":
                log.info("online as %s", e["user"])
                self._owner = e["owner"]
                allowed = [g["name"] for g in e["guilds"] if g["id"] in self.cfg.discord.servers]
                log.info("answering in: %s", ", ".join(allowed) or "no servers yet")
                for g in e["guilds"]:
                    self._check_server(g)
                if not e["guilds"]:
                    log.info("add me to a server: %s", e["invite"])
            case "guild":
                self._check_server(e)
            case "joined":
                log.info("joined %s", e["channel"])
                await self._joined()
            case "join_failed":
                self._reply(self._join_request, e["reason"])
            case "left":
                log.info("left the call, transcript dropped")
                await self._end()
            case "speech":
                if self._channel:
                    self._speech.put_nowait(e)
            case "chat":
                await self._chat(e)

    def _check_server(self, g: dict) -> None:
        if g["id"] not in self.cfg.discord.servers:
            log.warning('ignoring server "%s". To allow it, add "%s" to discord.servers in config.yaml', g["name"], g["id"])

    async def _chat(self, e: dict) -> None:
        if e["guildId"] not in self.cfg.discord.servers:
            return
        text = e["text"].strip()
        if m := ADD_REPO.fullmatch(text):
            return await self._add_repo(e, m[1].strip("`'\"<> "), m[2])
        if m := REMOVE_REPO.fullmatch(text):
            return await self._remove_repo(e, m[1].strip("`'\"<>"))
        match text.lower().strip(" .!\\"):
            case "join":
                self._join_request = e
                self.bridge.send("join", guildId=e["guildId"], userId=e["userId"])
            case "leave":
                self._reply(e, "Bye!" if self._channel else "I'm not in a call.")
                self.bridge.send("leave")
            case "debug":
                if not self._channel:
                    return self._reply(e, "I'm not in a call. Mention me with `join` first.")
                self._debug = not self._debug
                self._channel = e["channelId"]
                self._reply(e, "Debug on: I'll post everything I hear here." if self._debug else "Debug off.")
            case "repos" | "list repos":
                names = ", ".join(f"`{n}`" for n in self._repos.available())
                self._reply(e, f"I can read: {names}" if names else "No repos yet. My owner can add one with `add repo <path>`.")
            case "" | "help":
                self._reply(e, HELP)
            case _ if is_stop(text):
                await self.stop()
                self._reply(e, "Stopped.")
            case _:
                self._questions.put_nowait(Question(e["name"], text, e["channelId"], e["messageId"]))

    async def _add_repo(self, e: dict, where: str, name: str | None) -> None:
        if e["userId"] != self._owner:
            return self._reply(e, "Only my owner can add repos.")
        try:
            name = self._repos.add(where, name)
        except ValueError as err:
            return self._reply(e, f"I couldn't add that: {err}.")
        self.bridge.send("typing", channelId=e["channelId"])
        copied = await self._sync_repos()
        self._reply(e, f"Added `{name}` ({copied.get(name, 0)} files). Everyone in this server can now ask about it.")

    async def _remove_repo(self, e: dict, name: str) -> None:
        if e["userId"] != self._owner:
            return self._reply(e, "Only my owner can remove repos.")
        try:
            self._repos.remove(name)
        except ValueError as err:
            return self._reply(e, f"{err}.")
        await self._sync_repos()
        self._reply(e, f"Removed `{name}` and deleted my copy. Your original is untouched. "
                    "I may still remember parts I've read until I leave the call.")

    async def _sync_repos(self) -> dict[str, int]:
        async with self._sync_lock:
            repos = self._repos.available()
            self.stt.set_repos(list(repos))
            return await asyncio.to_thread(self._sync, repos, self.cfg.exclude)

    async def _joined(self) -> None:
        await self._end()
        self._channel = self._join_request["channelId"]
        self._reply(self._join_request, "I'm in. I'm transcribing this call on this computer, and the transcript goes "
                    "to my coding agent when someone asks me something. Say `hey lurker` and a question, or mention "
                    "me with `help`.")
        await self._get_agent()  # so the first question doesn't wait for it to start
        await self._say("Hi, I'm lurker. Say hey lurker when you need me.")

    async def _end(self) -> None:
        await self.stop()
        self._channel = None
        while not self._speech.empty():
            self._speech.get_nowait()
        if self._agent:
            await self._agent.close()
        self._reset()

    async def stop(self) -> None:
        """Cut lurker off: the current answer, any waiting questions, and the audio."""
        while not self._questions.empty():
            self._questions.get_nowait()
        if self._answering and not self._answering.done():
            self._answering.cancel()
            await asyncio.wait([self._answering])
        self._waiting = None
        self.bridge.send("stop_audio")

    # --- hearing ---

    async def _hear(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            e = await self._speech.get()
            try:
                t = time.time()
                text = await loop.run_in_executor(self._stt_pool, self.stt.transcribe, base64.b64decode(e["pcm"]))
                log.debug("transcribed in %.2fs", time.time() - t)
                if text and self._channel:
                    await self._heard(e["userId"], e["name"], text, e["started"])
            except Exception:
                log.exception("could not process speech")

    async def _heard(self, user: str, name: str, text: str, started: float) -> None:
        self._transcript.append((name, text))
        if self._debug:
            self._post(self._channel, f"`heard` **{name}:** {text}")
        question = parse_wake(text)
        if question is None and self._waiting and self._waiting[0] == user and started < self._waiting[1]:
            question = text
        if question is None:
            return
        if not question:
            self._waiting = (user, time.time() + FOLLOW_UP_S)
            return await self._say("Yes?")
        self._waiting = None
        if is_stop(question):
            return await self.stop()
        self._questions.put_nowait(Question(name, question, self._channel))

    # --- answering ---

    async def _answer(self) -> None:
        while True:
            q = await self._questions.get()
            self._answering = asyncio.create_task(self._answer_one(q))
            await asyncio.wait([self._answering])
            if not self._answering.cancelled() and (err := self._answering.exception()):
                log.error("answer failed: %r", err)
                self._post(q.channel, "Sorry, I couldn't answer that: something went wrong on my side.", q.reply_to)
                if q.by_voice:
                    await self._say("Sorry, something went wrong.")

    async def _answer_one(self, q: Question) -> None:
        t = time.time()
        if not q.by_voice:
            self.bridge.send("typing", channelId=q.channel)
        repos = list(await self._sync_repos())
        agent = await self._get_agent()
        upto = len(self._transcript)
        context = self._context(upto)
        try:
            answer: Answer = await agent.ask(
                f"{q.name} asks: {q.text}", repos, context, self._say_looking if q.by_voice else None)
        except BaseException:
            self._sent = 0  # the agent starts over, so it needs the whole call again
            raise
        self._sent = upto
        self._transcript.append(("lurker", answer.spoken))
        log.info("answered a %s question in %.1fs", "voice" if q.by_voice else "chat", time.time() - t)
        if q.by_voice:
            await self._say(answer.spoken)
        header = f"> **{q.name}:** {q.text}\n" if q.by_voice else ""
        self._post(q.channel, f"{header}{answer.spoken}\n\n{answer.chat}".strip(), q.reply_to)

    def _context(self, upto: int) -> str:
        # an agent that is keeping up already knows its own answers
        return "\n".join(f"{who}: {text}" for who, text in self._transcript[self._sent:upto]
                         if who != "lurker" or self._sent == 0)

    async def _get_agent(self) -> Agent:
        if self._agent is None:
            WORKSPACE.mkdir(parents=True, exist_ok=True)
            agent = self._make_agent(self.cfg)
            await agent.start(WORKSPACE)
            self._agent = agent
        return self._agent

    # --- replying ---

    async def _say(self, text: str) -> None:
        if not self._channel:
            return
        pcm = await asyncio.get_running_loop().run_in_executor(self._tts_pool, self.tts.synthesize, text)
        self.bridge.send("play", pcm=base64.b64encode(pcm).decode())

    async def _say_looking(self) -> None:
        await self._say("Let me look.")

    def _post(self, channel: str | None, text: str, reply_to: str | None = None) -> None:
        for part in split_message(text):
            self.bridge.send("send", channelId=channel, text=part, replyTo=reply_to)
            reply_to = None

    def _reply(self, e: dict, text: str) -> None:
        self._post(e["channelId"], text, e["messageId"])
