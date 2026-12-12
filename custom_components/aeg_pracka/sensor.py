"""Sensors for the AEG / Electrolux washer."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfMass, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import AegPrackaConfigEntry
from .const import (
    APPLIANCE_STATES,
    CYCLE_PHASES,
    COOK_TYPES,
    HIDDEN_PROGRAMS,
    RUNNING_STATES,
    state_key,
)
from .coordinator import Washer
from . import generic, laundry
from .entity import AegPrackaEntity, GeneratedEntity


LINK_QUALITY = ("excellent", "very_good", "good", "fair", "poor", "very_poor")


def _minutes(w: Washer) -> int | None:
    if w.state_key not in RUNNING_STATES:
        return 0
    sec = w.get("timeToEnd")
    if not isinstance(sec, (int, float)) or sec < 0:
        return None
    return round(sec / 60)


def _end_time(w: Washer) -> datetime | None:
    sec = w.get("timeToEnd")
    if w.state_key not in RUNNING_STATES or not isinstance(sec, (int, float)) or sec <= 0:
        return None
    # Round to the minute so the state doesn't change on every SSE tick.
    end = dt_util.utcnow() + timedelta(seconds=sec)
    return end.replace(second=0, microsecond=0)


def _phase(w: Washer) -> str | None:
    raw = w.get("cyclePhase")
    if raw is None:
        return None
    return CYCLE_PHASES.get(raw, "none" if w.state_key not in RUNNING_STATES else "other")


def _alerts(w: Washer) -> int:
    alerts = w.get("alerts") or []
    return len(alerts) if isinstance(alerts, list) else 0


def _total_hours(w: Washer) -> float | None:
    seconds = w.get("applianceTotalWorkingTime")
    return round(seconds / 3600) if isinstance(seconds, (int, float)) else None


def _grams_kg(value: Any, digits: int) -> float | None:
    """Grams -> kg; 0 and codes from 65000 up (0xFFxx status values) are not weights."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < 65000:
        return round(value / 1000, digits)
    return None


def _measured_kg(w: Washer) -> float | None:
    """Weighed load in kg (grams like washingNominalLoadWeight).

    The AEG app shows a weight only from measuredLoadWeight, and only when the washer lists
    that capability; washers without it always report 65535 here.
    fcOptisenseLoadWeight is never a weight – the AEG app treats it as a status code only.
    """
    return _grams_kg(w.get("measuredLoadWeight"), 2)


def _nominal_kg(w: Washer) -> float | None:
    """Maximum load of the selected programme in kg (what the AEG app shows as "Load: max")."""
    return _grams_kg(w.get("washingNominalLoadWeight"), 1)


# fcOptisenseLoadWeight / measuredLoadWeight status codes, as decoded by the AEG app (enum dui).
PROSENSE_STATES = {65532: "weighing", 65533: "overload", 65408: "available", 65535: "none"}
# After weighing the washer reports 0xFF80 + n (seen n = 1..4). The AEG app has no
# name for these; n is exposed as the ProSense load level attribute.
PROSENSE_BASE = 65408
PROSENSE_LEVEL_MAX = 65531
# Levels 1..4 are read as quarters of the programme's maximum load. The AEG app does not
# document this scale, so the resulting kg value is an estimate.
PROSENSE_LEVELS = 4


def _prosense_level(w: Washer) -> int | None:
    code = w.get("fcOptisenseLoadWeight")
    if isinstance(code, int) and not isinstance(code, bool) and PROSENSE_BASE < code <= PROSENSE_LEVEL_MAX:
        return code - PROSENSE_BASE
    return None


def _estimate_kg(w: Washer) -> float | None:
    """ProSense level x programme maximum / 4, e.g. level 3 of an 8 kg programme -> 6.0 kg."""
    level = _prosense_level(w)
    nominal = _nominal_kg(w)
    if level is None or nominal is None or not 1 <= level <= PROSENSE_LEVELS:
        return None
    return round(nominal * level / PROSENSE_LEVELS, 1)


def _new_cycle(w: Washer) -> bool:
    """A new wash started and has not been weighed yet."""
    return (
        w.state_key == "running"
        and w.get("fcOptisenseLoadWeight") in (65408, 65532)
        and (w.progress or 0) < 50
    )


