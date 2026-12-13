# lurker: plan

A bot that sits in a Discord voice call, follows the conversation, and when invoked
("Hey lurker", or an `@lurker` chat message) answers questions about a codebase using
a coding agent of your choice (Claude Code, Codex, a local model, ...).

It's a fun open-source project, first used by two people on calls about their own
projects. Everything should be free to run and work on a Mac.

**Status (2026-12-13):** milestones 1-4 are built and work in a real Discord call, along with
read-only git and GitHub questions. Next: a longer call with two people. Setup is in `README.md`,
and `config.example.yaml` is the source of truth for settings, replacing the sketch below.

## Decisions so far
- **Name:** lurker, always lowercase. Wake phrase "hey lurker", chat prefix `@lurker`.
- **Meeting layer: Discord,** where bots are officially supported. A small Node bridge uses
  discord.js, whose voice library can decrypt incoming audio (Discord has required
  end-to-end encrypted calls since March 2026). It gets each speaker's audio separately.
  - **Not using Google Meet:** it refused joinly's browser as a guest, and Google is shutting
    down the Meet Media API on Jan 15, 2027.
  - **Not using Recall.ai:** it's paid.
- **Speech runs natively on the Mac's GPU:** Whisper through MLX, voice through Kokoro.
- **Languages:** people speak Romanian, English, or both in one sentence. lurker always
  replies in English, by voice and in chat.
- **Replies:**
  - Asked by voice: a short spoken answer, plus file paths, line numbers and code in chat.
  - Asked with `@lurker`: chat only, so it doesn't interrupt.
- **Context:** the agent gets the whole call so far, and only new lines after the first
  question. Nothing goes to the agent until someone asks something.
- **Everything is swappable in config:** speech to text, voice, agent and repos.
- **Language and license:** Python, MIT.

- **Repos are managed from chat,** not in config: `@lurker add repo <path or name> [as name]`,
  `remove repo <name>`, `repos`. Only the bot's owner can add or remove them, because everyone in
  the server can then ask about them. Saved in `repos.yaml`, which git ignores.
- **"Let me look" is only said when the agent starts searching files.** Otherwise it just answers.

- **Git and GitHub are read-only.** The agent gets lurker's own small MCP server
  (`lurker/repo_tools.py`) instead of the general GitHub one, which could merge, comment, and see
  every repo on the account. It uses the machine's `gh` login, covers only added repos, and hides
  excluded files and masked secrets in old commits and diffs too.

## Architecture
```
Discord <-> bridge (Node) <-> lurker (Python: speech, triggers, agent) <-> coding agent <-> repo copy
```
1. **Ingest:** each speaker's audio is cut at pauses and transcribed. Chat messages arrive as
   events. Keep the bridge thin, so another meeting platform could replace it.
2. **Trigger:** "hey lurker" in the transcript (accept close matches, because it will be
   misheard) or an `@lurker` mention in chat.
3. **Agent:** one session per call, so follow-ups work. It uses the existing CLI login.
4. **Reply:** acknowledge right away ("let me look"), then answer. Longer tasks, such as
   reading a whole repo, run in the background while people keep talking.

## Agent adapter
```python
class Agent:
    async def start(self, repos: list[Repo]) -> None: ...
    async def ask(self, question: str, new_context: str) -> Answer: ...
    async def close(self) -> None: ...

class Answer:
    spoken: str   # one or two sentences, no paths or code
    chat: str     # details, split to fit Discord's 2,000-character limit
```

| Backend     | Notes                                                        |
|-------------|--------------------------------------------------------------|
| claude-code | First backend. Uses the existing Claude login, no token.      |
| codex       | Next.                                                        |
| ollama      | Local. Also needs a tool loop so the model can search files.  |

**Shared prompt:** "You are lurker, answering in a live call. Be brief. Reply in English.
Cite file paths and line numbers. The transcript is automatic and may garble names, so
check them against the code."

## Config
```yaml
name: lurker
wake_phrase: "hey lurker"
chat_prefix: "@lurker"
spoken_language: ro          # or en, or auto, depending on the live test

stt: { provider: whisper, model: large-v3-turbo }
tts: { provider: kokoro, voice: af_bella }

agent:
  backend: claude-code       # later: codex, ollama
  timeout_s: 60
  background_timeout_s: 300

context:
  mode: full                 # later: notes

repos:                       # lurker can only see what's listed here
  signal-swing: ~/Projects/signal-swing
default_repo: signal-swing

exclude:                     # never copied, even when tracked by git
  - ".git"
  - ".env*"
  - "*credentials*"
  - "*secret*"
  - "*.pem"
  - "*.key"
  - "*.log"
```

Any other speech or voice model, such as Piper for a Romanian voice, needs a small adapter.

