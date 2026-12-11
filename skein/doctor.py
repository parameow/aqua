"""`skein doctor`: check that everything Skein needs is in place, and say how to fix what isn't.

The same checks run from the app (Settings → Check my setup). Network checks run at the same
time, each with a short time limit. Inspired by `hermes doctor` in Nous Research's Hermes Agent.
"""

from __future__ import annotations

import json
import shutil
import ssl
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass

from .config import Config

OK, WARN, FAIL, INFO = "ok", "warn", "fail", "info"


@dataclass
class Check:
    name: str
    status: str
    detail: str
    fix: str = ""


def _https(url: str, service: str, timeout: float = 8) -> Check:
    """Can we reach a site over HTTPS, with its certificate checked the way the bots do?"""
    from .gateway.net import urlopen

    try:
        with urlopen(urllib.request.Request(url, method="GET"), timeout):
            pass
    except urllib.error.HTTPError:
        pass  # it answered: that's all we need to know
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e):
            return Check(f"Reaching {service}", FAIL, "Its security certificate couldn't be checked.",
                         "A VPN, antivirus or work network may be checking your internet traffic. Try "
                         "turning it off for a moment, or update Skein (newer versions trust the same "
                         "certificates as your browser).")
        return Check(f"Reaching {service}", FAIL, f"Couldn't connect ({reason}).",
                     "Check your internet connection, and any firewall or VPN.")
    return Check(f"Reaching {service}", OK, "Connected, and its certificate checks out.")


def _python() -> Check:
    v = sys.version_info
    text = f"Python {v.major}.{v.minor}.{v.micro}"
    if v < (3, 10):
        return Check("Python", FAIL, text, "Skein needs Python 3.10 or newer. Run the installer again.")
    return Check("Python", OK, text)


def _home(config: Config) -> list[Check]:
    out = []
    home = config.home
    try:
        config.ensure_dirs()
        probe = home / ".doctor-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        out.append(Check("Skein's folder", OK, str(home)))
    except OSError as e:
        out.append(Check("Skein's folder", FAIL, f"Can't write to {home}: {e}",
                         "Check the folder's permissions, or set SKEIN_HOME to a folder you own."))
    try:
        free = shutil.disk_usage(home).free / 1e9
        if free < 1:
            out.append(Check("Disk space", FAIL, f"Only {free:.1f} GB free.", "Free up some space."))
        elif free < 5:
            out.append(Check("Disk space", WARN, f"{free:.1f} GB free.", "Getting low; local models need several GB."))
        else:
            out.append(Check("Disk space", OK, f"{free:.0f} GB free."))
    except OSError:
        pass
    return out


def _skein_cloud(config: Config, claude: bool = False) -> Check:
    from . import cloud

    name = "Claude" if claude else "Skein model"
    if not cloud.base_url(config):
        return Check(name, FAIL, "Skein Cloud isn't open yet.", "Pick another model in Settings for now.")
    if not cloud.key(config):
        return Check(name, FAIL, "No Skein key yet.", "Add your key on the Skein account page (More → Skein account).")
    try:
        u = cloud.usage(config)
    except cloud.CloudError as e:
        return Check(name, FAIL, str(e))
    if claude:
        c = u.get("claude") or {}
        if not c.get("allowance"):
            return Check(name, FAIL, f"Your {u.get('plan', '')} plan doesn't include Claude.",
                         "Use your own Claude account in Settings, or pick a plan that includes it.")
        return Check(name, OK, f"From your {u.get('plan', '')} plan: ${c.get('spent', 0):.2f} of "
                               f"${c['allowance']:.2f} used this month; using {config.model}.")
    return Check(name, OK, f"{u.get('plan', '')} plan: {u.get('used', 0):,} of {u.get('allowance', 0):,} "
                           "tokens used today.")


def _claude(config: Config) -> Check:
    if config.claude_from_plan:
        return _skein_cloud(config, claude=True)
    try:
        import anthropic

        client = anthropic.Anthropic(timeout=10, max_retries=0)
        client.models.list(limit=1)
        return Check("Claude", OK, f"Signed in; using {config.model}.")
    except Exception as e:  # noqa: BLE001 - every failure is a finding
        import anthropic

        if isinstance(e, anthropic.AuthenticationError) or (isinstance(e, TypeError) and "authentication" in str(e)):
            return Check("Claude", FAIL, "No working Anthropic credentials.",
                         "Run `ant auth login` (or set ANTHROPIC_API_KEY), or switch to a free local model "
                         "with Ollama in Settings.")
        if isinstance(e, anthropic.APIConnectionError):
            cause = e.__cause__ or e
            if "CERTIFICATE_VERIFY_FAILED" in str(cause):
                return Check("Claude", FAIL, "Anthropic's security certificate couldn't be checked.",
                             "A VPN, antivirus or work network may be checking your internet traffic.")
            return Check("Claude", FAIL, "Couldn't reach Anthropic.", "Check your internet connection.")
        return Check("Claude", WARN, f"Couldn't confirm: {type(e).__name__}: {e}"[:300])


