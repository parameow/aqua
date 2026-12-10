"""Safe folders: if you pick some, Skein only works with files inside them.

An empty list (the default) means no limit, the way Skein has always worked. With a list:

- The file tools (read, write, edit, list, search) refuse any path outside every safe folder.
  Paths are compared after expanding ~, making them absolute, following .. and links (symlinks
  and Windows junctions), and ignoring upper/lower case on Windows, so none of those is a way out.
  Skein's own folder (~/.skein: memory, skills, chats) is always allowed.
- Shell commands and helper agents can't be fenced in like that: a command can reach any file
  you can. So for them this is a guard rail, not a sandbox. A command that runs in a folder
  outside the safe folders, or names a path outside them, always asks first, even with
  approvals switched off.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from .base import ToolError

IS_WINDOWS = sys.platform == "win32"


def chosen(config) -> list[str]:
    """The safe folders as saved (empty: no limit)."""
    value = getattr(config, "safe_folders", None) or []
    if isinstance(value, str):  # one folder typed into config.json without the [ ]
        value = [value]
    return [str(f).strip() for f in value if str(f).strip()]


def limited(config) -> bool:
    return bool(chosen(config))


def real(path, base=None) -> Path:
    """The full, real path: ~ expanded, relative paths taken from base, .. and links resolved."""
    p = Path(os.path.expanduser(str(path)))
    if not p.is_absolute():
        # On Windows "/x" has no drive: it means the drive of the folder it's used in.
        p = Path(base if base is not None else os.getcwd()) / p
    return p.resolve()


def _key(p: Path) -> str:
    """For comparing: Windows ignores upper and lower case (and / versus \\)."""
    return os.path.normcase(str(p))


def _within(key: str, root: str) -> bool:
    return key == root or key.startswith(root if root.endswith(os.sep) else root + os.sep)


def roots(config) -> list[Path]:
    """The real paths of the safe folders plus Skein's own folder; empty when there's no limit."""
    folders = chosen(config)
    if not folders:
        return []
    out = []
    for f in folders + [str(config.home)]:
        p = Path(os.path.expanduser(f))
        if not p.is_absolute():
            continue  # only full paths count; the settings page never saves anything else
        try:
            out.append(p.resolve())
        except (OSError, RuntimeError):
            continue
    return out


def allowed(path, config, base=None) -> bool:
    """True when the path is inside a safe folder, or there's no limit."""
    if not limited(config):
        return True
    folders = roots(config)
    try:
        key = _key(real(path, base))
    except (OSError, RuntimeError, ValueError):
        return False  # a link loop or an unreadable path: don't guess
    return any(_within(key, _key(r)) for r in folders)


def describe(config) -> str:
    return "; ".join(chosen(config))


def check(path, config) -> None:
    """Raise a ToolError the model can act on if the path is outside the safe folders."""
    if allowed(path, config):
        return
    raise ToolError(
        f"{path} is outside the folders the user lets Skein use (their safe folders: {describe(config)}). "
        "Don't try to reach it another way, such as with a shell command. If you need it, ask the user "
        "to add that folder under Settings → Safe folders, or to copy what you need into one of them."
    )


# --- shell commands ------------------------------------------------------------
# A command can do anything, so this only looks for the obvious: the folder it runs in, and paths
# written out in it (C:\..., /..., ~, $HOME, %USERPROFILE%, ..\..). Enough to ask before a command
# wanders off; not enough to stop one that's trying to hide where it goes.

_TOKEN = re.compile(r'"([^"]*)"|\'([^\']*)\'|([^\s;&|<>()"\']+)')
_VAR = re.compile(
    r"\$\{env:([A-Za-z_][\w()]*)\}|\$env:([A-Za-z_]\w*)|%([A-Za-z_][\w()]*)%|\$\{([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*)",
    re.I,
)
_DRIVE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s,;|<>\"']*|^[A-Za-z]:$")
_DOTDOT = re.compile(r"(?:^|[\\/])\.\.(?:$|[\\/])")
_DEVICES = {"/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/zero",
            "/dev/random", "/dev/urandom"}


def _expand(word: str) -> str:
    """Fill in environment variables ($HOME, $env:USERPROFILE, %APPDATA%, ${HOME})."""
    def sub(m: re.Match) -> str:
        name = next(g for g in m.groups() if g)
        if name.upper() == "HOME":  # PowerShell's $HOME is the home folder even with no HOME variable
            return os.environ.get("HOME") or str(Path.home())
        return os.environ.get(name, m.group(0))
    return _VAR.sub(sub, word)


_PATHLIKE = re.compile(r"^(?:[A-Za-z]:(?:[\\/]|$)|\\\\|~(?:[\\/]|$)|/|\.\.(?:[\\/]|$))")


def _words(command: str):
    """The command's words. A quoted path is one word, spaces and all ("C:\\My Files\\a.txt");
    other quoted text may be a command of its own (bash -c "..."), so its words are looked at."""
    for m in _TOKEN.finditer(command):
        bare = m.group(3)
        if bare is not None:
            yield bare, False
            continue
        text = m.group(1) if m.group(1) is not None else m.group(2)
        whole = _expand(text).strip()
        if _PATHLIKE.match(whole):
            yield whole, True
        else:
            yield from _words(text)


def _is_path(part: str) -> bool:
    if part.startswith("/") and not part.startswith("//"):
        if part in _DEVICES or part.startswith("/dev/fd/"):
            return False
        # /s, /F, /MIR: switches for Windows commands, not folders
        return not IS_WINDOWS or bool(re.search(r"[\\/]", part[1:]))
    return bool(part == "~" or part.startswith(("~/", "~\\", "\\\\")) or _DOTDOT.search(part))


def _paths_in(word: str) -> list[str]:
    word = _expand(word)
    found = [m.group(0) for m in _DRIVE.finditer(word)]
    for part in re.split(r"[=,]", word):  # --out=/x, of=/dev/sda
        if part and not _DRIVE.match(part) and _is_path(part):
            found.append(part)
    return found


def outside(command: str, workdir, config) -> list[str]:
    """Places outside the safe folders that a shell command runs in or names. Empty if none
    (or if there's no limit)."""
    if not limited(config):
        return []
    out: list[str] = []

    def note(path) -> None:
        try:
            shown = str(real(path, workdir))
        except (OSError, RuntimeError, ValueError):
            shown = str(path)
        if not allowed(path, config, base=workdir) and shown not in out:
            out.append(shown)

    note(workdir)
    for word, whole in _words(command):
        for path in ([word] if whole and (_DRIVE.match(word) or _is_path(word)) else _paths_in(word)):
            note(path)
    return out


def warning(places: list[str]) -> str:
    """One line for an approval request."""
    shown = ", ".join(places[:3]) + (f" and {len(places) - 3} more" if len(places) > 3 else "")
    return f"This reaches outside your safe folders: {shown}."
