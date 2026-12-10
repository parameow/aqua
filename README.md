# aqua

A personal AI agent that lives in your terminal. It runs commands, reads and edits files and searches
the web for you. It remembers who you are between sessions and writes itself reusable skills as it
learns how to do things. Inspired by Nous Research's Hermes Agent; built on Claude.

## Install

### Windows

Open PowerShell (press the Windows key, type `powershell`, press Enter), paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/parameow/aqua/claude/aqua-agent-v1/install.ps1 | iex
```

It installs Python if you don't have it, sets up aqua in `%USERPROFILE%\aqua`, asks for your
Anthropic API key, and adds the `aqua` command. Then type `aqua` to start. Run the same line again
to update.

### macOS and Linux

Requires Python 3.10+.

```bash
git clone https://github.com/parameow/aqua && cd aqua
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
```

Sign in to the Anthropic API with `ant auth login`, or set `ANTHROPIC_API_KEY`.

## Use

```bash
aqua                      # interactive chat
aqua "tidy up ~/Downloads by file type"   # one request, then exit
aqua -c                   # continue your latest session
aqua --yolo               # don't ask before running commands or writing files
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

## Configuration

Optional settings go in `~/.aqua/config.json` (move the whole folder with `AQUA_HOME`):

```json
{
  "model": "claude-opus-5-5",
  "effort": "high",
  "approvals": "ask",
  "show_thinking": false,
  "web_tools": true,
  "shell_timeout": 120
}
```

`AQUA_MODEL` overrides the model. Other fields are in `aqua/config.py`.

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
- More model providers
