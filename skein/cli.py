"""Command-line interface: an interactive chat, or one-shot with a prompt argument."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .config import Config
from .display import summarize_args
from .errors import friendly_error
from .session import Session
from .updates import current_version

try:  # line editing and history where available
    import readline
except ImportError:  # pragma: no cover - Windows without pyreadline
    readline = None  # type: ignore[assignment]

if sys.platform == "win32":
    # Print emoji and non-Latin text without crashing, and turn on ANSI colors
    # in the classic Windows console.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    os.system("")

COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if COLOR else text


def dim(t: str) -> str:
    return _c("2", t)


def cyan(t: str) -> str:
    return _c("36", t)


def red(t: str) -> str:
    return _c("31", t)


def yellow(t: str) -> str:
    return _c("33", t)


HELP = """\
Commands:
  /help              show this help
  /new               start a fresh session
  /sessions          list recent sessions
  /resume <id>       resume a session (id from /sessions)
  /memory            show what Skein remembers
  /skills            list Skein's skills
  /auto              toggle asking before commands and file writes
  /thinking          toggle showing Claude's reasoning summaries (from the next session)
  /usage             token usage this session
  /exit              quit (Ctrl-D works too)"""


class ConsoleUI:
    def __init__(self) -> None:
        self._mid_line = False

    def _newline_if_needed(self) -> None:
        if self._mid_line:
            print()
            self._mid_line = False

    def text(self, delta: str) -> None:
        print(delta, end="", flush=True)
        self._mid_line = not delta.endswith("\n")

    def thinking(self, delta: str) -> None:
        print(dim(delta), end="", flush=True)
        self._mid_line = not delta.endswith("\n")

    def block_end(self) -> None:
        self._newline_if_needed()

    def tool_call(self, name: str, args: dict) -> None:
        self._newline_if_needed()
        print(cyan(f"⚙ {name}") + " " + dim(summarize_args(name, args)))

    def tool_result(self, name: str, output: str, is_error: bool) -> None:
        lines = output.strip().splitlines()
        shown = lines[:4]
        more = f"  … {len(lines) - 4} more lines" if len(lines) > 4 else ""
        paint = red if is_error else dim
        for line in shown:
            print(paint("  │ " + line[:200]))
        if more:
            print(dim(more))

    def server_tool(self, name: str, args: dict) -> None:
        self._newline_if_needed()
        print(cyan(f"🌐 {name}") + " " + dim(summarize_args(name, args)))

    def notice(self, message: str) -> None:
        self._newline_if_needed()
        print(yellow(message))

    def approve(self, description: str) -> bool:
        self._newline_if_needed()
        print(yellow("Approval needed: ") + description)
        while True:
            try:
                answer = input(yellow("Allow? [y]es / [n]o / [a]lways this session: ")).strip().lower()
            except EOFError:
                return False
            if answer in ("y", "yes"):
                return True
            if answer in ("n", "no", ""):
                return False
            if answer in ("a", "always"):
                self.always = True
                return True

    def ask(self, question: str, choices: list) -> str | None:
        self._newline_if_needed()
        print(cyan("? ") + question)
        for i, c in enumerate(choices, 1):
            print(f"  {i}. {c}")
        try:
            answer = input(cyan("Your answer" + (" (a number or your own words)" if choices else "") + ": ")).strip()
        except EOFError:
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(choices):
            return choices[int(answer) - 1]
        return answer or None


def _make_client(config: Config):
    from .cloud import claude_client

    return claude_client(config)


def _print_credentials_help() -> None:
    from .errors import NO_CREDENTIALS

    print(red(NO_CREDENTIALS))


def _run_turn(agent, text: str) -> bool:
    """Run one user message. Returns False if Skein should exit."""
    try:
        agent.run(text)
        agent.ui.block_end()
    except KeyboardInterrupt:
        agent.ui.notice("\nInterrupted.")
    except Exception as e:  # noqa: BLE001 - explained below, or re-raised
        explained = friendly_error(e, agent.config.active_model)
        if explained is None:
            raise
        message, fatal = explained
        agent.ui.notice(message)
        return not fatal
    return True


def _always_hook(agent) -> None:
    """Let the UI's 'always' answer switch approvals off for the session."""
    ui = agent.ui
    original = ui.approve

    def approve(description: str) -> bool:
        ok = original(description)
        if getattr(ui, "always", False):
            agent.config.approvals = "auto"
            ui.always = False
            ui.notice("Approvals off for this session (/auto to turn back on).")
        return ok

    ui.approve = approve


