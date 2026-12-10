"""Skein's team: other AI agents installed on this computer that Skein can hand work to.

Each helper is driven through its official command-line tool in non-interactive
mode, signed in with the user's own account:

    Claude       Claude Code      `claude -p`        (Anthropic)
    ChatGPT      Codex CLI        `codex exec`       (OpenAI)
    Antigravity  Antigravity CLI  `agy -p`           (Google)
    Gemini       Gemini CLI       `gemini`           (Google)

Skein (often a small local model) acts as the lead: it splits a job up, sends each
part to the helper best suited to it, and checks and combines the results.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import billing
from .config import Config

IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010
# Above this, a prompt goes through stdin rather than the command line.
MAX_ARG_PROMPT = 8000

LOOK_RULE = (
    "Only read and investigate. Do not create, change or delete any files, and do not run "
    "commands that change anything."
)


class HelperError(Exception):
    pass


@dataclass(frozen=True)
class Helper:
    key: str
    name: str  # what people call it
    product: str  # the tool Skein drives
    maker: str
    binaries: tuple[str, ...]
    good_at: str
    account: str
    install_windows: str
    install_posix: str
    login_args: tuple[str, ...]
    experimental: bool = False
    # Asks for approval even in "look" mode (its read-only mode isn't enforced).
    always_ask: bool = False


HELPERS: dict[str, Helper] = {
    h.key: h
    for h in [
        Helper(
            key="claude",
            name="Claude",
            product="Claude Code",
            maker="Anthropic",
            binaries=("claude",),
            good_at="building and fixing code across many files, careful reasoning, reviewing work "
            "and clear writing (the strongest coder of the team)",
            account="a Claude Pro or Max plan (the free plan doesn't include Claude Code)",
            install_windows="irm https://claude.ai/install.ps1 | iex",
            install_posix="curl -fsSL https://claude.ai/install.sh | bash",
            login_args=(),
        ),
        Helper(
            key="chatgpt",
            name="ChatGPT",
            product="Codex CLI",
            maker="OpenAI",
            binaries=("codex",),
            good_at="coding, running and testing code, and a strong second opinion on Claude's work",
            account="a ChatGPT plan (Plus or higher)",
            install_windows="irm https://chatgpt.com/codex/install.ps1 | iex",
            install_posix="curl -fsSL https://chatgpt.com/codex/install.sh | sh",
            login_args=("login",),
        ),
        Helper(
            key="antigravity",
            name="Antigravity",
            product="Antigravity CLI",
            maker="Google",
            binaries=("agy",),
            good_at="building features and coding with Google's Gemini models",
            account="a Google account",
            install_windows="irm https://antigravity.google/cli/install.ps1 | iex",
            install_posix="curl -fsSL https://antigravity.google/cli/install.sh | bash",
            login_args=("login",),
            # Its plan mode starts read-only but isn't guaranteed to stay that way.
            always_ask=True,
        ),
        Helper(
            key="gemini",
            name="Gemini",
            product="Gemini CLI",
            maker="Google",
            binaries=("gemini",),
            good_at="reading very large files or whole folders at once, summarising, and web research",
            account="a Google account (free)",
            install_windows=(
                "winget install -e --id OpenJS.NodeJS.LTS --accept-source-agreements "
                "--accept-package-agreements; "
                "$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + "
                "[Environment]::GetEnvironmentVariable('Path','User'); "
                "npm install -g @google/gemini-cli"
            ),
            install_posix="npm install -g @google/gemini-cli",
            login_args=(),
        ),
    ]
}


# -- finding the tools ---------------------------------------------------------


def _extra_dirs() -> list[Path]:
    home = Path.home()
    dirs = [home / ".local" / "bin"]
    if IS_WINDOWS:
        for var, sub in (("APPDATA", "npm"), ("LOCALAPPDATA", "Microsoft/WinGet/Links")):
            if os.environ.get(var):
                dirs.append(Path(os.environ[var]) / sub)
    else:
        dirs += [home / ".npm-global" / "bin", Path("/usr/local/bin"), Path("/opt/homebrew/bin")]
    return dirs


def find_executable(helper: Helper, config: Config) -> str | None:
    override = (config.team.get(helper.key) or {}).get("command")
    if override:
        return override if Path(override).exists() or shutil.which(override) else None
    for name in helper.binaries:
        found = shutil.which(name)
        if found:
            return found
        for d in _extra_dirs():
            for suffix in ((".exe", ".cmd") if IS_WINDOWS else ("",)):
                p = d / (name + suffix)
                if p.is_file():
                    return str(p)
    return None


def status(config: Config) -> list[dict]:
    out = []
    for h in HELPERS.values():
        exe = find_executable(h, config)
        out.append(
            {
                "key": h.key,
                "name": h.name,
                "product": h.product,
                "maker": h.maker,
                "installed": exe is not None,
                "path": exe,
                "account": h.account,
                "good_at": h.good_at,
                "experimental": h.experimental,
                "install": h.install_windows if IS_WINDOWS else h.install_posix,
                "login": " ".join((h.binaries[0], *h.login_args)),
            }
        )
    return out


# -- running a job -------------------------------------------------------------


def _arg_safe(exe: str, task: str) -> bool:
    """Whether the prompt can go on the command line. Batch-file shims (npm's .cmd)
    run through cmd.exe, which can't quote arbitrary text safely: use stdin for those."""
    if len(task) > MAX_ARG_PROMPT:
        return False
    return not (IS_WINDOWS and exe.lower().endswith((".cmd", ".bat")))


def build_command(
    helper: Helper,
    exe: str,
    task: str,
    mode: str,
    workdir: str,
    answer_file: str,
    timeout_min: int,
    extra: list[str] | tuple[str, ...] = (),
) -> tuple[list[str], str | None]:
    """Return (argv, stdin text). `extra` are the user's own flags (e.g. a model choice)."""
    work = mode == "work"
    on_cmdline = _arg_safe(exe, task)
    extra = [str(a) for a in extra]
    if helper.key == "claude":
        # stream-json reports each step as it happens, so the app can show progress.
        argv = [exe, "-p", "--output-format", "stream-json", "--verbose",
                "--permission-mode", "bypassPermissions" if work else "plan", *extra]
        return (argv + [task], None) if on_cmdline else (argv, task)
    if helper.key == "chatgpt":
        argv = [exe, "exec", "--skip-git-repo-check", "--color", "never", "-C", workdir,
                "-s", "workspace-write" if work else "read-only", "-o", answer_file, *extra]
        return (argv + [task], None) if on_cmdline else (argv + ["-"], task)
    if helper.key == "gemini":
        argv = [exe, "--approval-mode", "yolo" if work else "plan", "--output-format", "json", *extra]
        return (argv + ["-p", task], None) if on_cmdline else (argv, task)
    if helper.key == "antigravity":
        # Headless mode with one JSON answer on stdout. It stops itself a minute before
        # Skein would, so a slow job still comes back with what it had done.
        seconds = timeout_min * 60
        argv = [exe, *(["--dangerously-skip-permissions"] if work else ["--mode", "plan"]),
                "--output-format", "json", "--print-timeout", f"{seconds - 60 if seconds > 120 else seconds}s",
                *extra]
        if on_cmdline:
            return argv + ["-p", task], None
        # Its print mode takes the prompt only as an argument, so a long one goes in a
        # file next to the answer, in a folder it's allowed to read.
        task_file = Path(answer_file).with_name("task.md")
        task_file.write_text(task, encoding="utf-8")
        return argv + ["--add-dir", str(task_file.parent), "-p",
                       f"Your task is in this file. Read it and do what it says: {task_file}"], None
    raise HelperError(f"unknown helper {helper.key}")


def _json_object(text: str) -> dict | None:
    text = text.strip()
    for candidate in (text, text[text.find("{") : text.rfind("}") + 1] if "{" in text else ""):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def extract_answer(helper: Helper, stdout: str, answer_file: Path) -> tuple[str, bool]:
    """Return (answer, failed)."""
    if helper.key == "claude":
        for line in reversed(stdout.splitlines()):
            data = _json_object(line) if line.lstrip().startswith("{") else None
            if data is not None and data.get("type") == "result":
                return str(data.get("result") or ""), bool(data.get("is_error"))
        data = _json_object(stdout)
        if data is not None and "result" in data:
            return str(data.get("result") or ""), bool(data.get("is_error"))
    if helper.key == "gemini":
        data = _json_object(stdout)
        if data is not None:
            if data.get("error"):
                err = data["error"]
                return str(err.get("message") if isinstance(err, dict) else err), True
            if "response" in data:
                return str(data.get("response") or ""), False
    if helper.key == "antigravity":
        data = _json_object(stdout)
        if data is not None and "status" in data:
            answer = str(data.get("response") or "").strip()
            denied = [str(d.get("action") or d) if isinstance(d, dict) else str(d)
                      for d in data.get("denied_actions") or []]
            if denied:
                answer += "\n\n(It wasn't allowed to: " + "; ".join(_short(d) for d in denied[:5]) + ")"
            if data.get("finished_reason") == "print_timeout":
                return "It ran out of time. What it had done so far:\n" + answer, True
            if str(data.get("status")).upper() != "SUCCESS":
                err = data.get("error")
                err = err.get("message") if isinstance(err, dict) else err
                return str(err or answer or f"it ended with status {data.get('status')}"), True
            return answer, False
    if helper.key == "chatgpt" and answer_file.is_file():
        text = answer_file.read_text(encoding="utf-8", errors="replace").strip()
        if text:
            return text, False
    return stdout.strip(), False


# How long a helper may keep running after it has printed its whole answer.
AFTER_ANSWER_GRACE = 30.0


def _finished_json(path: Path) -> bool:
    """Whether the file holds a complete JSON answer (one with a status)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    data = _json_object(text) if text.rstrip().endswith("}") else None
    return data is not None and "status" in data


def _kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=15,
            )
        else:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        proc.kill()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        pass


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _short(value: object, n: int = 140) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def progress_line(helper: Helper, line: str) -> str:
    """One line of a helper's output as people can read it ("" to skip it)."""
    line = _ANSI.sub("", line).rstrip()
    if not line.strip():
        return ""
    if helper.key == "claude" and line.lstrip().startswith("{"):
        try:
            event = json.loads(line)
        except ValueError:
            return ""
        if event.get("type") != "assistant":
            return ""
        parts = []
        for block in (event.get("message") or {}).get("content") or []:
            if block.get("type") == "tool_use":
                args = block.get("input") or {}
                detail = next((args[k] for k in ("command", "file_path", "path", "pattern", "url", "query",
                                                 "description") if args.get(k)), "")
                parts.append(f"▸ {block.get('name', 'tool')} {_short(detail)}".rstrip())
            elif block.get("type") == "text" and block.get("text", "").strip():
                parts.append(_short(block["text"].strip().splitlines()[0]))
        return "\n".join(parts)
    if helper.key in ("gemini", "antigravity") and (line[:1].isspace() or line.startswith(("{", "}", '"'))):
        return ""  # its JSON answer, shown once it's done
    return _short(line, 300)


class _Tail:
    """Follows a file another program is writing, a line at a time."""

    def __init__(self, path: Path):
        self.path, self.pos, self.rest = path, 0, b""

    def lines(self) -> list[str]:
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                data = f.read()
        except OSError:
            return []
        self.pos += len(data)
        data = self.rest + data
        *done, self.rest = data.split(b"\n")
        return [d.decode("utf-8", "replace") for d in done]


def _tail(text: str, n: int = 1500) -> str:
    text = text.strip()
    return text if len(text) <= n else "..." + text[-n:]


def _duration(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60} min {seconds % 60} s" if seconds >= 60 else f"{seconds} s"


def run(
    key: str,
    task: str,
    mode: str,
    workdir: str,
    config: Config,
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[str], None] = lambda _text: None,
) -> str:
    helper = HELPERS.get(key)
    if helper is None:
        raise HelperError(f"There's no helper called '{key}'. Choose one of: {', '.join(HELPERS)}.")
    exe = find_executable(helper, config)
    if exe is None:
        raise HelperError(
            f"{helper.name} ({helper.product}) isn't installed on this computer. Tell the user they "
            f"can add it from the Team panel in the Skein app (it needs {helper.account}), or do the "
            "work another way."
        )
    if not os.path.isdir(workdir):
        raise HelperError(f"Folder does not exist: {workdir}")
    started = time.monotonic()
    ok = False
    try:
        out = _run(helper, exe, task, mode, workdir, config, cancelled, progress)
        ok = True
        return out
    finally:
        billing.record_helper(config, helper=helper.key, ok=ok, seconds=time.monotonic() - started)


