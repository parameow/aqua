"""Updates for Skein installed with the Windows installer (SkeinSetup-<version>.exe).

GitHub builds an installer for every change to main and publishes it as a release, with a
.sha256 file next to it (see .github/workflows/release.yml). An installed copy looks at the
latest release when the app window starts and about once a day after that. When there's a
newer one, the app shows "Update ready — restart to install". Clicking it, or running
`skein update`, downloads the installer, checks it against the release's SHA-256, closes
Skein, runs the installer silently and opens Skein again.

    skein update            install a newer version, if there is one
    skein update --check    only say whether there is one

Turn the daily check off in Settings, or with "update_check": false in ~/.skein/config.json.

The installer puts build.json (its version and repository) next to this file. Copies installed
another way (install.ps1, install.sh, pip) don't have it and can't update themselves like this:
they only get a note saying how to update. Nothing here reads or changes ~/.skein, apart from
the settings in config.json.

SKEIN_UPDATE_URL replaces GitHub's "latest release" address (the installer's own test uses it).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import __version__

REPO = "parameow/skein"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
BUILD_FILE = Path(__file__).with_name("build.json")
CHECK_EVERY = 24 * 3600
MAX_INSTALLER_BYTES = 500 * 1024 * 1024
INSTALLER_NAME = re.compile(r"SkeinSetup-[0-9][0-9A-Za-z.\-]*\.exe")
SHA256 = re.compile(r"\b[0-9a-fA-F]{64}\b")
# What the updater passes to the installer: no windows, no questions, no restart. RELAUNCH=1
# tells it to open Skein again afterwards (see installer/skein.iss).
SILENT = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"]
SCRIPT_NOTE = ("This copy of Skein was installed with the install command (install.ps1), so it can't update "
               "itself. Run the install command again to update it, or switch to the Windows installer, "
               "which keeps itself up to date.")


class UpdateError(Exception):
    pass


# -- versions -------------------------------------------------------------------------------


def parse_version(text: str | None) -> tuple[int, ...] | None:
    """'v0.1.0.42' or '0.1.0.42' -> (0, 1, 0, 42). Anything else -> None."""
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", (text or "").strip())
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def is_newer(candidate: str | None, current: str | None) -> bool:
    """Whether version `candidate` comes after `current`. 0.1.0 and 0.1.0.0 are the same."""
    a, b = parse_version(candidate), parse_version(current)
    if a is None:
        return False
    if b is None:
        return True
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def build_info() -> dict:
    """What the installer wrote about this copy: {"version", "repo", "commit"}, or {}."""
    try:
        data = json.loads(BUILD_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def installed_by_installer() -> bool:
    return bool(build_info().get("version"))


def current_version() -> str:
    return str(build_info().get("version") or __version__)


# -- the latest release on GitHub ---------------------------------------------------------------


@dataclass
class Release:
    version: str
    page: str
    installer_name: str = ""
    installer_url: str = ""
    size: int = 0
    checksum_url: str = ""
    digest: str = ""  # GitHub's own "sha256:..." for the installer, when it gives one


def _open(url: str, timeout: float = 20):
    """GET a URL. Tests replace this."""
    headers = {"User-Agent": f"skein-updater/{current_version()}"}
    if url.startswith("https://api.github.com/"):
        headers["Accept"] = "application/vnd.github+json"
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout)


def latest_release(repo: str = "") -> Release | None:
    """The newest published release (not drafts or pre-releases), or None if there isn't one."""
    repo = repo or str(build_info().get("repo") or REPO)
    url = os.environ.get("SKEIN_UPDATE_URL") or f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        with _open(url) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        if e.code in (403, 429):
            raise UpdateError("GitHub is limiting how often this computer can check. Try again later.") from None
        raise UpdateError(f"GitHub answered {e.code} {e.reason}.") from None
    except (urllib.error.URLError, OSError) as e:
        raise UpdateError(f"Couldn't reach GitHub ({getattr(e, 'reason', e)}).") from None
    except ValueError:
        raise UpdateError("GitHub sent something unexpected.") from None
    tag = str(data.get("tag_name") or "")
    if parse_version(tag) is None:
        return None
    release = Release(version=tag.lstrip("v"), page=str(data.get("html_url") or RELEASES_PAGE))
    assets = {str(a.get("name")): a for a in data.get("assets") or [] if isinstance(a, dict)}
    installer = next((a for name, a in assets.items() if INSTALLER_NAME.fullmatch(name)), None)
    if installer:
        release.installer_name = str(installer["name"])
        release.installer_url = str(installer.get("browser_download_url") or "")
        release.size = int(installer.get("size") or 0)
        release.digest = str(installer.get("digest") or "")
        checksum = assets.get(release.installer_name + ".sha256")
        if checksum:
            release.checksum_url = str(checksum.get("browser_download_url") or "")
    return release


