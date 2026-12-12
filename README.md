<p align="center"><img src="skein/web/static/logo-steel.svg" width="72" alt=""></p>

<h1 align="center">Skein</h1>

<p align="center"><b>A personal AI agent that lives on your computer.</b><br>
Ask it to do things, and it does them: it runs commands, sorts your files, searches the web,<br>
remembers you between chats and gets better at what you ask for most.</p>

![Skein tidying a Downloads folder](docs/app.png)

- **Does the work, not just the talking.** It runs commands and changes files on your computer, and
  asks before anything that changes something (with Allow and Don't allow buttons).
- **Remembers you.** What you tell it is kept between chats, and it writes itself skills for jobs it
  has learned.
- **Use it from your phone.** In your phone's browser or as an app on your home screen, or through
  Telegram and Discord.
- **Runs on a schedule.** "Every Monday at 9, summarise my week" works.
- **Leads a team.** It can hand jobs to Claude Code, ChatGPT's Codex, Gemini and Antigravity.
- **Start in a minute.** The Skein model needs no API key and nothing to install: the free plan
  only needs an email address. Or use Claude, a free model on your own computer with Ollama, or
  train your own.
- **Knows what it costs.** A Billing page shows what Claude has cost you by day and month, and a
  monthly limit stops it before it goes over.

Website: **[parameow.github.io/skein](https://parameow.github.io/skein/)**

<p align="center">
  <img src="docs/app-light.png" width="70%" alt="Skein in light mode">&nbsp;
  <img src="docs/phone.png" width="22%" alt="Skein on a phone">
</p>

## Install

### Windows

**With the installer.** Download **SkeinSetup-&lt;version&gt;.exe** from the
[latest release](https://github.com/parameow/skein/releases/latest) and open it. It installs Skein for
you only (no admin needed) in `%LOCALAPPDATA%\Programs\Skein`, with its own copy of Python, so there's
nothing else to install first. You get **Skein** in the Start menu (and on the desktop if you like),
which opens Skein in a window of its own, and the `skein` command in new terminals. Skein then keeps
itself up to date (see [Updates](#updates)). Then pick how it thinks in
**Settings → Brain**: Claude (with an Anthropic API key in `ANTHROPIC_API_KEY`) or a free model on
your PC through [Ollama](https://ollama.com).

To remove it, use **Settings → Apps → Installed apps → Skein → Uninstall**. Your memory, skills,
chats and settings in `%USERPROFILE%\.skein` stay, whether you install, update or uninstall.

#### "Windows protected your PC"

The installer isn't code-signed yet, so the first time you open it Windows SmartScreen may say
*Windows protected your PC*. Click **More info**, check the app is `SkeinSetup-…exe` from this
page, then click **Run anyway**. You can compare the download with the `.sha256` file next to it in
the release: in PowerShell, `Get-FileHash .\SkeinSetup-<version>.exe` should print the same
SHA-256. Updates Skein installs by itself are checked against that checksum for you.

**With PowerShell.** Open PowerShell (press the Windows key, type `powershell`, press Enter), paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/parameow/skein/main/install.ps1 | iex
```

It installs Python if you don't have it, sets up Skein in `%USERPROFILE%\skein` and adds the `skein`
command. Then it asks how Skein should run:

1. **Free, on your PC, with Ollama** (the default): installs [Ollama](https://ollama.com), downloads
   a model that fits your PC's memory (`qwen3:8b`, or `qwen3:4b` under 12 GB of RAM), and sets Skein
   to use it. No account or API key.
2. **Claude**: asks for your Anthropic API key (pay-as-you-go, from platform.claude.com).

It also puts a **Skein** shortcut on your desktop and in the Start menu, and opens the app when it
finishes. Run the same line again to update Skein or switch.

### macOS

Open Terminal (press Cmd+Space, type `terminal`, press Enter), paste this line and press Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/parameow/skein/main/install.sh | bash
```

It does the same as on Windows: installs Python if you don't have it, sets up Skein in `~/skein`,
adds the `skein` command, asks whether to use Ollama (free, on your Mac) or Claude, and puts a
**Skein** app in your Applications folder. Opening it starts Skein in a small Terminal window
(close that window to quit) and opens the app in your browser. Run the same line again to update.

### Linux (or by hand on a Mac)

Requires Python 3.10+.

```bash
git clone https://github.com/parameow/skein && cd skein
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
```

To use Claude, sign in to the Anthropic API with `ant auth login`, or set `ANTHROPIC_API_KEY`.
To run free on your own machine instead, install [Ollama](https://ollama.com), run
`ollama pull qwen3:8b`, and start Skein with `skein --ollama`.

### Updates

GitHub builds a new installer every time a change lands on `main` and publishes it as a
[release](https://github.com/parameow/skein/releases), with versions that always go up
(`0.1.0.57`, `0.1.0.58`, …). If you used the installer, Skein looks for a newer release when the app
starts and once a day. When there is one, the status bar says **Update ready — restart to install**.
Click it and Skein downloads the installer, checks its SHA-256 checksum, closes for a moment,
installs it and opens again. `skein update` does the same from a terminal (`skein update --check`
only looks). To stop checking, switch off **Settings → Check for updates** (or set
`"update_check": false` in `~/.skein/config.json`).

Copies installed with the PowerShell or Terminal line can't update themselves this way: run the same
line again to update them. If you move from the PowerShell install to the installer, you can delete
`%USERPROFILE%\skein` afterwards (not `.skein`, which has your memory and chats) and remove
`%USERPROFILE%\skein\bin` from your PATH.

### Used it when it was called aqua?

Skein used to be called aqua. On Windows, run the install line above again: it closes the old
version, removes its program files and shortcuts, and moves your memory, skills and chats from
`%USERPROFILE%\.aqua` to `%USERPROFILE%\.skein`. On a Mac or Linux, Skein moves `~/.aqua` to
`~/.skein` the first time it starts. Settings the app window kept in your browser carry over too,
and the old `AQUA_HOME`, `AQUA_PROVIDER` and `AQUA_MODEL` variables still work.

## The app

Double-click the **Skein** shortcut (on a Mac, open **Skein** from Applications), or run `skein ui`. The app opens in your web browser and runs
entirely on your computer (at `http://127.0.0.1:8642`; nothing is put on the internet). A small
minimized window keeps it running: close that window to quit.

If you used the Windows installer, Skein opens in a window of its own instead (`Skein.exe`, which
shows the app with WebView2, the browser engine built into Windows). Close the window to quit
Skein. If Skein is still working on a reply, it asks first. On the rare PC without WebView2, Skein
opens in your browser and keeps a small window open: close that one to quit.

It's laid out like a code editor: a short icon rail on the left (chats, scheduled tasks,
connections, **More** for team, memory, skills and your own model, and settings), your chats beside it, tabs across the top (Settings, Memory and the rest open as tabs
next to the chat), and a status bar along the bottom that shows the model, the working folder and
whether Skein asks first. While Skein works, a thin line runs under the tabs and the status bar shows
a running clock; it turns coral when Skein needs your OK. The default look, **Silk**, is frosted
glass over soft grey silk, in light or dark; switch the theme and the look in **Settings**.

- **Chat** with replies in full Markdown: tables, checklists, quotes and code with syntax colours
  and a Copy button. Hover a message to copy it; **Retry** your latest message, or
  **Edit** any message you sent to run the chat again from there (what came after it is replaced).
- **See the work.** Each command and file change is a card with its status and how long it took. A
  command's output streams into its card while it runs. File edits show exactly what changed (green
  lines added, red lines removed). Three or more finished steps fold into one line, like
  *5 steps · Read 2 files, Searched, Edited a file*.
- **Undo.** Every file Skein writes or edits gets an **Undo** button that puts the file back the way it
  was (a file it created is removed). If you changed the file again since, Skein asks before throwing
  that away, and it is told about the undo before your next message.
- **Click a file name** in a reply to preview it, open it, show it in its folder or copy its path.
  Programs and scripts are never opened from here, only shown in their folder.
- **Pictures.** Paste a screenshot, drag pictures in, or use the clip (up to 8 at a time, 5 MB each).
  They go to the model with your message; local models need one that can see pictures (like `llava`
  or `qwen2.5vl`).
- **Reasoning is kept.** When the model thinks before it answers, a *Thought for 3s* line above the
  reply opens to show what it thought, also after you reopen the chat.
- **Team cards** show which helper is working, whether it may change files, which folder it's in, a
  live timer, what it's doing right now (*▸ Read notes.txt*), and its answer.
- **Approvals.** Before Skein runs a command or changes a file it asks: **Allow** (`Y`), **Always
  allow** (`A`) or **Don't allow** (`N`). The shield in the status bar shows whether it asks
  first; click it to switch.
- **Safe folders.** In Settings, list the folders Skein may use and it won't open, change or search
  files anywhere else (its own `~/.skein` folder is always allowed). Commands and helpers can't be
  locked in like that, so one that works outside your safe folders, or names a path outside them,
  always asks first, even with approvals off. It's a guard rail, not a sandbox. No folders listed
  means no limit.
- **In the status bar:** click the **model** to switch (your Ollama models are listed with their
  size), the **folder** to change where Skein works, and the context meter (how full the model's
  memory of this chat is, plus an estimated cost for Claude) for a breakdown.
- **Documents and files.** Attach with the clip or drag them in: text and code files, and documents
  (PDF, Word, Excel, PowerPoint and OpenDocument, up to 20 MB). Skein reads the text out of them on
  your computer, so you can ask about a lease, a spreadsheet or a slide deck with any model. Scanned
  PDFs are pictures with no text in them, so those can't be read this way.
- **Each chat keeps its own folder.** Reopen a chat and Skein is back in the folder it was working in.
- **Start page:** the working folder, model and safety setting at a glance (click any to change it),
  four suggestions to try, quick set-up links and your recent chats.
- **Chats** are grouped by day. Search finds words inside your chats too, not only their titles. Pin,
  rename, export to Markdown or delete them from the `⋯` menu, or click the title at the top to
  rename. Pinned chats stay at the top.
- **Projects and the archive.** From a chat's `⋯` menu, add it to a project (*House move*,
  *Work*) and the list groups those chats under the project's name; click the name to fold it.
  **Archive** tidies a chat away under *Archived* at the bottom of the list; search still finds it.
- **Ask a helper again.** When a helper's job fails, its card has an **Ask again** button.
- **Notifications.** Switch them on in Settings and Skein tells you when a long reply finishes, a
  helper is done, a scheduled task runs, it needs your OK, or you're close to your spending limit,
  while the app is in the background.
- **Chat tabs.** Chats you open stay as tabs across the top, like files in an editor. Click to
  switch; `×` or a middle click closes one. Skein works on one chat at a time, so it asks you to wait
  (or stop it with `Esc`) before you switch away from a chat that's still running.
- **Keep typing while it works.** Send a message while Skein is busy and it waits in line above the
  box, then goes out when the reply finishes (click it to edit it, `×` to drop it). `Esc` or Stop
  ends the reply; anything still waiting comes back to the box.
- **Drafts, pins, tabs, projects and archived chats are kept** in `~/.skein/ui-state.json`, so they're
  the same in any browser.
- **Long pastes** (a log, a big file) become an attachment instead of filling the box.
- **Code blocks** have a Wrap button for long lines (it applies to every block and is remembered).
- **Drag the edge of the chat list** to make it wider or narrower; double-click the edge to reset.
- **Memory** is searchable and every entry can be edited. **Skills** can be written and edited by
  hand, with a live preview. **Team** shows who's ready and how to set up the rest.
- **Settings:** light, dark or system theme, the Silk or Plain background, an accent colour, text size, Ollama or Claude, effort,
  web tools, the Ollama address and context size, and an optional notification when a long reply
  finishes in the background. Changes apply straight away; there's no Save button. See
  [Make it your own](#make-it-your-own) for personality, your own instructions and more.
- **Scheduled** (the clock in the rail) lists jobs Skein runs on its own, and **Connections** (the
  plug) is where you link Telegram or Discord. See [Message it from your phone](#message-it-from-your-phone-telegram-and-discord).
- **Chats started elsewhere** are marked in the chat list: a Telegram or Discord icon for chats from
  your phone, a clock for scheduled runs. Open them like any other chat.
- Works on narrow windows and phones (swipe in from the left edge, or tap ☰, for the rail and chats),
  hides the chat list with `Ctrl+B`, and reconnects by itself if Skein restarts.

**Keyboard shortcuts**

| Keys | Does |
|---|---|
| `Ctrl+K` (`⌘K` on a Mac) | Commands and chat search |
| `Alt+N` or `Ctrl+Shift+O` | New chat |
| `Ctrl+B` | Show or hide the chat list |
| `Alt+↑` / `Alt+↓` | Previous or next chat |
| `Enter` while Skein works | Queue the message for when it finishes |
| `Esc` | Close a menu or panel; otherwise stop the reply |
| `↑` / `↓` in an empty message box | Messages you sent before |
| `/` | Quick actions: `/new`, `/team`, `/memory`, `/skills`, `/export`, `/folder`, `/model`… |
| `@` | Hand part of the job to a helper: `@claude`, `@chatgpt`, `@antigravity`, `@gemini` |
| `Y` / `A` / `N` | Answer a request to run a command or change a file |
| `?` | All shortcuts |

### Make it your own

In **Settings**:

- **Personality:** how Skein talks. *Default*, *Concise*, *Friendly*, *Teacher*, *Technical*,
  *Creative* or *Playful*.
- **Your instructions for Skein:** anything it should always keep in mind ("Call me Sam", "Answer in
  Spanish", "I use a Mac"). Saved in `~/.skein/SOUL.md`, which you can also edit by hand (up to 4,000
  characters). New chats pick it up.
- **What Skein can use:** switch off whole groups of tools: running commands, files, memory, skills,
  the team, scheduled tasks or searching past chats.
- **Your commands:** shortcuts of your own. Add `/standup` → *"Summarise what I worked on yesterday
  from my git commits"* and typing `/standup` sends the whole thing. They also work from Telegram and
  Discord.
- **Background:** **Silk** (the default) is frosted glass over soft silk ribbons, in steel blue, in
  both light and dark. **Plain** is the flat jade look. Both follow the light, dark or system theme.
- **Accent colour** (jade, blue, violet, amber, rose, slate or steel) and **text size** (small to
  larger). Silk brings steel and Plain brings jade, unless you pick another colour. These are kept
  per browser.

#### The name, colours and logo

Everything with the name, colours and logo can be replaced without touching the code. Put any of
these files in `~/.skein/brand/` (on Windows, `%USERPROFILE%\.skein\brand\`) and reload the page:

| File | What it changes |
|---|---|
| `brand.css` | Colours and fonts. Set only the variables you want from [`skein/web/static/brand.css`](skein/web/static/brand.css), e.g. `:root { --brand: #e0662f; --brand-ink: #fff; }`. Tints, shadows and hover colours are mixed from them, and anything you leave out keeps Skein's default in both light and dark. Primary buttons use `--action` (the text colour by default); add `--action: var(--brand); --action-ink: var(--brand-ink);` for buttons in your brand colour. A custom `brand.css` starts in the Plain look so your colours show; add `--look: silk;` to `:root` to start in Silk instead |
| `brand.js` | Name, tagline, input placeholder and the four starter suggestions (`window.BRAND = {...}`) |
| `logo.svg` | The logo in the sidebar and next to replies (it's used for the steel accent too) |
| `favicon.png` | The browser tab icon |

Start by copying the matching file from `skein/web/static/` and editing it.

The app only accepts connections from your own computer and needs a secret token (kept in
`~/.skein/ui-token`) that the shortcut passes along, so other websites you visit can't talk to it.

## Use it on your phone (the phone app)

Skein also works in your phone's browser, and you can put it on your home screen so it opens like an
app. It's the same Skein as on your computer: same chats, memory and Allow/Deny buttons.

1. On your computer, open **Connections** (the plug in the rail) and press **Turn on** under
   **Phone app**.
2. Put your phone on the same Wi-Fi as your computer and point its camera at the square that
   appears. That opens Skein on your phone and connects it. (No camera? Open the address shown
   and type the 6-digit code.)
3. To make it an app: on an iPhone, tap **Share** then **Add to Home Screen**. On Android, tap the
   **⋮** menu then **Add to Home screen**.

The first time, Windows may ask whether Python can use the network: choose **Allow** for private
networks, or phones can't reach it. Your computer has to be on, with Skein open, for the phone to
work.

**Away from home:** install the free [Tailscale](https://tailscale.com) app on your computer and
your phone and sign in on both. Its address then shows up in the Phone app card, and works from
anywhere.

**How it stays private:** the phone app is off until you turn it on. Each code lasts 10 minutes,
works once and allows 5 wrong tries. Each phone gets its own key (only a fingerprint of it is
saved, in `~/.skein/phones.json`), and you can remove a phone at any time in Connections. Phones
can chat but can't add or remove other phones. The address only works on your home network (or
Tailscale) unless you forward a port on your router, which you shouldn't. The connection isn't
encrypted on your Wi-Fi, so use it on networks you trust; Tailscale encrypts it.

## Message it from your phone (Telegram and Discord)

Skein can answer you in Telegram or Discord while your computer is on. It's the same Skein, with
the same memory and skills; each phone chat also shows up in the app's chat list. Messages go
straight from your computer to Telegram or Discord; nothing else sits in between.

**Telegram**

1. In Telegram, open a chat with **@BotFather**, send `/newbot` and pick a name. It gives you a token
   like `123456789:AA...`.
2. In Skein, open **Connections** (the plug in the rail), paste the token under Telegram and press
   **Connect**.
3. Send your bot a message. The first time, it answers with a 6-digit code: press **Allow** next to
   that code in Connections. That's it.

**Discord**

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications), make a **New
   Application**, then open **Bot**: press **Reset Token** and copy it, and switch on **Message
   Content Intent**.
2. Under **OAuth2 → URL Generator**, tick `bot`, then *Send Messages*, *Read Message History* and
   *View Channels*. Open the link it makes to add the bot to your server.
3. Paste the token in **Connections** under Discord, then message the bot (a direct message, or
   mention it in a channel) and **Allow** the code, as with Telegram.

Only people you allow can use it; anyone else just gets a code that does nothing until you approve
it. When Skein wants to run a command or change a file, it asks you in the chat with **Allow** and
**Don't allow** buttons (or answer *yes* or *no*).

In the chat: `/new` starts a fresh conversation, `/stop` stops the reply, `/retry` asks again,
`/undo` forgets your last message and its answer, `/title` renames the chat, `/usage` shows how full
the model's memory is, `/sethome` makes this the chat that gets scheduled results, `/status` shows
what Skein is doing, `/model` and `/personality` show or change those, and `/help` lists the rest,
including your own commands. When Skein needs a decision from you, it asks with buttons; tap one or
type your own answer.

**Voice messages.** Send your bot a voice note and Skein reads what you said, then answers as if you'd
typed it. Turn this on once in **Connections → Voice messages** (or `skein gateway voice`). It
downloads [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (about 200 MB), and the speech is
turned into text on your computer, so it isn't sent anywhere else. To use another speech-to-text
program, set `voice_command` in the config (for example `"whisper-cli -nt -f {input}"`).

The bots run while the Skein app is open. To run them without the app (for example on a computer
that stays on), use the terminal instead:

```bash
skein gateway                       # run Telegram, Discord and scheduled tasks
skein gateway telegram 123456:AA... # save a Telegram token
skein gateway discord MTIz...       # save a Discord token
skein gateway allow 123456          # allow someone who sent you a code
skein gateway status                # what's connected and who's allowed
skein gateway remove telegram       # disconnect
skein gateway voice                 # set up voice messages
```

Tokens are kept in `~/.skein/gateway.json`, readable only by you, and never shown in the app again.

## Scheduled tasks

Ask in plain words: *"Every weekday at 8am, give me the weather and today's headlines"* or *"In 2
hours remind me to stretch"*. Or open **Scheduled** (the clock in the rail) and press **New task**.

Times are written the way you'd say them: `every day at 9am`, `weekdays at 8:30`, `every monday at
noon`, `every 2 hours`, `in 30 minutes`, `tomorrow at 7pm`. The form checks it as you type and shows
when it will first run.

Results arrive in the app (as a chat marked with a clock), or in Telegram or Discord if you pick that.
A task asked for from your phone reports back to the same chat. Nobody is watching while a task runs,
so anything that would need your OK (a command that changes something, a file write) is skipped and
listed in the result instead. If your computer was asleep, a task that was due in the last 6 hours
runs when it wakes; older ones are noted as missed. You can pause, edit, run now or delete each task.

**Daily summary.** In **Scheduled**, press **Add a daily summary** and pick a time (and where it
goes). You get a short note on the chats you had, scheduled tasks that ran or failed, helper jobs,
what Claude cost and anything that needs you (a failed task, a spending limit, someone asking to
talk to Skein on Telegram). Skein writes it from its own records, so it's free and uses no AI model.

## Billing: what it costs

Open **More → Billing** (or click the cost in the status bar). It shows:

- what Claude has cost you **today, this week, this month** (with where the month is heading at
  this pace) and **all time**;
- a **chart of each day** of the last 30 (hover a bar for the amount, or open it as a table);
- the **chats that cost the most**, and the split by place (the app, Telegram, scheduled tasks,
  learning in the background) and by model;
- **helper jobs** this month (Claude Code, Codex and the rest bill your own subscriptions, so they're
  counted, not priced).

**Monthly limit.** Set an amount in dollars. Skein warns you once at 80%, and before every request to
Claude it checks that the request won't take the month over the limit; if it would, it stops and says
so (this matters most for scheduled tasks that run while you're away). Raise or remove the limit on
the same page. Local models are free and never count.

Costs are worked out from Anthropic's list prices and kept in `~/.skein/spending.jsonl`; your
Anthropic bill is the final word. To add credit or see invoices, use
[Billing in the Anthropic Console](https://console.anthropic.com/settings/billing).

## The team: Skein leads other AI agents

![Skein asking Claude and ChatGPT to check a file, then comparing their answers](docs/team.png)

Skein can hand work to the big AI agents you already use, and coordinate them. A small local
model (like Qwen through Ollama) is enough to lead: it plans, splits the job up, sends each part to
the right helper, passes results between them and checks the outcome. Try *"Build me a budget
tracker in Projects/budget. Have Claude build it and ChatGPT check it for bugs."*

| Helper | What Skein runs | Account you need |
|---|---|---|
| **Claude** (Anthropic) | [Claude Code](https://code.claude.com), `claude -p` | Claude Pro or Max |
| **ChatGPT** (OpenAI) | [Codex CLI](https://github.com/openai/codex), `codex exec` | ChatGPT Plus or higher |
| **Antigravity** (Google) | [Antigravity CLI](https://github.com/google-antigravity/antigravity-cli), `agy -p` | Google account |
| **Gemini** (Google) | [Gemini CLI](https://github.com/google-gemini/gemini-cli), `gemini` | Google account (free) |

Each helper is the company's own official command-line tool, signed in with your own account, and
runs on your computer. To add one, open **Team** in the app and click **Install**, then **Sign in**
(on Windows these open a window that does it for you), then **Test**. In the terminal, `skein team`
shows what's installed and how to add the rest; `skein team test claude` checks one.

How it works:
- Skein gives a helper a job with the `delegate` tool in one of two modes. **look** only reads and
  answers (questions, research, reviews). **work** may change files and run commands in one folder.
- Skein asks you before any helper works in **work** mode. Read-only jobs run without asking,
  because the helpers enforce read-only themselves (Claude Code's plan mode, Codex's read-only
  sandbox, Gemini's plan mode). Antigravity's plan mode starts read-only but isn't locked that
  way, so Skein asks before every Antigravity job.
- **Helpers can work at the same time.** When parts of a job don't depend on each other (two
  reviews, or research while another helper builds), Skein sends them out together and they run
  side by side, each with its own live card. When a step needs another's result, Skein waits for
  it first. So *"have Antigravity draft the plan, Claude build it, then ChatGPT check it"* runs in
  that order, while *"have Claude and ChatGPT both review this"* runs both at once.
- A job stops after 30 minutes (`team_timeout`, in seconds) or when you press **Stop**.
- Antigravity runs in its documented headless mode and answers in JSON, so Skein can tell a
  finished job from a failed one or one that ran out of time, and says which actions it wasn't
  allowed to take. Older versions could hang or print nothing when another program ran them
  ([#76](https://github.com/google-antigravity/antigravity-cli/issues/76),
  [#318](https://github.com/google-antigravity/antigravity-cli/issues/318)). Skein starts it with
  no input attached, turns off its self-updates during a job, stops it 30 seconds after it has
  answered if it doesn't exit by itself, and stops it a minute before the job's time limit so you
  still get what it had done. If it misbehaves, update it (run the install again) or use Gemini.
- Helpers start fresh each time and can't see your chat with Skein, so Skein writes them complete
  instructions.

## Use in the terminal

```bash
skein                      # interactive chat
skein "tidy up ~/Downloads by file type"   # one request, then exit
skein -c                   # continue your latest session
skein --yolo               # don't ask before running commands or writing files
skein --ollama             # use a free local model through Ollama
skein --ollama -m qwen3:14b   # ...a different local model (download it with `ollama pull` first)
```

In the chat, `/help` lists the commands: `/new`, `/sessions`, `/resume <id>`, `/memory`, `/skills`,
`/auto`, `/thinking`, `/usage`, `/exit`.

By default Skein asks before it runs any command that could change something, or writes a file.
Read-only commands (`ls`, `cat`, `git status`, `grep`, ...) run without asking. Answer `a` at a
prompt to stop asking for the rest of the session.

Some commands are never run, even with asking switched off: wiping the whole disk, your home folder
or a system folder, formatting a drive, shutting the computer down and the like. Skein tells you
instead, and you can run them yourself if you really mean it. Risky commands (deleting folders,
`git push --force`, `curl ... | bash`, `sudo`, dropping database tables, ...) always ask first, with
a warning saying why, even when asking is switched off.

Commands that keep running, like a development server, run in the background: Skein starts them,
checks their output and stops them when done. They stop when Skein closes.

### Something not working?

Run `skein doctor` (or **Settings → Check my setup** in the app). It checks your model, internet
connection, Telegram and Discord, and the tools Skein uses, and says how to fix what it finds.

## What it can do

| Tool | What it's for |
|---|---|
| `todo` | Keep a checklist for jobs with several steps, shown to you as it goes |
| `ask_user` | Ask you a question, with choices as buttons, when it needs your decision |
| `run_shell` | Run commands (bash, or PowerShell on Windows; non-interactive, with a timeout; or in the background) |
| `process` | Check on, wait for and stop commands running in the background |
| `read_file`, `write_file`, `edit_file` | Read and change files |
| `list_files`, `search_files` | Find files and search their contents |
| `web_search`, `web_fetch` | Search the web and read pages (run by Anthropic) |
| `memory` | Save, update and delete long-term memories |
| `skill_view`, `skill_manage` | Load, create, update and delete skills |
| `schedule` | Create, change, pause and delete scheduled tasks |
| `recall` | Search your past chats ("what did we decide about the budget last week?") |
| `delegate` | Hand a job to Claude, ChatGPT, Antigravity or Gemini (see [The team](#the-team-skein-leads-other-ai-agents)) |

## How it learns

**Memory.** Skein keeps two small notebooks in `~/.skein/memories/`: `USER.md` (you: name,
preferences, how you like to work) and `MEMORY.md` (its notes on your machine, your projects and
lessons from its mistakes). It updates them on its own as it learns. Both have a size cap, so it has
to keep them curated. They're loaded at the start of each session.

**Skills.** When Skein finishes a task that took real work to figure out, it writes the procedure
down as a skill: `~/.skein/skills/<name>/SKILL.md`. Each session it sees the list of skill names and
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

**Learning in the background.** Every 10 messages or so, Skein looks back over the chat on its own
and saves anything worth remembering about you, or a skill for something it worked out. This happens
after it answers, so you don't wait for it, and you'll see a small note when it learns something.
Switch it off with **Settings → Learn in the background** (or `"learning_reviews": false`).

**Starter skills.** A few skills come built in, such as tidying a folder, pulling action items out
of notes, a weekly review and watching a web page for a price change. Edit or delete them like your
own; deleted ones don't come back.

**Project instructions.** When you work in a folder that has a `SKEIN.md`, `AGENTS.md`, `CLAUDE.md`
or `.cursorrules` file, Skein follows it. Files that try to sneak in instructions (hidden text,
"ignore your previous instructions", sending your keys somewhere) are not loaded, and Skein tells you.

**Sessions.** Every conversation is saved to `~/.skein/sessions/` and can be resumed. Copies kept for
Undo live in `~/.skein/backups/<chat>/` and are deleted with their chat.

## Claude or a local model

Skein runs on Claude by default, or on a free local model through Ollama. Set `"provider": "ollama"`
in `~/.skein/config.json` to make Ollama the default (the Windows installer does this for you).

With Ollama, everything stays on your computer and costs nothing, but:

- local models are much weaker than Claude at multi-step tasks, and they make more mistakes;
- web search and web fetch aren't available (they're run by Anthropic's servers);
- speed depends on your hardware. A graphics card with 8 GB or more of memory helps a lot.

The model needs tool-calling support. `qwen3` models work well; `ollama_num_ctx` (default 16384)
sets how much of the conversation the model can see at once.

## Plans: the Skein model and Skein Cloud

The easiest way to start is the **Skein model**, which runs on Skein Cloud: nothing to install,
no API key, no graphics card. Get a key (the free one only needs an email address), open
**Skein account** (under **More**), paste it in and choose **Use the Skein model**.

| Plan | Price | The Skein model | Claude included |
|------|-------|-----------------|-----------------|
| Free | $0 | 100,000 tokens a day (about 20 questions) | Use your own account |
| Plus | $10 a month | 2 million tokens a day | $3 a month |
| Pro | $50 a month | 5 million tokens a day | $25 a month |
| Max | $100 a month | 10 million tokens a day | $60 a month |

Every plan includes the whole app. On plans with Claude, switch on **Use Claude from my plan** on
the Skein account page, then pick a Claude model as usual; Claude is counted at Anthropic's list
prices against the plan. The Skein account page shows what's left today and this month, and
**Check my setup** checks the key. Your key is kept in `~/.skein/account.json`, readable only by
you, and never shown in full again.

What's sent: your chat goes to Skein Cloud to be answered and isn't kept there; only how many
tokens each key used is counted. Claude requests are passed on to Anthropic.

### Run Skein Cloud yourself

`skein host` turns a computer with a good graphics card into Skein Cloud. It runs a small server
in front of Ollama: each request must carry a licence key from your [Polar](https://polar.sh)
shop, each plan gets its allowances, and only chat goes in (Ollama itself stays private).

1. **Make the model.** `skein model make`, and train it if you like (see below). It's served as
   `loom` unless you change `model`.
2. **Set up the shop.** In Polar, make one product per plan (Free at $0, then the paid ones as
   monthly subscriptions), each with its own **License key** benefit. Polar handles payments,
   sales tax and VAT.
3. **Fill in `~/.skein/host.json`.** Run `skein host` once to write it, then add your Polar
   organisation id and each plan's benefit id. Change the allowances there too
   (`daily_tokens` for the Skein model, `claude_dollars` for Claude a month).
4. **For plans with Claude,** set `SKEIN_CLOUD_ANTHROPIC_KEY` to an Anthropic API key before
   starting. It stays on that computer.
5. **Start it** with `skein host`, and put it on the internet with a
   [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/)
   pointed at `http://127.0.0.1:8790` (it needs a domain on Cloudflare; no ports to open).
6. **Point Skein at it:** set `CLOUD_URL`, `GET_KEY_URL` and `PLANS_URL` in `skein/cloud.py`, and the
   checkout links in `site/site.js`. To try a server before that, set `"skein_cloud"` in
   `~/.skein/config.json`.

`skein host today` shows how many people used it today and how much. Keys are checked with Polar
and remembered for an hour (a day if Polar can't be reached); only a hash of each key is stored,
in `~/.skein/host.db`. One chat per key runs at a time, `parallel` sets how many the graphics
card answers at once, and an address that tries too many wrong keys has to wait.

## Your own model

Skein can make Qwen, a free open model by Alibaba, into a model of your own called **Loom**, in
three steps. Open **Your own model** (under **More** in the rail), or use `skein model` in the
terminal.

1. **Make "loom".** A copy of your local Qwen in Ollama, set up with Skein's settings. Takes a few
   seconds: `skein model make`, then `skein model use`.
2. **Teach it.** When a reply from your local model is just right, give it a 👍. Each one becomes a
   lesson: your message, what the model did (including the commands it ran) and its answer.
   Replies written by Claude are never used: Anthropic's terms don't allow training other models on
   them.
3. **Train it.** Once you have 20 lessons (a few hundred is better), press **Train** (or run
   `skein model train`). Skein sets up the training tools in `~/.skein/training/` (about 5 GB, once),
   fine-tunes Qwen on your lessons with LoRA, converts the result with
   [llama.cpp](https://github.com/ggml-org/llama.cpp) and adds it to Ollama as `loom`.

**Before the first time,** check that the computer is ready: the app shows a checklist under
**Train it**, or run `skein model check`. It looks at the graphics card and its driver, free disk
space (training Qwen3 8B needs about 60 GB in all), memory and Ollama, before anything is
downloaded. Then press **Test run** (or `skein model train --test`): it trains the smallest Qwen for
two steps to show every part works on your computer, and installs nothing.

Training needs a graphics card. On an NVIDIA card with 12 GB or more (an RTX 4080, say), Skein
trains Qwen3 8B, which takes from about 20 minutes to a few hours depending on how many
lessons you have. A Mac can train the smaller Qwen models, slowly. Without a graphics card it's
too slow to be useful. Everything stays on your computer.

**Train automatically.** Turn on **Train automatically** under **Train it** (or run
`skein model auto on`) and Skein keeps Loom up to date by itself. Whenever you've given 👍 to 20 new
answers since it last trained, it trains again that night, between 1 and 6 am, while the app is
open. It tries at most once a night, so it never ties up your graphics card in the day. If a run
fails, the model you had stays as it was, and it tries again the next night. The page shows what
it's waiting for and how the last run went. It doesn't train non-stop on purpose: it only learns from
new lessons, and going over the same ones again and again makes a model worse, not better.

Qwen is shared under the Apache 2.0 licence, so the trained model is yours to keep and use.
`skein model export` writes the lessons to `~/.skein/training/examples.jsonl` if you'd rather train
with your own tools.

## Configuration

Optional settings go in `~/.skein/config.json` (move the whole folder with `SKEIN_HOME`):

```json
{
  "provider": "anthropic",
  "model": "claude-opus-5-5",
  "ollama_model": "qwen3:8b",
  "effort": "high",
  "approvals": "ask",
  "show_thinking": false,
  "web_tools": true,
  "personality": "concise",
  "phone_access": false,
  "monthly_limit": 20,
  "disabled_tools": ["team"],
  "quick_commands": {"standup": "Summarise what I worked on yesterday from my git commits"},
  "safe_folders": ["C:/Users/sam/Projects"],
  "learning_reviews": true,
  "review_every": 10,
  "update_check": true,
  "voice_command": "",
  "voice_model": "base",
  "shell_timeout": 120,
  "team_timeout": 1800,
  "team": {
    "claude": {"args": ["--model", "sonnet"]},
    "chatgpt": {"command": "C:/tools/codex.exe"}
  }
}
```

`team` sets per-helper options: `args` are extra flags passed to that helper's tool (for example
to pick its model), and `command` points at the tool if it isn't on your PATH. `disabled_tools`
takes the groups `plan`, `shell`, `files`, `web`, `memory`, `skills`, `team`, `schedule` and `recall`.
`review_every` is how many messages (or tool calls) pass between background learning reviews.
`voice_model` picks the faster-whisper model (`tiny`, `base`, `small`, `medium`, `large-v3`).
`monthly_limit` is the most Claude may cost in a month, in US dollars (0 means no limit).
`"auto_train": true` trains your own model again by itself at night (see [Your own model](#your-own-model)).
`"provider": "skein"` uses the Skein model on Skein Cloud, and `claude_from_plan` makes Claude come
from your Skein plan instead of your own Anthropic account.
`phone_access` turns on the phone app (Connections does this for you); phones use the app's port + 1
(8643 by default).

Other files in `~/.skein/`: `SOUL.md` (your instructions for Skein), `gateway.json` (bot tokens and
who's allowed), `schedules.json` (scheduled tasks), `phones.json` (paired phones),
`account.json` (your Skein key) and `spending.jsonl` (what each Claude request cost, for the
Billing page).

`SKEIN_PROVIDER` and `SKEIN_MODEL` override the provider and model; `OLLAMA_HOST` points Skein at an
Ollama server on another address. Other fields are in `skein/config.py`.

## How it works

`skein/agent.py` holds the loop: stream Claude's reply, run the tools it asks for (asking you first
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

`.github/workflows/release.yml` runs the tests on every push and pull request, builds the Windows
installer (`installer/build.ps1` gathers Python, Skein and its one dependency, `anthropic`, and
builds `Skein.exe` from `installer/app/Skein.cs` with the C# compiler that comes with Windows and
Microsoft's WebView2 SDK; Inno Setup turns them into `SkeinSetup-<version>.exe` from
`installer/skein.iss`) and tries it on a Windows machine: install, open and close the app window,
update while Skein is open, uninstall (`installer/smoke-test.ps1`). The logs it keeps include a
screenshot of the window. For pull
requests the installer is kept as a workflow artifact; for `main` it's published as a release with
its `.sha256`. The version is `pyproject.toml`'s plus the workflow's run number.

To sign the installer and `Skein.exe`, which stops the SmartScreen warning once the certificate has built up
reputation, set up [Azure Artifact Signing](https://learn.microsoft.com/azure/artifact-signing/quickstart)
and add these repository secrets: `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`,
`AZURE_SIGNING_ENDPOINT` (for example `https://eus.codesigning.azure.net/`), `AZURE_SIGNING_ACCOUNT`
and `AZURE_CERTIFICATE_PROFILE`. Without them, builds are unsigned.

The website is in `site/`. `.github/workflows/pages.yml` publishes it to GitHub Pages whenever it
(or a screenshot in `docs/`) changes on `main`; in the repository's **Settings → Pages**, set
**Source** to **GitHub Actions** once.

## Roadmap

- More places to message it from (Slack, WhatsApp, Signal)
- Let helpers continue an earlier job instead of starting fresh

## Credits

Several features (the checklist, questions with choices, project instruction files, the lists of
dangerous commands, learning in the background, background processes, the extra chat commands,
voice messages, `skein doctor` and the starter skills) are modelled on
[Hermes Agent](https://github.com/NousResearch/hermes-agent) by Nous Research, used under the MIT
licence. Training uses [Qwen](https://huggingface.co/Qwen) (Apache 2.0),
[Transformers](https://github.com/huggingface/transformers) and [PEFT](https://github.com/huggingface/peft),
and [llama.cpp](https://github.com/ggml-org/llama.cpp)'s converter (MIT). The helpers' logos come
from [Simple Icons](https://simpleicons.org) (CC0) and, for Antigravity, its own website; they are
trademarks of Anthropic, OpenAI and Google, shown only to say whose agent is doing the work.