def _load(w: Washer) -> tuple[float | None, str | None]:
    """Load in kg and its source; the last value stays shown after the wash ends."""
    if (kg := _measured_kg(w)) is not None:
        w.extra["load"] = (kg, "measured")
    elif (kg := _estimate_kg(w)) is not None:
        w.extra["load"] = (kg, "prosense_estimate")
    elif _new_cycle(w):
        w.extra.pop("load", None)
    return w.extra.get("load", (None, None))


def _load_kg(w: Washer) -> float | None:
    return _load(w)[0]


def _prosense(w: Washer) -> str | None:
    for key in ("fcOptisenseLoadWeight", "measuredLoadWeight"):
        code = w.get(key)
        if code in (65532, 65533):
            return PROSENSE_STATES[code]
    code = w.get("fcOptisenseLoadWeight")
    if isinstance(code, int) and not isinstance(code, bool):
        if code in PROSENSE_STATES:
            return PROSENSE_STATES[code]
        if _prosense_level(w) is not None or _measured_kg(w) is not None:
            return "measured"
        return "none"
    return None


@dataclass(frozen=True, kw_only=True)
class AegSensorDescription(SensorEntityDescription):
    value_fn: Callable[[Washer], Any]
    attrs_fn: Callable[[Washer], dict[str, Any]] | None = None
    options_prop: str | None = None  # options come from the washer's capabilities
    exists_fn: Callable[[Washer], bool] = lambda w: True