def expected_sha256(release: Release) -> str:
    """The installer's SHA-256 from the release's .sha256 file (or, failing that, GitHub's digest)."""
    if release.checksum_url:
        try:
            with _open(release.checksum_url) as r:
                text = r.read(4096).decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            raise UpdateError(f"Couldn't download the checksum ({getattr(e, 'reason', e)}).") from None
        m = SHA256.search(text)
        if m:
            return m.group(0).lower()
    if release.digest.lower().startswith("sha256:") and SHA256.fullmatch(release.digest[7:]):
        return release.digest[7:].lower()
    raise UpdateError("The release has no SHA-256 checksum, so Skein won't install it.")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verify(path: Path, expected: str) -> bool:
    return sha256_of(path) == expected.strip().lower()


def download(release: Release, folder: Path | None = None,
             progress: Callable[[int, int], None] | None = None) -> Path:
    """Download the release's installer and check its SHA-256. Returns the file."""
    if not (release.installer_url and INSTALLER_NAME.fullmatch(release.installer_name)):
        raise UpdateError(f"Skein {release.version} has no Windows installer.")
    expected = expected_sha256(release)
    folder = folder or Path(tempfile.gettempdir()) / "skein-update"
    folder.mkdir(parents=True, exist_ok=True)
    final = folder / release.installer_name
    part = folder / (release.installer_name + ".part")
    h = hashlib.sha256()
    got = 0
    try:
        with _open(release.installer_url, timeout=60) as r, part.open("wb") as f:
            while block := r.read(1 << 16):
                got += len(block)
                if got > MAX_INSTALLER_BYTES:
                    raise UpdateError("The download is far bigger than an installer should be.")
                h.update(block)
                f.write(block)
                if progress:
                    progress(got, release.size)
    except (urllib.error.URLError, OSError) as e:
        part.unlink(missing_ok=True)
        raise UpdateError(f"The download failed ({getattr(e, 'reason', e)}).") from None
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    if h.hexdigest() != expected:
        part.unlink(missing_ok=True)
        raise UpdateError("The download doesn't match the release's SHA-256 checksum, so it wasn't installed.")
    os.replace(part, final)
    return final


def installer_command(installer: Path, relaunch: bool) -> list[str]:
    log = Path(tempfile.gettempdir()) / "skein-update.log"
    return [str(installer), *SILENT, f"/LOG={log}"] + (["/RELAUNCH=1"] if relaunch else [])


