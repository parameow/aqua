"""Open the app window without a console window. The installer's shortcuts run

    pythonw.exe -I -m skein.launch

pythonw has no console, and every console program started from it (the commands Skein runs,
git, nvidia-smi, pip) would open a window of its own. So this starts `python.exe -m skein ui`
with a console that has no window: the programs it starts share that console, and nothing pops
up. What `skein ui` prints goes to ~/.skein/ui.log. Arguments are passed on (e.g. --no-browser).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000
LOG_LIMIT = 1_000_000


def _log():
    try:
        from .config import skein_home

        path = skein_home() / "ui.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > LOG_LIMIT:
            path.write_text("", encoding="utf-8")
        return path.open("a", encoding="utf-8")
    except OSError:
        return subprocess.DEVNULL


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    exe = Path(sys.executable)
    python = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
    if not python.exists():
        python = exe
    out = _log()
    try:
        subprocess.Popen([str(python), "-I", "-m", "skein", "ui", *args], cwd=str(Path.home()), close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                         creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
    finally:
        if out is not subprocess.DEVNULL:
            out.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