SENSORS: tuple[AegSensorDescription, ...] = (
    AegSensorDescription(
        key="stav",
        exists_fn=lambda w: w.has("applianceState"),
        device_class=SensorDeviceClass.ENUM,
        options=sorted({*APPLIANCE_STATES.values(), "other"}),
        value_fn=lambda w: (k if (k := w.state_key) in APPLIANCE_STATES.values() else ("other" if k else None)),
        attrs_fn=lambda w: {"raw": w.get("applianceState")},
    ),
    AegSensorDescription(
        key="program",
        exists_fn=lambda w: w.has("userSelections/programUID"),
        icon="mdi:tshirt-crew",
        device_class=SensorDeviceClass.ENUM,
        options_prop="programUID",
        value_fn=lambda w: state_key(w.get("userSelections/programUID")),
        attrs_fn=lambda w: {"uid": w.get("userSelections/programUID")},
    ),
    AegSensorDescription(
        key="faza",
        exists_fn=lambda w: w.has("cyclePhase"),
        device_class=SensorDeviceClass.ENUM,
        options=sorted({*CYCLE_PHASES.values(), "other"}),
        value_fn=_phase,
        attrs_fn=lambda w: {"raw": w.get("cyclePhase"), "subphase": w.get("cycleSubPhase")},
    ),
    AegSensorDescription(
        key="zostava",
        exists_fn=lambda w: w.has("timeToEnd"),
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        icon="mdi:timer-sand",
        value_fn=_minutes,
    ),
    AegSensorDescription(
        key="koniec",
        exists_fn=lambda w: w.has("timeToEnd"),
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-end",
        value_fn=_end_time,
    ),
    AegSensorDescription(
        key="priebeh",
        exists_fn=lambda w: w.has("timeToEnd") and w.type not in COOK_TYPES,
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:progress-clock",
        value_fn=lambda w: w.progress,
    ),
    AegSensorDescription(
        key="teplota",
        exists_fn=lambda w: w.has("userSelections/analogTemperature"),
        icon="mdi:thermometer-water",
        device_class=SensorDeviceClass.ENUM,
        options_prop="analogTemperature",
        value_fn=lambda w: state_key(w.get("userSelections/analogTemperature")),
    ),
    AegSensorDescription(
        key="odstredovanie",
        exists_fn=lambda w: w.has("userSelections/analogSpinSpeed"),
        icon="mdi:rotate-right",
        device_class=SensorDeviceClass.ENUM,
        options_prop="analogSpinSpeed",
        value_fn=lambda w: state_key(w.get("userSelections/analogSpinSpeed")),
    ),
    AegSensorDescription(
        key="napln",
        exists_fn=lambda w: w.has("measuredLoadWeight") or w.has("fcOptisenseLoadWeight"),
        icon="mdi:weight-kilogram",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        suggested_display_precision=1,
        value_fn=_load_kg,
        attrs_fn=lambda w: {
            "source": _load(w)[1],
            "prosense_level": _prosense_level(w),
            "nominal_load_kg": _nominal_kg(w),
            "measured_raw": w.get("measuredLoadWeight"),
        },
    ),
    AegSensorDescription(
        key="max_napln",
        exists_fn=lambda w: w.has("washingNominalLoadWeight"),
        icon="mdi:weight-kilogram",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        suggested_display_precision=1,
        value_fn=_nominal_kg,
    ),
    AegSensorDescription(
        key="prosense",
        exists_fn=lambda w: w.has("fcOptisenseLoadWeight"),
        icon="mdi:scale",
        device_class=SensorDeviceClass.ENUM,
        options=["weighing", "overload", "available", "measured", "none"],
        value_fn=_prosense,
        attrs_fn=lambda w: {"raw": w.get("fcOptisenseLoadWeight"), "level": _prosense_level(w)},
    ),
    AegSensorDescription(
        key="tvrdost_vody",
        exists_fn=lambda w: w.has("waterHardness"),
        icon="mdi:water-opacity",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda w: (
            int(h.removeprefix("STEP_"))
            if isinstance(h := w.get("waterHardness"), str) and h.removeprefix("STEP_").isdigit()
            else None
        ),
    ),
    AegSensorDescription(
        key="signal",
        exists_fn=lambda w: w.has("networkInterface/linkQualityIndicator"),
        icon="mdi:wifi",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENUM,
        options=[*LINK_QUALITY, "undefined"],
        value_fn=lambda w: (
            k if (k := state_key(w.get("networkInterface/linkQualityIndicator"))) in LINK_QUALITY
            else ("undefined" if k else None)
        ),
    ),
    AegSensorDescription(
        key="pocet_cyklov",
        exists_fn=lambda w: w.has("totalCycleCounter"),
        icon="mdi:counter",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda w: w.get("totalCycleCounter"),
    ),
    AegSensorDescription(
        key="odpracovane",
        exists_fn=lambda w: w.has("applianceTotalWorkingTime"),
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_total_hours,
    ),
    AegSensorDescription(
        key="upozornenia",
        exists_fn=lambda w: w.has("alerts"),
        icon="mdi:alert-circle-outline",
        value_fn=_alerts,
        attrs_fn=lambda w: {"alerts": w.get("alerts") or []},
    ),
    AegSensorDescription(
        key="dialkove_ovladanie",
        exists_fn=lambda w: w.has("remoteControl"),
        icon="mdi:remote",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENUM,
        options=["enabled", "disabled"],
        value_fn=lambda w: (
            None if (r := w.get("remoteControl")) is None else ("enabled" if "ENABLED" in str(r).upper() else "disabled")
        ),
        attrs_fn=lambda w: {"raw": w.get("remoteControl")},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AegPrackaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = []
    for appliance_id, w in coordinator.washers.items():
        entities += [AegSensor(coordinator, appliance_id, d) for d in SENSORS if d.exists_fn(w)]
        entities += [AegSensor(coordinator, appliance_id, d) for d in COOK_SENSORS if w.type in COOK_TYPES and d.exists_fn(w)]
        entities += [
            (LaundrySensor if s.field else GeneratedSensor)(coordinator, appliance_id, s)
            for s in generic.specs(w) if s.platform == "sensor"
        ]
    async_add_entities(entities)


class AegSensor(AegPrackaEntity, SensorEntity):
    entity_description: AegSensorDescription

    def __init__(self, coordinator, appliance_id: str, desc: AegSensorDescription) -> None:
        super().__init__(coordinator, appliance_id, desc.key)
        self.entity_description = desc

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.washer)

    @property
    def options(self) -> list[str] | None:
        prop = self.entity_description.options_prop
        if prop is None:
            return self.entity_description.options
        keys = [k for v in self.washer.capability_values(f"userSelections/{prop}") if (k := state_key(v))]
        if (current := self.native_value) and current not in keys:
            keys.append(current)
        return keys

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.washer)