def run_installer(installer: Path, relaunch: bool) -> None:
    """Start the installer on its own, so it carries on after Skein closes."""
    if os.name != "nt":
        raise UpdateError("The installer only runs on Windows.")
    detached, group, breakaway = 0x00000008, 0x00000200, 0x01000000
    for flags in (detached | group | breakaway, detached | group):  # leaving a job isn't always allowed
        try:
            subprocess.Popen(installer_command(installer, relaunch), creationflags=flags, close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError as e:
            error = e
    raise UpdateError(f"Couldn't start the installer: {error}")


# -- the app window ---------------------------------------------------------------------------


class Updater:
    """Checks for updates in the background while the app window runs, and installs them."""

    def __init__(self, config, quit: Callable[[], None] | None = None):
        self.config = config
        self.quit = quit
        self.latest: Release | None = None
        self.checked = 0.0
        self.status = "idle"  # idle | checking | downloading | installing | error
        self.error = ""
        self.done = 0
        self._next = 0.0
        self._lock = threading.Lock()
        self._wake = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="skein-updates").start()

    def _loop(self) -> None:
        # Wake every hour and go by the clock, so a computer that slept still checks once a day.
        while True:
            if self.config.update_check and time.time() >= self._next:
                self.check()
            self._wake.wait(3600)
            self._wake.clear()

    def check(self) -> dict:
        with self._lock:
            if self.status in ("checking", "downloading", "installing"):
                return self.state()
            self.status = "checking"
        try:
            latest, error = latest_release(), ""
        except UpdateError as e:
            latest, error = self.latest, str(e)
        with self._lock:
            self.latest, self.error, self.checked = latest, error, time.time()
            self.status = "error" if error else "idle"
            self._next = self.checked + (3600 if error else CHECK_EVERY)  # offline: try again in an hour
        return self.state()

    def set_enabled(self, on: bool) -> dict:
        self.config.save_overrides({"update_check": bool(on)})
        if on:
            self._wake.set()
        return self.state()

    def state(self) -> dict:
        latest = self.latest
        return {
            "enabled": bool(self.config.update_check),
            "current": current_version(),
            "installer": installed_by_installer(),
            "latest": latest.version if latest else "",
            "available": bool(latest and is_newer(latest.version, current_version())),
            "page": latest.page if latest else RELEASES_PAGE,
            "checked": self.checked,
            "status": self.status,
            "error": self.error,
            "progress": [self.done, latest.size if latest else 0],
            "note": "" if installed_by_installer() else SCRIPT_NOTE,
        }

    def install(self) -> dict:
        """Download, check, run the installer and close Skein, in the background."""
        if not installed_by_installer():
            raise UpdateError(SCRIPT_NOTE)
        with self._lock:
            latest = self.latest
            if self.status in ("downloading", "installing"):
                return self.state()
            if not (latest and is_newer(latest.version, current_version())):
                raise UpdateError("There's no newer version to install.")
            self.status, self.error, self.done = "downloading", "", 0
        threading.Thread(target=self._install, args=(latest,), daemon=True, name="skein-update-install").start()
        return self.state()

    def _install(self, release: Release) -> None:
        def progress(done: int, _total: int) -> None:
            self.done = done

        try:
            installer = download(release, progress=progress)
            self.status = "installing"
            run_installer(installer, relaunch=True)
        except UpdateError as e:
            self.status, self.error = "error", str(e)
            return
        if self.quit:
            self.quit()  # the installer waits for Skein to close, then opens it again


# -- skein update -----------------------------------------------------------------------------


def _ui_running() -> bool:
    try:
        from .config import Config
        from .web.server import DEFAULT_PORT, _already_running, _token

        return _already_running(DEFAULT_PORT, _token(Config.load()))
    except Exception:  # noqa: BLE001 - only decides whether to reopen the app window
        return False


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="skein update", description="Update Skein to the latest version.")
    p.add_argument("--check", action="store_true", help="Only check whether there's a newer version.")
    args = p.parse_args(argv)
    current = current_version()
    try:
        latest = latest_release()
    except UpdateError as e:
        print(f"Skein {current}. {e}", file=sys.stderr)
        return 1
    if not installed_by_installer():
        print(f"Skein {current}." + (f" The latest release is {latest.version}." if latest else ""))
        print(SCRIPT_NOTE)
        print(f"The Windows installer: {RELEASES_PAGE}")
        return 0
    if not (latest and is_newer(latest.version, current)):
        print(f"Skein {current} is up to date.")
        return 0
    print(f"Skein {latest.version} is available (you have {current}).")
    if args.check:
        print("Run `skein update` to install it.")
        return 0
    try:
        print("Downloading the installer…")
        installer = download(latest)
        print("Checksum matches. Closing Skein and installing the update; it takes about a minute.")
        run_installer(installer, relaunch=_ui_running())
    except UpdateError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0
