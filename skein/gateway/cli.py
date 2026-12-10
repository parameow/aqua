"""`skein gateway`: run the Telegram and Discord connections and scheduled tasks without the
app window, and set them up from a terminal."""

from __future__ import annotations

import sys
import threading

from ..config import Config
from .store import PLATFORMS, GatewayStore

USAGE = """\
usage:
  skein gateway                  run Telegram, Discord and scheduled tasks (without the app window)
  skein gateway telegram TOKEN   connect a Telegram bot (token from @BotFather)
  skein gateway discord TOKEN    connect a Discord bot (token from the Developer Portal)
  skein gateway remove NAME      disconnect telegram or discord
  skein gateway allow CODE       let in someone who messaged the bot
  skein gateway status           show connections and who may talk to Skein
  skein gateway voice            install speech recognition, so voice messages work

The app window runs all of this too, while it's open: you only need `skein gateway` to keep
Skein reachable with the window closed."""


def main(argv: list[str]) -> int:
    config = Config.load()
    from ..starter_skills import install

    install(config)
    config.ensure_dirs()
    store = GatewayStore(config.home)
    if argv[:1] in (["-h"], ["--help"], ["help"]):
        print(USAGE)
        return 0
    if len(argv) == 2 and argv[0] in PLATFORMS:
        store.set_token(argv[0], argv[1].strip())
        print(f"Saved. Restart the app (or `skein gateway`) to connect to {argv[0].title()}.")
        return 0
    if argv == ["voice"]:
        from .. import voice

        return 0 if voice.install() else 1
    if len(argv) == 2 and argv[0] == "remove" and argv[1] in PLATFORMS:
        store.remove(argv[1])
        print(f"Disconnected {argv[1].title()}.")
        return 0
    if len(argv) == 2 and argv[0] == "allow":
        hit = store.approve(argv[1].replace(" ", ""))
        if hit is None:
            print("No request with that code. Ask them to message the bot again.")
            return 1
        print(f"Allowed {hit['name']} on {hit['platform'].title()}.")
        return 0
    if argv == ["status"]:
        d = store.public()
        for p in PLATFORMS:
            print(f"{p.title()}: {'connected' if d['configured'][p] else 'not set up'}")
        for a in d["allowed"]:
            print(f"  allowed: {a['name']} ({a['platform']})")
        for r in d["pending"]:
            print(f"  waiting: {r['name']} on {r['platform']}, code {r['code']}")
        return 0
    if argv:
        print(USAGE)
        return 2
    return run(config)


def run(config: Config) -> int:
    from ..background import Background

    last: dict[str, str] = {}

    def emit(type: str, **data) -> None:
        if type == "gateway_request":
            print(f"{data.get('name') or 'Someone'} on {data.get('platform', '').title()} wants to talk to Skein. "
                  f"To let them in: skein gateway allow {data.get('code')}")
        elif type == "gateway":
            for p, st in bg.gateway.status.items():
                line = st["state"] + (f" as {st['bot']}" if st.get("bot") else "") + (f": {st['error']}" if st.get("error") else "")
                if last.get(p) != line:
                    last[p] = line
                    print(f"{p.title()}: {line}")
        elif type == "scheduled":
            print(f"Ran scheduled task: {data.get('name')}")

    bg = Background(config, emit=emit)
    if not bg.start():
        print("Another copy of Skein (probably the app window) is already running Telegram, Discord and "
              "scheduled tasks. Close it first, or just keep using it.")
        return 1
    if not any(store_has for store_has in bg.gateway.store.public()["configured"].values()):
        print("No Telegram or Discord bot is set up yet; only scheduled tasks will run. See `skein gateway --help`.")
    print("Skein is running in the background. Press Ctrl+C to stop.")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        bg.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
