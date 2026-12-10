"""Commands that are too destructive to run, or risky enough to always ask about.

Two lists. BLOCKED commands are refused outright, even when the user has said "always allow":
there is no good reason for an assistant to wipe a disk or delete a home folder. RISKY commands
always ask first, even with approvals switched off, and say why.

The idea (and several patterns) come from Nous Research's Hermes Agent (MIT licence).
"""

from __future__ import annotations

import re

# A command word only counts where a command can start (not inside quoted text or arguments).
_START = r"(?:^|[;&|({`\n]\s*|\bsudo\s+(?:-\S+\s+)*|\bdoas\s+|\bexec\s+|\bxargs\s+(?:-\S+\s+)*)"
_RM_RF = r"\brm\s+(?:-[a-zA-Z]*[rR][a-zA-Z]*\s+(?:-[a-zA-Z]+\s+)*|-[a-zA-Z]*f[a-zA-Z]*\s+-[a-zA-Z]*[rR][a-zA-Z]*\s+|--recursive\s+(?:--force\s+)?)"
_SYSTEM_DIRS = r"(?:/|/\*|~|~/|~/\*|\$HOME/?|/home/?|/root/?|/etc/?|/usr/?|/var/?|/bin/?|/sbin/?|/boot/?|/lib\w*/?|/System/?|/Applications/?|/Users/?|/Library/?)"