def _ollama(config: Config) -> list[Check]:
    from .ollama import list_models

    try:
        models = list_models(config.ollama_host, timeout=4)
    except Exception:  # noqa: BLE001
        return [Check("Ollama", FAIL, f"Not running at {config.ollama_host}.",
                      "Start the Ollama app (or run `ollama serve`). Get it from ollama.com.")]
    names = [m.get("name", "") for m in models]
    out = [Check("Ollama", OK, f"Running, with {len(names)} model{'s' if len(names) != 1 else ''}.")]
    want = config.ollama_model
    have = any(n == want or n == f"{want}:latest" or n.split(":")[0] == want for n in names)
    if have:
        out.append(Check("Local model", OK, want))
    else:
        out.append(Check("Local model", FAIL, f"{want} isn't downloaded.",
                         f"Run `ollama pull {want}`, or pick another model from the model menu."))
    return out


def _connections(config: Config) -> list[Check]:
    from .gateway.store import GatewayStore

    store = GatewayStore(config.home)
    public = store.public()
    out = []
    checks = {"telegram": ("https://api.telegram.org/", "Telegram"), "discord": ("https://discord.com/api/v10/gateway", "Discord")}
    for platform, on in public["configured"].items():
        if not on or platform not in checks:
            continue
        url, name = checks[platform]
        out.append(_https(url, name))
        if not store.home(platform):
            out.append(Check(f"{name} home chat", INFO, "No chat yet.",
                             "Message your bot once; that chat then gets scheduled results."))
    return out


def _tools() -> list[Check]:
    out = []
    for prog, why in (("git", "version control"), ("rg", "fast file search (ripgrep)")):
        found = shutil.which(prog)
        out.append(Check(f"{prog}", OK if found else INFO, found or f"Not installed (optional: {why})."))
    return out


def _schedules(config: Config) -> list[Check]:
    from .schedule import ScheduleStore

    jobs = ScheduleStore(config.home).list()
    if not jobs:
        return []
    failed = [j for j in jobs if str(j.get("last_status", "")).startswith("Failed")]
    if failed:
        return [Check("Scheduled tasks", WARN, f"{len(failed)} of {len(jobs)} failed last time: "
                      + ", ".join(j["name"] for j in failed[:3]), "Open Scheduled to see what went wrong.")]
    return [Check("Scheduled tasks", OK, f"{len(jobs)} task{'s' if len(jobs) != 1 else ''}.")]


def _training(config: Config) -> list[Check]:
    from .training import collect

    try:
        got = collect(config)
    except Exception:  # noqa: BLE001
        return []
    if not got.liked and not got.disliked:
        return []
    return [Check("Your own model", INFO, f"{len(got.examples)} good examples saved for training"
                  + (f" ({got.from_claude} liked replies came from Claude and can't be used)" if got.from_claude else "")
                  + ".")]


def run(config: Config, network: bool = True) -> list[Check]:
    checks: list[Check] = [_python(), *_home(config)]
    jobs = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        if network:
            if config.provider == "skein":
                jobs.append(pool.submit(lambda: [_skein_cloud(config)]))
            elif config.provider == "ollama":
                jobs.append(pool.submit(_ollama, config))
            else:
                jobs.append(pool.submit(lambda: [_claude(config)]))
            jobs.append(pool.submit(_connections, config))
        jobs.append(pool.submit(_schedules, config))
        jobs.append(pool.submit(_training, config))
        for job in jobs:
            try:
                checks += job.result(timeout=30)
            except Exception as e:  # noqa: BLE001
                checks.append(Check("Check", WARN, f"A check didn't finish: {e}"))
    checks += _tools()
    return checks


def as_dicts(checks: list[Check]) -> list[dict]:
    return [asdict(c) for c in checks]


MARK = {OK: "✓", WARN: "!", FAIL: "✗", INFO: "·"}


def main(argv: list[str]) -> int:
    config = Config.load()
    if "--json" in argv:
        print(json.dumps(as_dicts(run(config)), indent=2))
        return 0
    print("Checking your setup…\n")
    checks = run(config)
    for c in checks:
        print(f" {MARK[c.status]} {c.name}: {c.detail}")
        if c.fix and c.status in (FAIL, WARN, INFO):
            print(f"     → {c.fix}")
    bad = sum(c.status == FAIL for c in checks)
    print("\n" + ("Everything looks good." if not bad else f"{bad} thing{'s' if bad != 1 else ''} to fix."))
    return 1 if bad else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))