def _c(w: Washer, path: str) -> float | None:
    v = w.get(path)
    return round(float(v), 1) if isinstance(v, (int, float)) and v > -100 else None


def _seconds_to_min(w: Washer, path: str) -> int | None:
    v = w.get(path)
    return round(v / 60) if isinstance(v, (int, float)) and v >= 0 else None


COOK_SENSORS: tuple[AegSensorDescription, ...] = (
    AegSensorDescription(
        key="rura_program",
        icon="mdi:stove",
        device_class=SensorDeviceClass.ENUM,
        options_prop="program",
        exists_fn=lambda w: w.has("program"),
        value_fn=lambda w: state_key(w.get("program")),
    ),
    AegSensorDescription(
        key="rura_teplota",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda w: w.has("displayTemperatureC"),
        value_fn=lambda w: _c(w, "displayTemperatureC"),
    ),
    AegSensorDescription(
        key="rura_ciel",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        exists_fn=lambda w: w.has("targetTemperatureC"),
        value_fn=lambda w: _c(w, "targetTemperatureC"),
    ),
    AegSensorDescription(
        key="sonda",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda w: w.has("displayFoodProbeTemperatureC"),
        value_fn=lambda w: _c(w, "displayFoodProbeTemperatureC") if w.get("foodProbeInsertionState") != "NOT_INSERTED" else None,
    ),
    AegSensorDescription(
        key="cas_behu",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        exists_fn=lambda w: w.has("runningTime"),
        value_fn=lambda w: _seconds_to_min(w, "runningTime"),
    ),
)


class GeneratedSensor(GeneratedEntity, SensorEntity):
    """Read-only capability."""

    def __init__(self, coordinator, appliance_id: str, spec) -> None:
        super().__init__(coordinator, appliance_id, spec)
        if spec.kind == "string":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = [v.lower() for v in spec.options]
        elif spec.unit == "°C":
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
        elif spec.unit == "s":
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.SECONDS
        elif spec.unit:
            self._attr_native_unit_of_measurement = spec.unit

    @property
    def native_value(self) -> Any:
        value = self.washer.get(self.spec.path)
        if self.spec.kind == "string":
            key = state_key(value) if isinstance(value, str) else None
            return key if key in (self._attr_options or []) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if self.spec.unit == "s" and value < 0:
            return None
        return value


class LaundrySensor(GeneratedEntity, SensorEntity):
    """Known laundry property, see laundry.FIELDS."""

    def __init__(self, coordinator, appliance_id: str, spec) -> None:
        super().__init__(coordinator, appliance_id, spec)
        if spec.kind in ("enum", "memory"):
            self._attr_device_class = SensorDeviceClass.ENUM
        elif spec.kind in ("seconds", "total_seconds", "offset"):
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.HOURS
            self._attr_suggested_display_precision = 0 if spec.kind == "total_seconds" else 1
        if spec.kind in ("counter", "total_seconds"):
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING

    @property
    def options(self) -> list[str] | None:
        if self.spec.kind not in ("enum", "memory"):
            return None
        keys = [v.lower() for v in self.spec.options]
        # Values the appliance reports without describing them.
        if (current := self.native_value) and current not in keys:
            keys.append(current)
        return keys

    @property
    def native_value(self) -> Any:
        value = self.washer.get(self.spec.path)
        kind = self.spec.kind
        if kind == "memory":
            uid = value.get("programUID") if isinstance(value, dict) else None
            return "empty" if uid in HIDDEN_PROGRAMS else state_key(uid)
        if kind == "enum":
            return state_key(value)
        if kind == "text":
            return str(value) if value not in (None, "") else None
        if kind == "step":
            last = str(value).rpartition("_")[2]
            return int(last) if last.isdigit() else None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if kind in ("seconds", "total_seconds", "offset"):
            return round(value / 3600, 1) if value >= 0 or kind == "offset" else None
        if kind == "code" and value == 255:
            return None
        return value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        value = self.washer.get(self.spec.path)
        if self.spec.kind != "memory" or not isinstance(value, dict):
            return None
        return {laundry.normalize(k): v for k, v in value.items()}
