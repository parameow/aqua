"""Training your own model by itself: only at night, only with enough new lessons, once a night."""

import datetime as dt

from skein import auto_train

NIGHT = dt.datetime(2026, 12, 12, 2, 30)
DAY = dt.datetime(2026, 12, 12, 14, 0)


def why(config, lessons, kind="nvidia", runs=(), busy="", now=NIGHT):
    return auto_train.wait_reason(config, lessons, kind, list(runs), busy, now)


def test_it_waits_for_the_switch_a_graphics_card_and_enough_lessons(config):
    assert why(config, 50) == "Off."
    config.auto_train = True
    assert "no supported graphics card" in why(config, 50, kind="cpu")
    assert "Busy" in why(config, 50, busy="train")
    assert "3 more lessons" in why(config, 17)
    assert why(config, 20) == ""                      # the first training, at night
    assert why(config, 20, kind="apple") == ""        # a Mac can train too
    assert "tonight between 1 and 6 am" in why(config, 20, now=DAY)


def test_it_trains_again_only_after_20_new_lessons(config):
    config.auto_train = True
    auto_train.save(config, examples=30, tried=(NIGHT - dt.timedelta(days=2)).isoformat(), ok=True)
    assert "Up to date" in why(config, 49) and "1 more lesson " in why(config, 49)
    assert why(config, 50) == ""
    # Training by hand counts too.
    auto_train.save(config, examples=0)
    assert "Up to date" in why(config, 45, runs=[{"examples": 40}])


def test_once_a_night_even_when_it_fails(config):
    config.auto_train = True
    auto_train.save(config, tried=(NIGHT - dt.timedelta(hours=1)).isoformat(), ok=False)
    assert "tomorrow night" in why(config, 30)
    assert why(config, 30, now=NIGHT + dt.timedelta(days=1)) == ""
