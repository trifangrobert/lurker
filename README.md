# lurker

A bot that sits in your Discord voice call, follows the conversation, and answers questions about
your code.

> **You:** I think the worker reconnects by itself now.
> **Friend:** Hey lurker, is that true?
> **lurker:** Let me look. ... Yes, it retries with backoff and resumes where it left off.

It says the short answer out loud and posts the details in chat, with files and line numbers. It
also knows your git history and GitHub: "who's working on what?", "what does the latest PR change?"

Speech recognition and the voice run on your Mac. Answers come from
[Claude Code](https://claude.com/claude-code), using the plan you're logged in with.

## What you need

- A Mac with Apple Silicon (speech recognition uses its GPU)
- conda or mamba, for example [Miniforge](https://github.com/conda-forge/miniforge)
- [Node.js](https://nodejs.org) 22.12 or newer
- [Claude Code](https://claude.com/claude-code), logged in: run `claude` once
- [GitHub CLI](https://cli.github.com), logged in with `gh auth login`. Optional: only needed for
  questions about pull requests, issues and who's working on what

## Setup

### 1. Install

```sh
git clone https://github.com/trifangrobert/lurker.git
cd lurker
mamba env create -f environment.yml   # or: conda env create -f environment.yml
(cd bridge && npm install)
cp .env.example .env
cp config.example.yaml config.yaml
```

### 2. Create the Discord bot

1. In the [Discord Developer Portal](https://discord.com/developers/applications), click
   **New Application** and name it `lurker`.
2. On the **Bot** page, click **Reset Token** and copy the token. No privileged intents are needed.
3. Paste it in `.env`, after `DISCORD_TOKEN=`. Never share or commit it.

### 3. Start it and add it to your server

```sh
conda activate lurker
python -m lurker
```

The first start downloads about 2 GB of speech models.

1. lurker prints an invite link. Open it and add the bot to your server.
2. lurker then prints your server's id. Add it to `config.yaml`, with the quotes:
   ```yaml
   discord:
     servers: ["123456789012345678"]
   ```
3. Stop lurker with Ctrl+C and start it again.

It ignores every server not on that list, so nobody else can ask about your code.

### 4. Try it

In Discord, join a voice channel, then type in a text channel:

```
@lurker add repo ~/Projects/my-project
@lurker join
```

Then say *"Hey lurker, what does my-project do?"*

Pick the bot from the `@` suggestions, not the role with the same name. To hide the role, rename it
in **Server Settings → Roles**.

## Commands

| In Discord | What it does |
|---|---|
| "Hey lurker, ..." in the call | Answers out loud, with details in chat |
| "Hey lurker", then your question | Same, in two steps |
| "Lurker, stop" or `@lurker stop` | Cancels the current answer |
| `@lurker` and a question | Answers in chat only, even outside a call |
| `@lurker join` / `leave` | Joins your voice channel / leaves and forgets the conversation |
| `@lurker debug` | Shows or hides everything it hears |
| `@lurker repos` | Lists the repos it can read |
| `@lurker add repo <name or path>` | Adds a git repo. A bare name is looked up in `projects_dir` |
| `@lurker add repo <name or path> as <short name>` | Same, under a name that's easier to say |
| `@lurker remove repo <name>` | Removes it and deletes lurker's copy, not your original |
| `@lurker help` | Lists the commands |

Only the bot's owner (whoever created it in the Developer Portal) can add or remove repos.

You can also ask without Discord, which is handy for testing:

```sh
python -m lurker.ask "what does my-project do?" "and who worked on it last?"
```

## Settings

Everything is in `config.yaml`, with comments. Restart lurker after changing it. Worth knowing:

- **`agent.model` and `agent.effort`:** Sonnet at low effort keeps answers quick.
- **`stt.language`:** the main language you speak. `ro` also handles English mixed in. `auto` is slower.
- **`stt.hint`:** an example of what people say to lurker, which helps it catch its own name. Write
  it in your language.
- **`tts.voice`:** any [Kokoro voice](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md).
  lurker always answers in English.

## Privacy and safety

- **Everyone in your server can ask about every repo you add,** including its issues and pull
  requests.
- Audio is transcribed on your Mac and never saved. Transcripts stay in memory until lurker leaves.
- When someone asks a question, the conversation so far and the code it reads go to Claude. Tell
  people on the call.
- Claude can read and search, and nothing else: no editing, running commands, merging or commenting.
- It reads a filtered copy of each repo, without git-ignored files or anything matching `exclude`
  in `config.yaml`. Text that looks like a password or key is masked, but that can miss some, so
  don't rely on it for repos with hard-coded secrets.

## How it works

```
Discord <-> bridge/ (Node) <-> lurker/ (Python) <-> Claude Code <-> filtered copies of your repos
                                   |                      |
                            Whisper and Kokoro     read-only git and GitHub tools
```

| File | Job |
|---|---|
| `bridge/bridge.mjs` | Talks to Discord: audio in and out, chat. Holds no logic |
| `lurker/app.py` | Runs the call: transcript, commands, questions, replies |
| `lurker/wake.py` | Spots "hey lurker", even when it's misheard |
| `lurker/speech/` | Speech to text and text to speech |
| `lurker/agents/` | The coding agent, and what it's told |
| `lurker/repos.py` | The saved repos and their filtered copies |
| `lurker/repo_tools.py` | Read-only git and GitHub tools for the agent |

Each sentence is transcribed when the speaker pauses. If it's addressed to lurker, Claude gets the
question along with whatever was said since the last one. One Claude session lasts the whole call,
so follow-ups work.

**To swap a model,** add a class next to the existing one in `lurker/speech/` or `lurker/agents/`,
and register it in that folder's `__init__.py`.

Files outside this folder:

- `~/Library/Caches/lurker/`: the repo copies and the voice model. Safe to delete.
- `~/.cache/huggingface/`: the Whisper model, shared with other apps.

Background and decisions, including why this isn't on Google Meet, are in
[lurker-plan.md](lurker-plan.md).

## When something's wrong

| Problem | Try |
|---|---|
| It ignores you in the call | `@lurker debug` shows what it heard. Start the sentence with "hey lurker" |
| It ignores `@lurker` in chat | Pick the bot, not the role. Check the server's id is in `config.yaml` |
| It answers twice | Two copies are running. Find them with `pgrep -fl "m lurker"` |
| Answers are outdated | It reads your local clone, so run `git pull` there |
| No pull requests or issues | Check `gh auth status`, and that the repo's `origin` is on GitHub |
| Answers fail | Run `claude` to check you're logged in and within your plan's limits |
| You need more detail | Start it with `python -m lurker -v` |

## Tests

```sh
python -m unittest discover -s tests
```