def _new_agent(config: Config, client, ui, session: Session | None = None):
    from .agent import Agent

    agent = Agent(config, client, ui, cwd=Path.cwd(), session=session)
    _always_hook(agent)
    return agent


def _handle_command(line: str, agent, config: Config, client, ui):
    """Returns the (possibly new) agent, or None to exit."""
    cmd, _, arg = line.partition(" ")
    arg = arg.strip()
    if cmd in ("/exit", "/quit"):
        return None
    if cmd == "/help":
        print(HELP)
    elif cmd == "/new":
        agent = _new_agent(config, client, ui)
        print(dim(f"New session {agent.session.id}"))
    elif cmd == "/sessions":
        for sid in Session.list_ids(config)[:15]:
            try:
                title = Session.load(config, sid).title
            except Exception:  # noqa: BLE001
                title = "?"
            print(f"  {sid}  {dim(title)}")
    elif cmd == "/resume":
        if not arg:
            print("Usage: /resume <id>")
        else:
            try:
                agent = _new_agent(config, client, ui, Session.load(config, arg))
                print(dim(f"Resumed {arg} ({len(agent.session.messages)} messages)"))
            except FileNotFoundError:
                print(red(f"No session {arg}"))
    elif cmd == "/memory":
        print(agent.memory.render())
    elif cmd == "/skills":
        skills = agent.skills.list()
        if not skills:
            print(dim("No skills yet. Skein writes them as it learns how to do things."))
        for s in skills:
            print(f"  {cyan(s.name)}  {s.description}")
    elif cmd == "/auto":
        config.approvals = "ask" if config.approvals == "auto" else "auto"
        print(dim(f"Approvals: {'asking first' if config.approvals == 'ask' else 'off (runs everything)'}"))
    elif cmd == "/thinking":
        config.show_thinking = not config.show_thinking
        print(dim(f"Reasoning summaries {'on' if config.show_thinking else 'off'} from the next session (/new)."))
    elif cmd == "/usage":
        u = agent.usage
        print(
            f"input {u['input']:,}  output {u['output']:,}  "
            f"cache read {u['cache_read']:,}  cache write {u['cache_write']:,}"
        )
    else:
        print(f"Unknown command {cmd}. /help lists them.")
    return agent


def interactive(agent, config: Config, client, ui) -> None:
    hist = config.home / "history"
    if readline is not None:
        try:
            readline.read_history_file(hist)
        except OSError:
            pass
    print(cyan(f"Skein {current_version()}") + dim(f"  ·  {config.active_model}  ·  {agent.cwd}  ·  /help for commands"))
    try:
        while True:
            try:
                line = input(cyan("› ")).strip()
            except KeyboardInterrupt:
                print()
                continue
            except EOFError:
                print()
                break
            if not line:
                continue
            if line.startswith("/"):
                agent = _handle_command(line, agent, config, client, ui)
                if agent is None:
                    break
                continue
            if not _run_turn(agent, line):
                break
    finally:
        if readline is not None:
            try:
                readline.set_history_length(1000)
                readline.write_history_file(hist)
            except OSError:
                pass