def _run(helper: Helper, exe: str, task: str, mode: str, workdir: str, config: Config,
         cancelled: Callable[[], bool], progress: Callable[[str], None]) -> str:
    if mode != "work":
        task = f"{task}\n\n{LOOK_RULE}"

    timeout = max(1, int(config.team_timeout))
    with tempfile.TemporaryDirectory(prefix="skein-team-") as tmp:
        tmpdir = Path(tmp)
        answer_file = tmpdir / "answer.md"
        extra = (config.team.get(helper.key) or {}).get("args") or []
        argv, stdin_text = build_command(
            helper, exe, task, mode, workdir, str(answer_file), max(1, timeout // 60), extra
        )
        env = dict(os.environ, NO_COLOR="1")
        if helper.key == "antigravity":
            env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"  # no updating itself in the middle of a job
        out_path, err_path = tmpdir / "stdout.txt", tmpdir / "stderr.txt"
        started = time.monotonic()
        with open(out_path, "wb") as out_f, open(err_path, "wb") as err_f:
            kwargs: dict = {}
            if IS_WINDOWS:
                kwargs["creationflags"] = CREATE_NO_WINDOW
            else:
                kwargs["start_new_session"] = True
            try:
                proc = subprocess.Popen(
                    argv,
                    cwd=workdir,
                    stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                    stdout=out_f,
                    stderr=err_f,
                    env=env,
                    **kwargs,
                )
            except OSError as e:
                raise HelperError(f"Couldn't start {helper.product} ({exe}): {e}") from e
            if stdin_text is not None:
                try:
                    proc.stdin.write(stdin_text.encode("utf-8"))
                    proc.stdin.close()
                except OSError:
                    pass
            reason = None
            tails = [_Tail(out_path), _Tail(err_path)]

            def report() -> None:
                for tail in tails:
                    for raw in tail.lines():
                        shown = progress_line(helper, raw)
                        if shown:
                            progress(shown + "\n")

            answered_at = None
            try:
                while proc.poll() is None:
                    report()
                    if helper.key == "antigravity":
                        # Some versions hang on after printing their answer; give it a
                        # moment to exit on its own, then take the answer and stop it.
                        if answered_at is None and _finished_json(out_path):
                            answered_at = time.monotonic()
                        if answered_at is not None and time.monotonic() - answered_at > AFTER_ANSWER_GRACE:
                            _kill_tree(proc)
                            break
                    if cancelled():
                        reason = "stopped"
                        break
                    if time.monotonic() - started > timeout:
                        reason = "timeout"
                        break
                    time.sleep(0.25)
            except KeyboardInterrupt:
                _kill_tree(proc)
                raise
            if reason:
                _kill_tree(proc)
            report()
        elapsed = time.monotonic() - started
        stdout = out_path.read_text(encoding="utf-8", errors="replace")
        stderr = err_path.read_text(encoding="utf-8", errors="replace")
        answer, failed = extract_answer(helper, stdout, answer_file)

    if reason == "stopped":
        raise KeyboardInterrupt
    if reason == "timeout":
        partial = f"\nWhat it had written so far:\n{_tail(answer)}" if answer else ""
        raise HelperError(
            f"{helper.name} didn't finish within {_duration(timeout)} and was stopped.{partial}"
        )
    if failed or (proc.returncode != 0 and not answer) or not answer:
        detail = _tail(answer or stderr or stdout) or f"exit code {proc.returncode}, no output"
        hint = ""
        lowered = (answer + stderr + stdout).lower()
        if any(w in lowered for w in ("log in", "login", "sign in", "authenticat", "credential", "api key")):
            hint = (
                f"\nIt looks like {helper.name} isn't signed in. Tell the user to click Sign in next "
                f"to {helper.name} in Skein's Team panel."
            )
        raise HelperError(f"{helper.name} couldn't do it ({_duration(elapsed)}):\n{detail}{hint}")
    return f"{helper.name} finished in {_duration(elapsed)}. Its answer:\n\n{answer}"


# -- install and sign in (opens a window the user can see) -----------------------


def open_console(script: str, title: str) -> None:
    """Run a PowerShell script in a new, visible console window (Windows only)."""
    if not IS_WINDOWS:
        raise HelperError("Opening a terminal window is only supported on Windows.")
    full = f"$Host.UI.RawUI.WindowTitle = '{title}'; {script}"
    subprocess.Popen(
        ["powershell", "-NoExit", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", full],
        creationflags=CREATE_NEW_CONSOLE,
        cwd=str(Path.home()),
    )


def open_install(key: str) -> None:
    h = HELPERS[key]
    open_console(
        f"Write-Host 'Installing {h.product} for Skein...' -ForegroundColor Cyan; {h.install_windows}; "
        f"Write-Host ''; Write-Host 'Done. Close this window, then click Sign in next to {h.name} in Skein.' "
        "-ForegroundColor Green",
        f"Install {h.product}",
    )


def open_login(key: str, config: Config) -> None:
    h = HELPERS[key]
    exe = find_executable(h, config)
    if exe is None:
        raise HelperError(f"{h.product} isn't installed yet.")
    args = " ".join(h.login_args)
    open_console(
        f"Write-Host 'Sign in to {h.name} in the browser window that opens. "
        f"When it says you are signed in, type /exit (or press Ctrl+C) and close this window.' "
        f"-ForegroundColor Cyan; & '{exe.replace(chr(39), chr(39) * 2)}' {args}",
        f"Sign in to {h.name}",
    )


# -- what the lead agent is told ---------------------------------------------------


def prompt_section(config: Config) -> str:
    rows = status(config)
    ready = [r for r in rows if r["installed"]]
    if not ready:
        return (
            "# Your team\nNo helper agents are installed yet. If the user asks for Claude, ChatGPT, "
            "Antigravity or Gemini to help, tell them to add one from the Team panel in the Skein app."
        )
    lines = [
        "# Your team",
        "You lead a team of AI agents on this computer. Hand work to them with the delegate tool:",
    ]
    for r in ready:
        note = " (experimental: can be slow or fail; prefer another helper for important work)" if r[
            "experimental"] else ""
        lines.append(f"- {r['key']}: {r['name']} by {r['maker']}. Good at {r['good_at']}.{note}")
    missing = [r["name"] for r in rows if not r["installed"]]
    if missing:
        lines.append(f"Not installed: {', '.join(missing)}.")
    lines.append(
        "How to lead:\n"
        "- Do quick, simple things yourself. Delegate real work: writing or fixing code, building "
        "things, research, long documents.\n"
        "- Helpers can't see this conversation. Give each one a complete task: the goal, the folder, "
        "the files involved, any constraints, and exactly what to report back.\n"
        "- Split big jobs into steps and give each step to the helper that suits it best. Pass "
        "results from one helper to the next in the task text.\n"
        "- Helpers can work at the same time. When steps don't depend on each other (two reviews, "
        "research while another helper builds), call delegate for each of them in the same reply and "
        "they run side by side. When a step needs another's result, wait for that result first.\n"
        "- For anything important, have a second helper review the first one's work (mode look), "
        "then send fixes back.\n"
        "- Use mode look for questions and reviews, mode work only when files must change.\n"
        "- If the user writes @claude, @chatgpt, @antigravity or @gemini, give that part of the job "
        "to that helper.\n"
        "- When they're done, check the result yourself (read the files, run it) and tell the user "
        "plainly what each helper did."
    )
    return "\n".join(lines)
