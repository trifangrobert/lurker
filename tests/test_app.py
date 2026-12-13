import asyncio
import base64
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from lurker.agents import Answer
from lurker.app import App, split_message
from lurker.repos import RepoStore

CHAT = {"type": "chat", "guildId": "g", "channelId": "c", "messageId": "m", "userId": "u", "name": "Ana"}


class FakeBridge:
    def __init__(self):
        self.sent = []

    def send(self, cmd, **data):
        self.sent.append((cmd, data))

    def texts(self):
        return [d["text"] for c, d in self.sent if c == "send"]

    def spoken(self):
        return [base64.b64decode(d["pcm"]).decode() for c, d in self.sent if c == "play"]


class FakeAgent:
    def __init__(self):
        self.asked, self.closed, self.delay, self.error = [], False, 0, None
        self.repos, self.searches = [], True

    async def start(self, workspace): ...

    async def ask(self, question, repos, new_context="", on_search=None):
        self.asked.append((question, new_context))
        self.repos = repos
        if on_search and self.searches:
            await on_search()
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return Answer("It works.", "`a.py:1`")

    async def close(self):
        self.closed = True


class AppTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        cfg = SimpleNamespace(discord=SimpleNamespace(servers=["g"]), exclude=[], agent=None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.dir / "My-App")], check=True)
        self.store = RepoStore(self.dir / "repos.yaml", self.dir)
        self.bridge, self.agent = FakeBridge(), FakeAgent()
        self.stt = SimpleNamespace(transcribe=bytes.decode, synthesize=str.encode, set_repos=lambda n: None)
        self.app = App(cfg, self.bridge, self.stt, self.stt, self.store, lambda _: self.agent,
                       lambda repos, _: dict.fromkeys(repos, 1))
        self.events = asyncio.Queue()

        async def stream():
            while True:
                yield await self.events.get()
        self.task = asyncio.create_task(self.app.run(stream()))

        await self.emit({"type": "ready", "user": "lurker", "owner": "u", "guilds": [], "invite": ""})

    async def asyncTearDown(self):
        self.task.cancel()
        await asyncio.wait([self.task])

    async def emit(self, *events):
        for e in events:
            self.events.put_nowait(e)
            await asyncio.sleep(0.05)

    async def join(self):
        await self.emit({**CHAT, "text": "join"}, {"type": "joined", "channel": "General"})
        self.bridge.sent.clear()

    def speech(self, text, user="u"):
        return {"type": "speech", "userId": user, "name": user, "started": time.time(),
                "pcm": base64.b64encode(text.encode()).decode()}

    async def test_voice_question_gets_voice_and_chat(self):
        await self.join()
        await self.emit(self.speech("the worker reconnects"), self.speech("hey lurker, is that true?"))
        self.assertEqual(self.bridge.spoken(), ["Let me look.", "It works."])
        self.assertIn("`a.py:1`", self.bridge.texts()[0])
        self.assertIn("the worker reconnects", self.agent.asked[0][1])

    async def test_direct_answer_skips_let_me_look(self):
        await self.join()
        self.agent.searches = False
        await self.emit(self.speech("lurker, how are you?"))
        self.assertEqual(self.bridge.spoken(), ["It works."])

    async def test_add_and_remove_repo_mid_call(self):
        await self.join()
        await self.emit({**CHAT, "text": "add repo My-App"},
                        self.speech("lurker, what is it?"))
        self.assertIn("Added `my-app`", self.bridge.texts()[0])
        self.assertEqual(self.agent.repos, ["my-app"])
        self.assertEqual(list(RepoStore(self.dir / "repos.yaml", self.dir).available()), ["my-app"])  # saved
        await self.emit({**CHAT, "text": "remove repo my-app"}, self.speech("lurker, and now?"))
        self.assertEqual(self.agent.repos, [])

    async def test_add_repo_by_path_with_name(self):
        await self.emit({**CHAT, "text": f"add repo `{self.dir}/My-App` as api"}, {**CHAT, "text": "repos"})
        self.assertIn("`api`", self.bridge.texts()[-1])

    async def test_bad_repo_is_refused(self):
        await self.emit({**CHAT, "text": "add repo /nope"})
        self.assertIn("no git repository", self.bridge.texts()[0])

    async def test_only_owner_manages_repos(self):
        for text in ("add repo My-App", "remove repo my-app"):
            await self.emit({**CHAT, "userId": "other", "text": text})
            self.assertIn("Only my owner", self.bridge.texts()[-1])
        self.assertEqual(self.store.available(), {})

    async def test_chat_question_stays_in_chat(self):
        await self.join()
        await self.emit({**CHAT, "text": "what is this?"})
        self.assertEqual(self.bridge.spoken(), [])
        self.assertIn("It works.", self.bridge.texts()[0])

    async def test_only_new_lines_are_sent(self):
        await self.join()
        await self.emit(self.speech("first"), self.speech("lurker, one?"), self.speech("second"), self.speech("lurker, two?"))
        self.assertNotIn("first", self.agent.asked[1][1])
        self.assertIn("second", self.agent.asked[1][1])

    async def test_name_then_question(self):
        await self.join()
        await self.emit(self.speech("hey lurker"), self.speech("unrelated", user="other"), self.speech("what is it?"))
        self.assertEqual([q for q, _ in self.agent.asked], ["u asks: what is it?"])

    async def test_stop_cancels_and_next_question_has_full_context(self):
        await self.join()
        self.agent.delay = 60
        await self.emit(self.speech("first"), self.speech("lurker, slow one?"), self.speech("lurker stop"))
        self.assertEqual(self.bridge.sent[-1][0], "stop_audio")
        self.agent.delay = 0
        await self.emit(self.speech("lurker, quick one?"))
        self.assertIn("first", self.agent.asked[-1][1])
        self.assertIn("It works.", self.bridge.spoken())

    async def test_failure_is_reported_and_recovers(self):
        await self.join()
        self.agent.error = RuntimeError("boom")
        await self.emit(self.speech("lurker, one?"))
        self.assertIn("Sorry", self.bridge.texts()[-1])
        self.agent.error = None
        await self.emit(self.speech("lurker, two?"))
        self.assertIn("It works.", self.bridge.spoken())

    async def test_leaving_drops_everything(self):
        await self.join()
        await self.emit(self.speech("private"), {"type": "left"}, self.speech("late"))
        self.assertTrue(self.agent.closed)
        self.assertEqual(self.app._transcript, [])

    async def test_other_servers_are_ignored(self):
        await self.emit({**CHAT, "guildId": "x", "text": "what is this?"}, {**CHAT, "guildId": "x", "text": "join"})
        self.assertEqual((self.bridge.sent, self.agent.asked), ([], []))


class SplitTest(unittest.TestCase):
    def test_split(self):
        text = "\n".join(["word " * 50] * 30)
        parts = split_message(text)
        self.assertTrue(all(0 < len(p) <= 2000 for p in parts))
        self.assertEqual("".join(parts).split(), text.split())
        self.assertEqual(split_message("x" * 4001), ["x" * 2000, "x" * 2000, "x"])
