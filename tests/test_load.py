"""Load (kg) sensors, replayed from real washer states recorded by Home Assistant.

Every step below is a state the washer reported (see the dates), in order.
Run inside a Home Assistant environment:  python -m pytest tests
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.aeg_pracka import sensor as s
from custom_components.aeg_pracka.coordinator import Washer

IDLE = {"applianceState": "IDLE", "fcOptisenseLoadWeight": 65535, "measuredLoadWeight": 65535,
        "washingNominalLoadWeight": 0}


def washer() -> Washer:
    return Washer(SimpleNamespace(applianceType="WM"), None, None)


def report(w: Washer, **reported) -> Washer:
    w.state = SimpleNamespace(properties={"reported": reported}, connectionState="connected")
    w.track_cycle()
    return w


def running(nominal: int, code: int, time_to_end: int) -> dict:
    return {"applianceState": "RUNNING", "fcOptisenseLoadWeight": code, "measuredLoadWeight": 65535,
            "washingNominalLoadWeight": nominal, "timeToEnd": time_to_end}


def load(w: Washer) -> tuple:
    return s._load_kg(w), s._load(w)[1]


def test_wash_2026_11_26_level_2_of_5kg_programme():
    w = report(washer(), **IDLE)
    assert load(w) == (None, None)
    report(w, **running(5000, 65408, 3120))          # 09:23 started, ProSense ready
    assert load(w) == (None, None)
    assert s._prosense(w) == "available"
    report(w, **running(5000, 65410, 3060))          # 09:24 weighed: level 2
    assert load(w) == (2.5, "prosense_estimate")
    assert s._prosense(w) == "measured"
    assert s._prosense_level(w) == 2
    report(w, **IDLE)                                # 10:17 done, codes reset
    assert load(w) == (2.5, "prosense_estimate")     # last wash stays visible
    assert s._prosense(w) == "none"


def test_two_washes_2026_11_28_with_end_of_cycle_blip():
    w = report(washer(), **IDLE)
    report(w, **running(8000, 65408, 6300))          # 10:06 started
    report(w, **running(8000, 65411, 6240))          # 10:07 level 3
    assert load(w) == (6.0, "prosense_estimate")
    # 11:53 END_OF_CYCLE -> RUNNING for a second, then ProSense "available" again
    report(w, **{**running(8000, 65408, 0), "applianceState": "END_OF_CYCLE"})
    report(w, **running(8000, 65408, 0))
    assert load(w) == (6.0, "prosense_estimate")     # not mistaken for a new wash
    report(w, **IDLE)
    assert load(w) == (6.0, "prosense_estimate")
    report(w, **running(8000, 65408, 4620))          # 13:17 next wash starts
    assert load(w) == (None, None)                   # old value cleared
    report(w, **running(8000, 65409, 4560))          # 13:18 level 1
    assert load(w) == (2.0, "prosense_estimate")


def test_level_4_of_3kg_programme_2026_11_25():
    w = report(washer(), **running(3000, 65412, 2100))
    assert load(w) == (3.0, "prosense_estimate")


def test_status_code_is_never_a_weight_regression_65_4kg():
    # 2026-11-15: 65408 / 1000 was shown as 65.4 kg
    w = report(washer(), **running(8000, 65408, 5000))
    assert s._load_kg(w) is None
    assert s._measured_kg(w) is None


@pytest.mark.parametrize("code", [65532, 65533, 65535, 65408])
def test_status_codes_give_no_estimate(code):
    w = report(washer(), **running(8000, code, 5000))
    assert s._estimate_kg(w) is None


def test_unknown_level_above_scale_gives_no_estimate():
    w = report(washer(), **running(8000, 65408 + 5, 5000))
    assert s._prosense_level(w) == 5
    assert s._estimate_kg(w) is None


def test_measured_weight_wins_over_estimate():
    w = report(washer(), **{**running(8000, 65411, 5000), "measuredLoadWeight": 6540})
    assert load(w) == (6.54, "measured")


@pytest.mark.parametrize(("grams", "kg"), [(8000, 8.0), (3000, 3.0), (0, None), (65535, None), (None, None)])
def test_programme_max_load(grams, kg):
    w = report(washer(), washingNominalLoadWeight=grams)
    assert s._nominal_kg(w) == kg


def test_overload_and_weighing_states():
    assert s._prosense(report(washer(), fcOptisenseLoadWeight=65533)) == "overload"
    assert s._prosense(report(washer(), fcOptisenseLoadWeight=65532)) == "weighing"