BLOCKED: list[tuple[re.Pattern, str]] = [
    (re.compile(_RM_RF + r"(?:--no-preserve-root\s+)?['\"]?" + _SYSTEM_DIRS + r"['\"]?(?:\s|$|;|&|\|)"),
     "deletes the whole computer, a system folder or your home folder"),
    (re.compile(_START + r"mkfs(?:\.\w+)?\b"), "formats a disk"),
    (re.compile(r"\bdd\b[^\n]*\bof=/dev/(?:sd|nvme|hd|mmcblk|vd|xvd|disk|rdisk)"), "overwrites a whole disk"),
    (re.compile(r">\s*/dev/(?:sd[a-z]|nvme\d|hd[a-z]|disk\d|rdisk\d)"), "overwrites a whole disk"),
    (re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"), "a fork bomb (freezes the computer)"),
    (re.compile(_START + r"(?:shutdown|reboot|halt|poweroff)\b"), "shuts down or restarts the computer"),
    (re.compile(_START + r"(?:init|telinit)\s+[06]\b"), "shuts down or restarts the computer"),
    (re.compile(_START + r"systemctl\s+(?:-\S+\s+)*(?:poweroff|reboot|halt|kexec)\b"), "shuts down or restarts the computer"),
    (re.compile(_START + r"kill\s+-(?:9\s+|KILL\s+)?-1\b"), "kills every program"),
    (re.compile(_START + r"diskutil\s+(?:eraseDisk|eraseVolume|zeroDisk|secureErase|partitionDisk)\b", re.I), "erases a disk"),
    # Windows
    (re.compile(_START + r"format(?:\.com)?\s+[a-z]:", re.I), "formats a drive"),
    (re.compile(r"\bdiskpart\b", re.I), "changes disk partitions"),
    (re.compile(r"\bRemove-Item\b[^\n]*-Recurse[^\n]*\s['\"]?(?:[A-Za-z]:\\?|\$env:USERPROFILE|~|\$HOME)['\"]?(?:\s|$)", re.I),
     "deletes a whole drive or your home folder"),
    (re.compile(r"\b(?:rd|rmdir)\s+/s\b[^\n]*\s[A-Za-z]:\\?(?:\s|$)", re.I), "deletes a whole drive"),
    (re.compile(r"\bvssadmin\b[^\n]*\bdelete\s+shadows\b", re.I), "deletes Windows backups"),
    (re.compile(r"\bbcdedit\b", re.I), "changes how Windows starts"),
]

RISKY: list[tuple[re.Pattern, str]] = [
    (re.compile(_RM_RF), "deletes files and folders permanently (no recycle bin)"),
    (re.compile(r"\bRemove-Item\b[^\n]*-Recurse", re.I), "deletes files and folders permanently"),
    (re.compile(r"\b(?:rd|rmdir)\s+/s\b", re.I), "deletes folders permanently"),
    (re.compile(r"\b(?:del|erase)\s+(?:/\w\s+)*[^\n]*\*", re.I), "deletes many files"),
    (re.compile(r"\bfind\b[^\n]*\s-(?:delete|exec\s+rm)\b"), "deletes every file it finds"),
    (re.compile(r"\bxargs\s+(?:-\S+\s+)*rm\b"), "deletes a list of files"),
    (re.compile(r"\b(?:curl|wget|iwr|Invoke-WebRequest|irm|Invoke-RestMethod)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da|k)?sh\b|\|\s*(?:iex|Invoke-Expression)\b", re.I),
     "downloads a program from the internet and runs it straight away"),
    (re.compile(r"\b(?:ba|z)?sh\s+<\(\s*(?:curl|wget)"), "downloads a program from the internet and runs it straight away"),
    (re.compile(r"\beval\s+[\"']?\$\(\s*(?:curl|wget)"), "downloads a program from the internet and runs it straight away"),
    (re.compile(r"\bbase64\s+(?:-d|--decode)\b[^\n]*\|\s*(?:ba|z)?sh\b"), "runs hidden (encoded) commands"),
    (re.compile(r"\bgit\s+(?:-\S+\s+)*push\b[^\n]*(?:\s--force\b|\s-f\b|\s\+\S)"), "force-pushes, which can erase work on the server"),
    (re.compile(r"\bgit\s+(?:-\S+\s+)*reset\s+--hard\b"), "throws away uncommitted changes"),
    (re.compile(r"\bgit\s+(?:-\S+\s+)*clean\s+-\S*f"), "deletes files git doesn't track"),
    (re.compile(r"\bgit\s+(?:-\S+\s+)*branch\s+-D\b"), "deletes a branch even if it isn't merged"),
    (re.compile(r"\bgit\s+(?:-\S+\s+)*checkout\s+(?:--\s+)?\.(?:\s|$)"), "throws away uncommitted changes"),
    (re.compile(r"\bchmod\s+(?:-\S+\s+)*(?:777|666|o\+\w*w|a\+\w*w)\b"), "lets anyone change these files"),
    (re.compile(r"\bchmod\s+(?:-\S+\s+)*-R\b|\bchown\s+(?:-\S+\s+)*-R\b"), "changes permissions on a whole folder tree"),
    (re.compile(r"\b(?:DROP\s+(?:TABLE|DATABASE|SCHEMA)|TRUNCATE\s+TABLE)\b", re.I), "deletes a database table and its data"),
    (re.compile(r"\bDELETE\s+FROM\s+\w+(?:\s*;|\s*$|\s*[\"'])", re.I), "deletes every row of a table"),
    (re.compile(r"\bsystemctl\s+(?:-\S+\s+)*(?:stop|disable|mask)\b|\blaunchctl\s+(?:unload|remove|bootout)\b"), "stops a system service"),
    (re.compile(r"\b(?:pkill|killall)\s+-(?:9|KILL)\b|\bkill\s+-9\b|\btaskkill\b[^\n]*/F\b", re.I), "force-quits programs (unsaved work is lost)"),
    (re.compile(r"\b(?:apt(?:-get)?|dnf|yum|pacman|brew|pip3?|npm|winget|choco)\s+(?:-\S+\s+)*(?:remove|purge|uninstall|autoremove)\b", re.I),
     "uninstalls software"),
    (re.compile(r"\bdocker\s+(?:system\s+prune|volume\s+(?:rm|prune)|rm\s+-f)\b"), "deletes Docker data"),
    (re.compile(r"(?:>|\btee\b(?:\s+-a)?)\s*['\"]?(?:/etc/|~/\.ssh/|\$HOME/\.ssh/|~/\.(?:bash|zsh)rc\b|~/\.profile\b)"), "changes a system or login settings file"),
    (re.compile(r"\bsed\s+(?:-\S+\s+)*-i\b[^\n]*\s(?:/etc/|~/\.ssh/|~/\.(?:bash|zsh)rc\b)"), "changes a system or login settings file"),
    (re.compile(r"\bcrontab\s+-r\b"), "deletes all your scheduled jobs"),
    (re.compile(r"/dev/tcp/|\bnc\b[^\n]*\s-e\s|\bsocat\b[^\n]*\bexec:", re.I), "opens a remote control connection to this computer"),
    (re.compile(r"\breg\s+(?:delete|add)\b|\bSet-ItemProperty\b[^\n]*HKLM:", re.I), "changes the Windows registry"),
    (re.compile(r"\bSet-ExecutionPolicy\b[^\n]*\b(?:Unrestricted|Bypass)\b", re.I), "turns off a Windows safety setting"),
    (re.compile(r"\bsudo\b"), "runs with administrator rights"),
]

DANGER_MARK = "⚠ "


def blocked(command: str) -> str | None:
    """Why the command must never run, or None."""
    for pattern, why in BLOCKED:
        if pattern.search(command):
            return why
    return None


def risky(command: str) -> str | None:
    """Why the command needs a careful look, or None."""
    for pattern, why in RISKY:
        if pattern.search(command):
            return why
    return None


def is_danger(description: str) -> bool:
    """Approval requests that must be shown even when approvals are switched off."""
    return description.startswith(DANGER_MARK)