## Security and privacy
- The agent can read and search, but not edit files or run commands.
- It reads a filtered copy of each listed repo, refreshed before each question so it sees
  uncommitted edits. Excluding only git-ignored files isn't enough: repos often have
  tracked files with names like `credentials.py`.
- lurker keeps transcripts in memory only and drops them after the call. Check that the
  agent CLI doesn't save its own session logs, or turn that off.
- It posts a message when it joins, saying that it's listening and how to ask.
- The bot token stays in an ignored `.env` file. The speech server listens on `127.0.0.1`
  only.

## Risks
- **Receiving voice on Discord isn't well documented,** and encryption changes have broken it
  in several libraries before.
- **Mixed Romanian and English** may be transcribed badly in real speech.
- **Whisper invents text from silence or noise,** which could trigger lurker by accident. Quiet
  and doubtful clips are dropped.
- **Garbled code names:** typed questions are safer for exact identifiers.
- **Answer speed:** expect roughly 5-30 seconds.
- **Plan limits:** questions count toward the Claude plan's usage.

## Milestones
1. **Discord test, no coding agent:** join, hear, transcribe, speak, and reply in chat.
2. **Answers without a call:** a command-line script that takes a question, a repo and a
   sample transcript, and returns the spoken and chat parts.
3. **Chat:** `@lurker` in a real call, with the transcript as context. First usable version.
4. **Voice:** wake phrase, spoken acknowledgement, short spoken answers.
5. **More backends:** codex, then ollama.
6. **Later:**
   - Notes mode: the last few minutes word for word, plus running notes on the rest,
     written by a local model. Useful for long calls and small models.
   - End-of-call recap.
   - Romanian voice.
   - Running on a VM.

## Test findings
Offline, 2026-12-13, M4 Pro, joinly in Docker, synthetic speech only (not real accuracy):
- `large-v3-turbo` got far more of the mixed Romanian and English right than `base` or
  `small`. It processed an 18 s clip in 3.7 s.
- Each utterance costs about 3 s however short it is, so a run of quick replies can fall
  behind the call. `small`, or speech to text on the Mac's GPU, are the fallbacks.
- With the language set to `ro`, English still came out as English. Auto-detect took twice
  as long and wrote one short Romanian phrase in Cyrillic, so start with `ro`.
- The wake phrase is fragile: "Hei lurker" was dropped entirely from one of three clips.
- With `ro`, joinly falls back to an English Kokoro voice, as hoped.

Live, 2026-12-13, three Meet links, joinly as an anonymous guest: **never got in.**
- Meet now shows "Continue as guest" before the name field, which joinly (image from
  2026-09-01) doesn't handle. Clicking that button first fixes this step.
- Even so, Meet sometimes showed "You can't join this video call" instead. The same link
  gave the guest page on some attempts and the refusal on others, and a person could join
  one of these meetings as a guest from an incognito window. The likely cause is Google's
  bot check, though the page doesn't say so.
- On a third link, it entered its name and pressed "Ask to join", and Meet refused it within
  seconds, too fast for the host to have answered. An earlier attempt that failed after the
  same step probably ended the same way.
- Hearing, speaking and chat in a real call are still untested.
- Not doing: disguising the browser to get past Google's checks.

Offline, 2026-12-13, test bot's speech on the Mac's GPU:
- `large-v3-turbo` takes about 0.4 s per short utterance, instead of 3 s in Docker, and caught
  the wake phrase in all three synthetic clips.

Live on Discord, 2026-12-13, one person speaking mostly English: **the voice path works.**
- It joined, spoke, heard and transcribed speech, and replied to chat mentions.
- Text was ready about 0.45 s after the 0.7 s pause that ends a sentence.
- "Hey lurker" was transcribed as "A Lurker." and "Lurker.", so the trigger now accepts the
  name near the start of a sentence, with or without "hey".
- Still untested: Romanian, two people talking at once, and long calls.

Answering, 2026-12-13, signal-swing, Claude Code with Sonnet at low effort:
- Seven test questions took 1.4 to 10.3 s, including a Romanian one that relied on the
  transcript.
- It couldn't read outside its copy, and correctly said it had no credentials files or other
  repos.

Whole app, 2026-12-13, simulated call with synthetic voices, real speech models and Claude:
- "Is that true?" was answered correctly from what someone else had just said in Romanian.
- Whisper dropped "Lurker" from sentences like "Lurker, explain...". Giving it an example
  sentence as a hint fixed that: 25 of 25 caught, against 11 of 15 with no hint.
- After "lurker stop", the agent restarts and gets the whole transcript again, so it still
  knows what was said.

## Open questions
- Is Whisper good enough on real mixed speech?
- Is "hey lurker" recognized reliably in Romanian speech?
