"""Updates: versions, the check against GitHub (faked here), checksums, and copies that can't update."""
from __future__ import annotations

import hashlib
import io
import json
import time
import urllib.error

import pytest

from skein import updates
from skein.updates import UpdateError, Updater

from .test_web import WRITE_NOTES, running_app

INSTALLER = b"MZ pretend this is SkeinSetup" * 1000
GOOD_SHA = hashlib.sha256(INSTALLER).hexdigest()
API = "https://api.github.com/repos/parameow/skein/releases/latest"
EXE_URL = "https://github.com/parameow/skein/releases/download/v0.1.0.43/SkeinSetup-0.1.0.43.exe"
SUM_URL = EXE_URL + ".sha256"


def release_json(tag="v0.1.0.43", checksum=True, digest=None):
    assets = [{"name": "SkeinSetup-0.1.0.43.exe", "browser_download_url": EXE_URL, "size": len(INSTALLER),
               **({"digest": digest} if digest else {})}]
    if checksum:
        assets.append({"name": "SkeinSetup-0.1.0.43.exe.sha256", "browser_download_url": SUM_URL, "size": 90})
    return {"tag_name": tag, "html_url": f"https://github.com/parameow/skein/releases/tag/{tag}", "assets": assets}


class FakeGitHub:
    """Stands in for updates._open: answers from a dict of URL -> bytes (or an exception)."""

    def __init__(self, routes: dict):
        self.routes = routes
        self.asked: list[str] = []

    def __call__(self, url, timeout=20):
        self.asked.append(url)
        answer = self.routes.get(url)
        if answer is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, dict):
            answer = json.dumps(answer).encode()
        return io.BytesIO(answer)


@pytest.fixture
def github(monkeypatch):
    fake = FakeGitHub({
        API: release_json(),
        SUM_URL: f"{GOOD_SHA}  SkeinSetup-0.1.0.43.exe\n".encode(),
        EXE_URL: INSTALLER,
    })
    monkeypatch.setattr(updates, "_open", fake)
    monkeypatch.delenv("SKEIN_UPDATE_URL", raising=False)
    return fake


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """This copy came from the installer, version 0.1.0.42."""
    build = tmp_path / "build.json"
    build.write_text(json.dumps({"version": "0.1.0.42", "repo": "parameow/skein"}), encoding="utf-8")
    monkeypatch.setattr(updates, "BUILD_FILE", build)
    return build


@pytest.fixture
def from_script(tmp_path, monkeypatch):
    """This copy came from install.ps1: there's no build.json."""
    monkeypatch.setattr(updates, "BUILD_FILE", tmp_path / "missing" / "build.json")


# -- versions ---------------------------------------------------------------------------------


def test_versions_compare_as_numbers():
    assert updates.parse_version("v0.1.0.42") == (0, 1, 0, 42)
    assert updates.parse_version("0.1.0") == (0, 1, 0)
    for bad in ("", None, "latest", "v1.2-beta", "1..2", "1.2.x"):
        assert updates.parse_version(bad) is None, bad
    assert updates.is_newer("0.1.0.10", "0.1.0.9")          # not compared as text
    assert updates.is_newer("v0.1.0.43", "0.1.0.42")
    assert updates.is_newer("0.1.0.1", "0.1.0")             # a build beats the plain version
    assert updates.is_newer("0.2.0.1", "0.1.0.99")
    assert not updates.is_newer("0.1.0.42", "0.1.0.42")
    assert not updates.is_newer("0.1.0", "0.1.0.0")
    assert not updates.is_newer("0.1.0.41", "0.1.0.42")
    assert not updates.is_newer("nonsense", "0.1.0.42")
    assert updates.is_newer("0.1.0.1", "garbled")


# -- the check --------------------------------------------------------------------------------


def test_latest_release_reads_the_installer_and_checksum(github, installed):
    r = updates.latest_release()
    assert r.version == "0.1.0.43" and r.installer_name == "SkeinSetup-0.1.0.43.exe"
    assert r.installer_url == EXE_URL and r.checksum_url == SUM_URL and r.size == len(INSTALLER)
    assert github.asked == [API]  # asks the API once, with no token


def test_no_release_yet_is_not_an_error(github, installed):
    del github.routes[API]
    assert updates.latest_release() is None


def test_check_problems_are_explained(github, installed):
    github.routes[API] = urllib.error.URLError("no internet")
    with pytest.raises(UpdateError, match="Couldn't reach GitHub"):
        updates.latest_release()
    github.routes[API] = urllib.error.HTTPError(API, 403, "rate limited", {}, None)
    with pytest.raises(UpdateError, match="limiting"):
        updates.latest_release()
    github.routes[API] = b"<html>not json"
    with pytest.raises(UpdateError, match="unexpected"):
        updates.latest_release()