def team_main(args: list[str]) -> int:
    """`skein team`: which helper agents are installed. `skein team test <name>`: try one."""
    from . import team

    config = Config.load()
    if args[:1] == ["test"]:
        key = args[1]
        if key not in team.HELPERS:
            print(red(f"No helper called {key}. Choose one of: {', '.join(team.HELPERS)}"))
            return 1
        print(dim(f"Asking {team.HELPERS[key].name} to reply..."))
        try:
            print(team.run(key, "Reply with just the word READY.", "look", str(Path.home()), config))
            return 0
        except team.HelperError as e:
            print(red(str(e)))
            return 1
    print("Skein's team: AI agents Skein can hand work to.\n")
    for h in team.status(config):
        mark = cyan("installed") if h["installed"] else yellow("not installed")
        exp = dim(" (experimental)") if h["experimental"] else ""
        print(f"  {h['key']:<12} {h['name']} ({h['product']}, {h['maker']}): {mark}{exp}")
        if h["installed"]:
            print(dim(f"               sign in once with: {h['login']}    test: skein team test {h['key']}"))
        else:
            print(dim(f"               needs {h['account']}. Install: {h['install']}"))
    print(dim("\nOr add them from the Team panel in the app (skein ui)."))
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["ui"]:
        from .web.server import main as ui_main

        return ui_main(argv[1:])
    if argv[:1] == ["gateway"]:
        from .gateway.cli import main as gateway_main

        return gateway_main(argv[1:])
    if argv[:1] == ["doctor"]:
        from .doctor import main as doctor_main

        return doctor_main(argv[1:])
    if argv[:1] == ["model"]:
        from .own_model import main as model_main

        return model_main(argv[1:])
    if argv[:1] == ["host"]:
        from .host import main as host_main

        return host_main(argv[1:])
    if argv[:1] == ["update"]:
        from .updates import main as update_main

        return update_main(argv[1:])
    if argv == ["team"] or (len(argv) == 3 and argv[:2] == ["team", "test"]):
        return team_main(argv[1:])
    parser = argparse.ArgumentParser(prog="skein", description="A personal AI agent for your terminal.")
    parser.add_argument("prompt", nargs="*", help="Run this one request and exit. `skein ui` opens the app window; "
                        "`skein gateway` runs Telegram, Discord and scheduled tasks without it; "
                        "`skein doctor` checks your setup; `skein model` makes and trains your own model; "
                        "`skein update` updates Skein.")
    parser.add_argument("-c", "--continue", dest="cont", action="store_true", help="Resume the latest session.")
    parser.add_argument("-r", "--resume", metavar="ID", help="Resume a session by id.")
    parser.add_argument("--ollama", action="store_true", help="Use a free local model through Ollama.")
    parser.add_argument("--claude", action="store_true", help="Use Claude through the Anthropic API.")
    parser.add_argument("-m", "--model", help="Model to use, e.g. claude-opus-5-5, or qwen3:8b with Ollama.")
    parser.add_argument("--yolo", action="store_true", help="Don't ask before commands and file writes.")
    parser.add_argument("--no-web", action="store_true", help="Turn off web search and fetch.")
    parser.add_argument("--version", action="version", version=f"Skein {current_version()}")
    args = parser.parse_args(argv)

    config = Config.load()
    try:
        from .starter_skills import install

        install(config)
    except OSError:
        pass
    if args.ollama:
        config.provider = "ollama"
    elif args.claude:
        config.provider = "anthropic"
    if args.model:
        config.set_model(args.model)
    if args.yolo:
        config.approvals = "auto"
    if args.no_web:
        config.web_tools = False
    config.ensure_dirs()

    session = None
    if args.resume or args.cont:
        sid = args.resume or next(iter(Session.list_ids(config)), None)
        if sid is None:
            print(red("No saved sessions to resume."))
            return 1
        try:
            session = Session.load(config, sid)
        except FileNotFoundError:
            print(red(f"No session {sid}"))
            return 1

    client = None
    if not config.open_model:
        try:
            client = _make_client(config)
        except Exception as e:  # noqa: BLE001 - e.g. missing credentials
            print(red(f"Couldn't create the Anthropic client: {e}"))
            _print_credentials_help()
            return 1

    ui = ConsoleUI()
    agent = _new_agent(config, client, ui, session)

    if args.prompt:
        ok = _run_turn(agent, " ".join(args.prompt))
        return 0 if ok else 1
    interactive(agent, config, client, ui)
    return 0


if __name__ == "__main__":
    sys.exit(main())
