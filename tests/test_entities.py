"""Entities of a real washer (EWX1493A platform), built from its recorded state and capabilities."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.aeg_pracka import binary_sensor, generic, laundry, number, select, sensor, switch
from custom_components.aeg_pracka.coordinator import Washer

ROOT = Path(__file__).parent
DATA = json.loads((ROOT / "fixtures" / "ewx1493a.json").read_text(encoding="utf-8"))
CLASSES = {
    "sensor": sensor.LaundrySensor, "binary_sensor": binary_sensor.GeneratedBinarySensor,
    "switch": switch.GeneratedSwitch, "select": select.GeneratedSelect, "number": number.GeneratedNumber,
}


def make(capabilities: bool = True, kind: str = "WM", known=()) -> tuple[Washer, dict]:
    data = copy.deepcopy(DATA)
    details = SimpleNamespace(applianceInfo=None, capabilities=data["capabilities"] if capabilities else {})
    state = SimpleNamespace(properties=data["state"]["properties"], connectionState="connected")
    w = Washer(SimpleNamespace(applianceType=kind, applianceName="Washer"), details, state)
    w.extra["known_paths"] = list(known)
    sent: list = []

    async def send(_id, command):
        sent.append(command)

    coordinator = SimpleNamespace(washers={"x": w}, async_send=send, last_update_success=True)
    entities = {s.path: CLASSES[s.platform](coordinator, "x", s) for s in generic.specs(w) if s.field}
    w.extra["sent"] = sent
    return w, entities


def value(e):
    return next(getattr(e, a) for a in ("is_on", "current_option", "native_value") if hasattr(type(e), a))


def test_every_reported_value_is_covered():
    """Nothing the washer reports is silently left out."""
    w, entities = make()
    elsewhere = generic.CURATED | {"applianceInfo/capabilityHash", "applianceInfo/applianceType"}
    missing = []
    for key, val in w.reported.items():
        for path in ([f"{key}/{k}" for k in val] if isinstance(val, dict) and key not in entities else [key]):
            unused = laundry.MAINTENANCE.match(path) and not w.get(path)["threshold"]
            if path not in entities and path not in elsewhere and not unused:
                missing.append(path)
    assert missing == []


def test_unique_ids_are_unique_and_unchanged():
    _, entities = make()
    ids = [e.unique_id for e in entities.values()]
    assert len(ids) == len(set(ids))
    assert "x_g_userselections_ewx1493a_stain" in ids
    assert "x_g_totalwashingtime" in ids


def test_path_round_trip():
    _, entities = make()
    for path in entities:
        assert laundry.path_from_key(laundry.unique_key(path)) == path


def test_enabled_and_every_entity_has_a_value():
    _, entities = make()
    empty = {p for p, e in entities.items() if value(e) is None}
    # -1 and 255 = not set
    assert empty == {"startTime", "stopTime", "userSelections/memoryId"}
    assert all(e.entity_registry_enabled_default for e in entities.values())


def test_home_assistant_can_write_every_state():
    """The properties Home Assistant reads when it adds an entity."""
    _, entities = make()
    for path, e in entities.items():
        for name in ("options", "device_class", "extra_state_attributes", "icon", "entity_category"):
            if hasattr(type(e), name):
                getattr(e, name)  # must not raise
        if isinstance(e, sensor.LaundrySensor):
            assert (e.options is not None) == (e.device_class == "enum"), path


def test_enum_values_are_valid_options():
    _, entities = make()
    for path, e in entities.items():
        if getattr(e, "options", None) is not None:
            assert value(e) in e.options, path


@pytest.mark.parametrize("language", ["strings.json", "translations/en.json", "translations/sk.json"])
def test_names_and_states_are_translated(language):
    folder = Path(laundry.__file__).parent
    texts = json.loads((folder / language).read_text(encoding="utf-8"))["entity"]
    _, entities = make()
    for f in [*laundry.FIELDS.values(), laundry.MAINTENANCE_FIELD]:
        assert texts[f.platform][f.key]["name"]
    for path, e in entities.items():
        if getattr(e, "options", None) is not None:
            states = texts[e.spec.platform][e.spec.field.key]["state"]
            assert set(e.options) <= set(states), path


def test_works_without_capabilities():
    """The cloud sometimes lists fewer capabilities; registered entities must survive that."""
    _, full = make()
    _, reduced = make(capabilities=False, known=full)
    assert set(reduced) == set(full)


def test_values():
    _, e = make()
    by_key = {x.spec.field.key: value(x) for x in e.values() if x.spec.kind != "maintenance"}
    assert by_key["pamat_2"] == "cotton_pr_eco40-60"
    assert by_key["pamat_1"] == "empty"
    assert by_key["jas_displeja"] == 0
    assert by_key["eko_hodnotenie"] == 6
    assert by_key["najskor_hotove"] == 2
    assert by_key["cas_prania"] == 514
    assert by_key["skratenie_casu"] == "time_manager_lev_4"
    assert by_key["wifi_stale_zapnuta"] is True
    assert len([x for x in e.values() if x.spec.kind == "maintenance"]) == 6



def test_commands():
    import asyncio

    w, e = make()
    asyncio.run(e["stopTime"].async_set_native_value(3))
    asyncio.run(e["userSelections/EWX1493A_stain"].async_turn_on())
    asyncio.run(e["userSelections/steamValue"].async_select_option("steam_min"))
    asyncio.run(e["userSelections/timeManagerLevel"].async_select_option("time_manager_lev_4"))
    program = w.get("userSelections/programUID")
    assert w.extra["sent"] == [
        {"stopTime": 10800},
        {"userSelections": {"EWX1493A_stain": True, "programUID": program}},
        {"userSelections": {"steamValue": "STEAM_MIN", "programUID": program}},
    ]


def test_other_appliance_types_are_untouched():
    w, entities = make(kind="OV")
    assert entities == {}
    assert all(s.field is None for s in generic.specs(w))