def test_a_release_without_a_version_tag_is_ignored(github, installed):
    github.routes[API] = release_json(tag="nightly")
    assert updates.latest_release() is None


def test_updater_says_when_an_update_is_ready(config, github, installed):
    u = Updater(config)
    assert u.state()["available"] is False  # nothing checked yet
    s = u.check()
    assert s["available"] and s["installer"] and s["latest"] == "0.1.0.43" and s["current"] == "0.1.0.42"
    assert s["status"] == "idle" and not s["note"]


def test_up_to_date(config, github, installed):
    installed.write_text(json.dumps({"version": "0.1.0.43"}), encoding="utf-8")
    assert Updater(config).check()["available"] is False


def test_offline_check_keeps_what_it_knew(config, github, installed):
    u = Updater(config)
    u.check()
    github.routes[API] = urllib.error.URLError("offline")
    s = u.check()
    assert s["status"] == "error" and "Couldn't reach GitHub" in s["error"] and s["available"]


def test_update_check_setting(config):
    assert config.update_check is True
    config.save_overrides({"update_check": False})
    assert type(config).load().update_check is False
    assert Updater(config).state()["enabled"] is False


# -- checksums and the download ---------------------------------------------------------------


def test_checksum_comes_from_the_sha256_file(github, installed):
    assert updates.expected_sha256(updates.latest_release()) == GOOD_SHA


def test_checksum_falls_back_to_githubs_digest(github, installed):
    github.routes[API] = release_json(checksum=False, digest="sha256:" + GOOD_SHA.upper())
    assert updates.expected_sha256(updates.latest_release()) == GOOD_SHA


def test_no_checksum_no_install(github, installed, tmp_path):
    github.routes[API] = release_json(checksum=False)
    with pytest.raises(UpdateError, match="no SHA-256"):
        updates.download(updates.latest_release(), tmp_path)
    assert EXE_URL not in github.asked


def test_download_checks_the_sha256(github, installed, tmp_path):
    seen = []
    path = updates.download(updates.latest_release(), tmp_path, progress=lambda done, total: seen.append((done, total)))
    assert path == tmp_path / "SkeinSetup-0.1.0.43.exe" and path.read_bytes() == INSTALLER
    assert updates.verify(path, GOOD_SHA) and updates.verify(path, GOOD_SHA.upper() + "\n")
    assert seen[-1] == (len(INSTALLER), len(INSTALLER))


def test_a_tampered_download_is_thrown_away(github, installed, tmp_path):
    github.routes[EXE_URL] = INSTALLER + b"!"
    with pytest.raises(UpdateError, match="doesn't match"):
        updates.download(updates.latest_release(), tmp_path / "dl")
    assert list((tmp_path / "dl").iterdir()) == []


def test_verify_spots_a_changed_file(tmp_path):
    f = tmp_path / "SkeinSetup-1.exe"
    f.write_bytes(INSTALLER)
    assert updates.verify(f, GOOD_SHA)
    f.write_bytes(INSTALLER[:-1])
    assert not updates.verify(f, GOOD_SHA)


def test_odd_installer_names_are_refused(github, installed, tmp_path):
    rel = release_json()
    rel["assets"][0]["name"] = "..\\..\\evil.exe"
    github.routes[API] = rel
    with pytest.raises(UpdateError, match="no Windows installer"):
        updates.download(updates.latest_release(), tmp_path)


# -- installing -------------------------------------------------------------------------------


def test_installer_runs_silently_and_reopens_skein(tmp_path):
    cmd = updates.installer_command(tmp_path / "SkeinSetup-0.1.0.43.exe", relaunch=True)
    assert cmd[0].endswith("SkeinSetup-0.1.0.43.exe")
    assert {"/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/RELAUNCH=1"} <= set(cmd)
    assert "/RELAUNCH=1" not in updates.installer_command(tmp_path / "x.exe", relaunch=False)


