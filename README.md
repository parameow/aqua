# aqua

A personal AI agent that lives on your computer, in its own app window or in your terminal. It runs commands, reads and edits files and searches
the web for you. It remembers who you are between sessions and writes itself reusable skills as it
learns how to do things. Inspired by Nous Research's Hermes Agent; built on Claude.

## Install

### Windows

Open PowerShell (press the Windows key, type `powershell`, press Enter), paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/parameow/aqua/claude/aqua-agent-v1/install.ps1 | iex
```

It installs Python if you don't have it, sets up aqua in `%USERPROFILE%\aqua` and adds the `aqua`
command. Then it asks how aqua should run:

1. **Free, on your PC, with Ollama** (the default): installs [Ollama](https://ollama.com), downloads
   a model that fits your PC's memory (`qwen3:8b`, or `qwen3:4b` under 12 GB of RAM), and sets aqua
   to use it. No account or API key.
2. **Claude**: asks for your Anthropic API key (pay-as-you-go, from platform.claude.com).

It also puts an **aqua** shortcut on your desktop and in the Start menu, and opens the app when it
finishes. Run the same line again to update aqua or switch.

### macOS and Linux

Requires Python 3.10+.

```bash
git clone https://github.com/parameow/aqua && cd aqua
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
```

To use Claude, sign in to the Anthropic API with `ant auth login`, or set `ANTHROPIC_API_KEY`.
To run free on your own machine instead, install [Ollama](https://ollama.com), run
`ollama pull qwen3:8b`, and start aqua with `aqua --ollama`.

## The app

![The aqua app](docs/app.png)

Double-click the **aqua** shortcut, or run `aqua ui`. The app opens in your web browser and runs
entirely on your computer (at `http://127.0.0.1:8642`; nothing is put on the internet). A small
minimized window keeps it running: close that window to quit.

- Chat, with each command and file change shown as a card you can open.
- When aqua wants to run a command or change a file, it asks first: **Allow**, **Allow everything
  this session**, or **Don't allow**. The **Ask before acting** switch at the top turns this off.
- **Memory** shows what aqua remembers about you and your computer; add or remove entries there.
- **Skills** lists the routines aqua has written for itself. **Settings** switches between Ollama and
  Claude and picks the model.
- Light and dark themes follow your system, and it works on narrow windows and phones.

### Make it your own

Everything with the name, colours and logo can be replaced without touching the code. Put any of
these files in `~/.aqua/brand/` (on Windows, `%USERPROFILE%\.aqua\brand\`) and reload the page:

| File | What it changes |
|---|---|
| `brand.css` | Colours and fonts. Override the variables in [`aqua/web/static/brand.css`](aqua/web/static/brand.css), e.g. `:root { --brand: #7c5cff; --brand-ink: #fff; }` |
| `brand.js` | Name, tagline, input placeholder and the four starter suggestions (`window.BRAND = {...}`) |
| `logo.svg` | The logo in the sidebar and next to replies |
| `favicon.png` | The browser tab icon |

Start by copying the matching file from `aqua/web/static/` and editing it.

The app only accepts connections from your own computer and needs a secret token (kept in
`~/.aqua/ui-token`) that the shortcut passes along, so other websites you visit can't talk to it.

## Use in the terminal

```bash
aqua                      # interactive chat
aqua "tidy up ~/Downloads by file type"   # one request, then exit
aqua -c                   # continue your latest session
aqua --yolo               # don't ask before running commands or writing files
aqua --ollama             # use a free local model through Ollama
aqua --ollama -m qwen3:14b   # ...a different local model (download it with `ollama pull` first)
```

In the chat, `/help` lists the commands: `/new`, `/sessions`, `/resume <id>`, `/memory`, `/skills`,
`/auto`, `/thinking`, `/usage`, `/exit`.

By default aqua asks before it runs any command that could change something, or writes a file.
Read-only commands (`ls`, `cat`, `git status`, `grep`, ...) run without asking. Answer `a` at a
prompt to stop asking for the rest of the session.

## What it can do

| Tool | What it's for |
|---|---|
| `run_shell` | Run bash commands (non-interactive, with a timeout) |
| `read_file`, `write_file`, `edit_file` | Read and change files |
| `list_files`, `search_files` | Find files and search their contents |
| `web_search`, `web_fetch` | Search the web and read pages (run by Anthropic) |
| `memory` | Save, update and delete long-term memories |
| `skill_view`, `skill_manage` | Load, create, update and delete skills |

## How it learns

**Memory.** aqua keeps two small notebooks in `~/.aqua/memories/`: `USER.md` (you: name,
preferences, how you like to work) and `MEMORY.md` (its notes on your machine, your projects and
lessons from its mistakes). It updates them on its own as it learns. Both have a size cap, so it has
to keep them curated. They're loaded at the start of each session.

**Skills.** When aqua finishes a task that took real work to figure out, it writes the procedure
down as a skill: `~/.aqua/skills/<name>/SKILL.md`. Each session it sees the list of skill names and
descriptions, and loads a skill's full steps when a task calls for it. When a skill turns out wrong,
it fixes it. You can write or edit skills by hand too:

```markdown
---
name: deploy-blog
description: Build and deploy the Hugo blog to the VPS
---

1. `cd ~/blog && hugo --minify`
2. `rsync -avz --delete public/ me@vps:/var/www/blog/`
3. Check https://example.com loads; purge the CDN cache if it shows the old version.
```

**Sessions.** Every conversation is saved to `~/.aqua/sessions/` and can be resumed.

## Claude or a local model

aqua runs on Claude by default, or on a free local model through Ollama. Set `"provider": "ollama"`
in `~/.aqua/config.json` to make Ollama the default (the Windows installer does this for you).

With Ollama, everything stays on your computer and costs nothing, but:

- local models are much weaker than Claude at multi-step tasks, and they make more mistakes;
- web search and web fetch aren't available (they're run by Anthropic's servers);
- speed depends on your hardware. A graphics card with 8 GB or more of memory helps a lot.

The model needs tool-calling support. `qwen3` models work well; `ollama_num_ctx` (default 16384)
sets how much of the conversation the model can see at once.

## Configuration

Optional settings go in `~/.aqua/config.json` (move the whole folder with `AQUA_HOME`):

```json
{
  "provider": "anthropic",
  "model": "claude-opus-5-5",
  "ollama_model": "qwen3:8b",
  "effort": "high",
  "approvals": "ask",
  "show_thinking": false,
  "web_tools": true,
  "shell_timeout": 120
}
```

`AQUA_PROVIDER` and `AQUA_MODEL` override the provider and model; `OLLAMA_HOST` points aqua at an
Ollama server on another address. Other fields are in `aqua/config.py`.

## How it works

`aqua/agent.py` holds the loop: stream Claude's reply, run the tools it asks for (asking you first
where needed), send the results back, and repeat until it answers. It uses the Claude API with:

- adaptive thinking, with effort set to `high` for agentic work;
- prompt caching: the system prompt is frozen for the whole session, so the tools, instructions,
  memory and conversation so far are reused from cache on every turn;
- server-side compaction, which summarizes old context when a session gets very long;
- server-side refusal fallback: if Claude declines a request, the API re-runs it on Anthropic's
  recommended fallback model.

## Development

```bash
pip install -e '.[dev]'
pytest
```

The tests use a scripted fake client, so they need no API key.

## Roadmap

- Messaging gateway: talk to aqua from Telegram or Discord
- Scheduled tasks: jobs aqua runs on its own (daily summaries, checks)
- Search across past sessions
- Subagents for parallel work
