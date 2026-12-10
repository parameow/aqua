"""Using the app from a phone: the opt-in Wi-Fi listener, pairing and per-phone keys."""
from __future__ import annotations

import json

import pytest

from skein.web import phone
from skein.web.phone import CODE_TRIES, Phones
from skein.web.server import PhoneAccess

from .test_web import TOKEN, Client, WRITE_NOTES, running_app


@pytest.fixture
def phones_web(config, workdir):
    with running_app(config, workdir, WRITE_NOTES) as (client, app, wd):
        app.phone = PhoneAccess(app, 0, bind="127.0.0.1")
        try:
            yield client, app
        finally:
            app.phone.stop()


def _phone_client(app) -> Client:
    return Client(app.phone.port)


def _pair(app, client) -> str:
    code = client.json("GET", "/api/phone")[1]["code"]
    status, data = _phone_client(app).json("POST", "/api/pair", {"code": code, "name": "My iPhone"}, token=None)
    assert status == 200, data
    return data["token"]


def test_host_rules():
    for good in ("192.168.1.20:8643", "100.101.102.103:8643", "[fe80::1]:8643", "my-pc.local:8643", "10.0.0.2"):
        assert phone.host_ok(good), good
    for bad in ("", "evil.example:8643", "localhost.evil.com", "my_pc.local", ".local", "[fe80::1"):
        assert not phone.host_ok(bad), bad


def test_phone_access_is_off_until_switched_on(phones_web):
    client, app = phones_web
    status, state = client.json("GET", "/api/phone")
    assert status == 200 and state["available"] and not state["on"]
    assert "code" not in state and state["addresses"] == []
    assert not app.phone.on


def test_switching_on_pairs_a_phone_and_its_key_works_there_only(phones_web):
    client, app = phones_web
    status, state = client.json("POST", "/api/phone/enable", {"on": True})
    assert status == 200 and state["on"] and len(state["code"]) == 6
    assert json.loads((app.config.home / "config.json").read_text())["phone_access"] is True
    pc = _phone_client(app)
    # The page loads without a key, the API doesn't, and the computer's own key doesn't work here.
    assert pc.call("GET", "/", token=None)[0] == 200
    assert pc.call("GET", "/api/state", token=None)[0] == 401
    assert pc.call("GET", "/api/state", token=TOKEN)[0] == 401
    key = _pair(app, client)
    assert pc.json("GET", "/api/state", token=key)[0] == 200
    assert client.call("GET", "/api/state", token=key)[0] == 401  # nor a phone's key on the computer's
    phones = client.json("GET", "/api/phone")[1]["phones"]
    assert [p["name"] for p in phones] == ["My iPhone"] and "hash" not in phones[0]
    assert key not in (app.config.home / "phones.json").read_text()  # only a hash is kept
    # Removing the phone takes its key away.
    client.json("POST", "/api/phone/remove", {"id": phones[0]["id"]})
    assert pc.call("GET", "/api/state", token=key)[0] == 401


def test_phones_cant_manage_phones(phones_web):
    client, app = phones_web
    client.json("POST", "/api/phone/enable", {"on": True})
    key = _pair(app, client)
    pc = _phone_client(app)
    assert pc.call("GET", "/api/phone", token=key)[0] == 403
    assert pc.call("POST", "/api/phone/code", {}, token=key)[0] == 403
    assert pc.call("POST", "/api/phone/enable", {"on": False}, token=key)[0] == 403
    assert app.phone.on


def test_the_phone_listener_checks_the_host(phones_web):
    client, app = phones_web
    client.json("POST", "/api/phone/enable", {"on": True})
    pc = _phone_client(app)
    assert pc.call("GET", "/", token=None, host="evil.example").__getitem__(0) == 403
    code = client.json("GET", "/api/phone")[1]["code"]
    assert pc.call("POST", "/api/pair", {"code": code}, token=None, host="evil.example")[0] == 403


def test_codes_are_single_use_and_limited(phones_web):
    client, app = phones_web
    client.json("POST", "/api/phone/enable", {"on": True})
    pc = _phone_client(app)
    code = client.json("GET", "/api/phone")[1]["code"]
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    for _ in range(CODE_TRIES - 1):
        status, data = pc.json("POST", "/api/pair", {"code": wrong}, token=None)
        assert status == 403 and "not the code" in data["error"]
    status, data = pc.json("POST", "/api/pair", {"code": wrong}, token=None)
    assert status == 403 and "Too many" in data["error"]
    # The right code no longer works either; the computer shows a new one.
    assert pc.json("POST", "/api/pair", {"code": code}, token=None)[0] == 403
    fresh = client.json("GET", "/api/phone")[1]["code"]
    assert pc.json("POST", "/api/pair", {"code": fresh}, token=None)[0] == 200
    assert pc.json("POST", "/api/pair", {"code": fresh}, token=None)[0] == 403  # one use
    assert pc.call("POST", "/api/pair", {"code": "x"}, token=None, ctype="text/plain")[0] == 415


def test_switching_off_stops_the_listener(phones_web):
    client, app = phones_web
    client.json("POST", "/api/phone/enable", {"on": True})
    port = app.phone.port
    client.json("POST", "/api/phone/enable", {"on": False})
    assert not app.phone.on
    with pytest.raises(OSError):
        Client(port).call("GET", "/", token=None)


def test_codes_run_out(tmp_path, monkeypatch):
    phones = Phones(tmp_path)
    code = phones.code()["code"]
    now = phone.time.time()
    monkeypatch.setattr(phone.time, "time", lambda: now + phone.CODE_LIFETIME + 1)
    with pytest.raises(PermissionError, match="run out"):
        phones.pair(code, "x")
    assert phones.code()["code"]  # a new one is made


def test_phone_names_are_tidied(tmp_path):
    phones = Phones(tmp_path)
    phones.pair(phones.code()["code"], "  Pixel\n  9  " + "x" * 80)
    (only,) = phones.list()
    assert only["name"].startswith("Pixel 9 ") and len(only["name"]) <= phone.NAME_LIMIT
