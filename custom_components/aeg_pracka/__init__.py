"""AEG / Electrolux washer – Electrolux Group Developer API integration."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.typing import ConfigType

from . import laundry
from .const import CARD_URL, DOMAIN
from .coordinator import AegPrackaCoordinator

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type AegPrackaConfigEntry = ConfigEntry[AegPrackaCoordinator]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the bundled Lovelace card so no manual resource is needed."""
    card = Path(__file__).parent / "www" / "aeg-pracka-card.js"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(card), cache_headers=False)]
    )
    add_extra_js_url(hass, CARD_URL)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AegPrackaConfigEntry) -> bool:
    coordinator = AegPrackaCoordinator(hass, entry)
    await coordinator.async_discover()
    registered = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    for appliance_id, washer in coordinator.washers.items():
        washer.extra["known_paths"] = [
            path for e in registered if e.unique_id.startswith(f"{appliance_id}_g_")
            and (path := laundry.path_from_key(e.unique_id.removeprefix(f"{appliance_id}_")))
        ]
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.start_stream()
    entry.async_on_unload(coordinator.cancel_refresh)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: AegPrackaConfigEntry) -> bool:
    """1.2: enable the known laundry entities older versions created disabled. 1.3: their times are in hours."""
    if entry.version == 1 and entry.minor_version < 3:
        registry = er.async_get(hass)
        for e in er.async_entries_for_config_entry(registry, entry.entry_id):
            key = "g_" + e.unique_id.partition("_g_")[2]
            if key in ("g_minfinishintime", "g_totalwashingtime"):
                # Home Assistant remembers the unit of the first registration (seconds).
                registry.async_update_entity_options(
                    e.entity_id, "sensor.private", {"suggested_unit_of_measurement": UnitOfTime.HOURS}
                )
            if entry.minor_version >= 2 or e.disabled_by is not er.RegistryEntryDisabler.INTEGRATION:
                continue
            if key == "g_washingnominalloadweight":  # replaced by the max_napln sensor
                registry.async_remove(e.entity_id)
            elif laundry.path_from_key(key):
                registry.async_update_entity(e.entity_id, disabled_by=None)
        hass.config_entries.async_update_entry(entry, minor_version=3)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AegPrackaConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
