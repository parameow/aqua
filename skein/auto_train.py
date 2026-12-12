"""Training your own model by itself.

With "Train automatically" on (config.auto_train), the app trains "loom" again whenever you've
given 👍 to enough new answers since it last trained. It does it at night, while the app is open
and nobody is likely to need the graphics card, at most once a night, and only on a computer that
can train (an NVIDIA graphics card or a Mac). If a run fails, the model you had stays as it was
and it tries again the next night. What happened last is kept in ~/.skein/training/auto.json.

Training all the time would do nothing useful: it only learns from new 👍 answers, and going
over the same ones again and again makes it worse, not better.
"""

from __future__ import annotations

import datetime as dt
import json

from .config import Config
from .training import training_dir

NEW_LESSONS = 20            # new 👍 answers needed before it trains again
NIGHT = range(1, 6)         # trains between 1 am and 6 am, this computer's time
ONCE_EVERY = dt.timedelta(hours=20)  # at most one try a night, failed or not
CHECK_EVERY = 600           # seconds between checks while the app is open


def _path(config: Config):
    return training_dir(config) / "auto.json"


def load(config: Config) -> dict:
    try:
        data = json.loads(_path(config).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(config: Config, **changes) -> dict:
    data = {**load(config), **changes}
    path = _path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def trained_on(config: Config, runs: list[dict]) -> int:
    """How many lessons the model in use was last trained on (by hand or by itself)."""
    last_run = runs[0].get("examples", 0) if runs else 0
    try:
        return max(int(load(config).get("examples", 0)), int(last_run or 0))
    except (TypeError, ValueError):
        return 0


def wait_reason(config: Config, lessons: int, hardware_kind: str, runs: list[dict], busy: str = "",
                now: dt.datetime | None = None) -> str:
    """Empty when it's time to train; otherwise why not yet, in words for the page."""
    from .own_model import MIN_EXAMPLES

    now = now or dt.datetime.now()
    if not config.auto_train:
        return "Off."
    if hardware_kind == "cpu":
        return "This computer has no supported graphics card, so it won't train by itself."
    if busy:
        return "Busy with your model right now."
    if lessons < MIN_EXAMPLES:
        left = MIN_EXAMPLES - lessons
        return f"Waiting for {left} more {'lesson' if left == 1 else 'lessons'} (👍) before the first training."
    new = lessons - trained_on(config, runs)
    if new < NEW_LESSONS:
        left = NEW_LESSONS - new
        return f"Up to date. Trains again after {left} more {'lesson' if left == 1 else 'lessons'} (👍)."
    tried = load(config).get("tried")
    if tried:
        try:
            if now - dt.datetime.fromisoformat(tried) < ONCE_EVERY:
                return "Tried earlier tonight. Trying again tomorrow night."
        except ValueError:
            pass
    if now.hour not in NIGHT:
        return f"{new} new lessons. Trains tonight between 1 and 6 am if this app is open."
    return ""
