"""Skein.exe (installer/app/Skein.cs) quits Skein through /api/quit when its window is closed."""
from __future__ import annotations

import time

from .test_web import WRITE_NOTES, running_app


def _wait(things: list) -> None:
    for _ in range(100):
        if things:
            return
        time.sleep(0.02)


def test_closing_the_window_quits(config, workdir):
    with running_app(config, workdir, WRITE_NOTES) as (client, app, _):
        # Without main() (tests, `skein gateway`) there's nothing to quit.
        assert client.json("POST", "/api/quit", {})[0] == 400
        quit = []
        app.quit = lambda: quit.append(True)
        assert client.json("POST", "/api/quit", {}, token="wrong")[0] == 401
        status, body = client.json("POST", "/api/quit", {})
        assert status == 200 and body == {"ok": True}
        _wait(quit)
        assert quit == [True]


def test_closing_while_busy_asks_first(config, workdir):
    with running_app(config, workdir, WRITE_NOTES) as (client, app, _):
        quit = []
        app.quit = lambda: quit.append(True)
        app.running = True
        status, body = client.json("POST", "/api/quit", {})
        assert status == 409 and body["busy"] and "reply" in body["error"]
        app.running = False
        app._model_job = "train"
        status, body = client.json("POST", "/api/quit", {})
        assert status == 409 and "model" in body["error"]
        time.sleep(0.4)
        assert quit == []
        # "Quit anyway?" Yes.
        assert client.json("POST", "/api/quit", {"force": True})[0] == 200
        _wait(quit)
        assert quit == [True]