def test_restart_to_install(config, github, installed, monkeypatch, tmp_path):
    ran, quit = [], []
    monkeypatch.setattr(updates.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(updates, "run_installer", lambda path, relaunch: ran.append((path, relaunch)))
    u = Updater(config, quit=lambda: quit.append(True))
    u.check()
    u.install()
    for _ in range(200):
        if quit:
            break
        time.sleep(0.02)
    assert quit == [True]
    path, relaunch = ran[0]
    assert relaunch and updates.verify(path, GOOD_SHA) and u.state()["status"] == "installing"


def test_failed_install_says_why_and_keeps_skein_open(config, github, installed, monkeypatch, tmp_path):
    quit = []
    monkeypatch.setattr(updates.tempfile, "gettempdir", lambda: str(tmp_path))
    github.routes[EXE_URL] = b"wrong"
    u = Updater(config, quit=lambda: quit.append(True))
    u.check()
    u.install()
    for _ in range(200):
        if u.state()["status"] == "error":
            break
        time.sleep(0.02)
    s = u.state()
    assert s["status"] == "error" and "doesn't match" in s["error"] and not quit


def test_nothing_newer_nothing_to_install(config, github, installed):
    installed.write_text(json.dumps({"version": "0.1.0.43"}), encoding="utf-8")
    u = Updater(config)
    u.check()
    with pytest.raises(UpdateError, match="no newer"):
        u.install()


# -- copies installed with install.ps1 ---------------------------------------------------------


def test_install_ps1_copy_gets_a_note_not_an_update(config, github, from_script, monkeypatch):
    monkeypatch.setattr(updates, "run_installer", lambda *a: pytest.fail("must not run the installer"))
    assert not updates.installed_by_installer()
    from skein import __version__
    assert updates.current_version() == __version__
    u = Updater(config)
    s = u.check()
    assert s["installer"] is False and s["available"] and "install command" in s["note"]
    with pytest.raises(UpdateError, match="install command"):
        u.install()
    assert EXE_URL not in github.asked


def test_skein_update_command(github, from_script, capsys, monkeypatch):
    monkeypatch.setattr(updates, "run_installer", lambda *a: pytest.fail("must not run the installer"))
    assert updates.main([]) == 0
    out = capsys.readouterr().out
    assert "install command" in out and "0.1.0.43" in out


def test_skein_update_check(github, installed, capsys, monkeypatch):
    monkeypatch.setattr(updates, "run_installer", lambda *a: pytest.fail("--check must not install"))
    assert updates.main(["--check"]) == 0
    assert "0.1.0.43 is available (you have 0.1.0.42)" in capsys.readouterr().out
    installed.write_text(json.dumps({"version": "0.1.0.43"}), encoding="utf-8")
    assert updates.main([]) == 0
    assert "up to date" in capsys.readouterr().out


def test_skein_update_installs(github, installed, capsys, monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(updates.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(updates, "_ui_running", lambda: False)
    monkeypatch.setattr(updates, "run_installer", lambda path, relaunch: ran.append((path, relaunch)))
    assert updates.main([]) == 0
    assert ran and ran[0][1] is False and updates.verify(ran[0][0], GOOD_SHA)


# -- the app window ---------------------------------------------------------------------------


def test_update_api(config, workdir, from_script):
    with running_app(config, workdir, WRITE_NOTES) as (client, app, _):
        status, s = client.json("GET", "/api/update")
        assert status == 200 and s["installer"] is False and s["enabled"] is True and "install command" in s["note"]
        assert client.json("GET", "/api/update", token="wrong")[0] == 401
        # Without main() there's no updater to install with.
        assert client.json("POST", "/api/update/install", {})[0] == 400
        assert client.json("POST", "/api/settings", {"update_check": False})[0] == 200
        _, state = client.json("GET", "/api/state")
        assert state["config"]["update_check"] is False and state["version"]
        assert client.json("GET", "/api/update")[1]["enabled"] is False


def test_update_api_installs(config, workdir, github, installed, monkeypatch, tmp_path):
    ran, quit = [], []
    monkeypatch.setattr(updates.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(updates, "run_installer", lambda path, relaunch: ran.append(relaunch))
    with running_app(config, workdir, WRITE_NOTES) as (client, app, _):
        app.updater = Updater(app.config, quit=lambda: quit.append(True))
        app.updater.check()
        _, state = client.json("GET", "/api/state")
        assert state["version"] == "0.1.0.42"
        app.running = True
        assert client.json("POST", "/api/update/install", {})[0] == 409  # not in the middle of a reply
        app.running = False
        status, s = client.json("POST", "/api/update/install", {})
        assert status == 200 and s["status"] in ("downloading", "installing")
        for _ in range(200):
            if quit:
                break
            time.sleep(0.02)
        assert ran == [True] and quit == [True]


def test_update_js_is_served(config, workdir):
    with running_app(config, workdir, WRITE_NOTES) as (client, _, _):
        status, _, body = client.call("GET", "/", token=None)
        assert b'<script src="update.js"></script>' in body
        status, headers, body = client.call("GET", "/update.js", token=None)
        assert status == 200 and headers["Content-Type"].startswith("application/javascript")
        assert b"/api/update/install" in body
