"""Upgrade from versions that created the extra laundry entities disabled."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from custom_components import aeg_pracka as m

OFF = m.er.RegistryEntryDisabler.INTEGRATION
USER = m.er.RegistryEntryDisabler.USER


@pytest.mark.parametrize(
    ("minor", "expected"),
    [
        (1, [("hours", "a"), ("enable", "a"), ("enable", "b"), ("remove", "c"), ("version", 3)]),
        (2, [("hours", "a"), ("version", 3)]),
        (3, []),
    ],
)
def test_migration(monkeypatch, minor, expected):
    entities = [
        SimpleNamespace(entity_id="a", unique_id="x_g_totalwashingtime", disabled_by=OFF),
        SimpleNamespace(entity_id="b", unique_id="x_g_userselections_ewx1493a_stain", disabled_by=OFF),
        SimpleNamespace(entity_id="c", unique_id="x_g_washingnominalloadweight", disabled_by=OFF),
        SimpleNamespace(entity_id="d", unique_id="x_g_uilockmode", disabled_by=USER),  # the user's choice stays
        SimpleNamespace(entity_id="e", unique_id="x_g_somethingelse", disabled_by=OFF),
    ]
    log: list = []
    registry = SimpleNamespace(
        async_remove=lambda i: log.append(("remove", i)),
        async_update_entity=lambda i, **k: log.append(("enable", i)),
        async_update_entity_options=lambda i, d, o: log.append(("hours", i)),
    )
    monkeypatch.setattr(m.er, "async_get", lambda hass: registry)
    monkeypatch.setattr(m.er, "async_entries_for_config_entry", lambda r, i: entities)
    hass = SimpleNamespace(config_entries=SimpleNamespace(
        async_update_entry=lambda e, minor_version: log.append(("version", minor_version))))
    entry = SimpleNamespace(version=1, minor_version=minor, entry_id="e")
    assert asyncio.run(m.async_migrate_entry(hass, entry))
    assert log == expected
