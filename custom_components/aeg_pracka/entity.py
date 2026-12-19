"""Base entity for the AEG / Electrolux washer."""

from __future__ import annotations

from typing import Any

from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AegPrackaCoordinator, Washer


class AegPrackaEntity(CoordinatorEntity[AegPrackaCoordinator]):
    """Entity bound to one washer."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AegPrackaCoordinator, appliance_id: str, key: str) -> None:
        super().__init__(coordinator)
        self._appliance_id = appliance_id
        self._attr_translation_key = key
        self._attr_unique_id = f"{appliance_id}_{key}"
        washer = coordinator.washers[appliance_id]
        info = washer.details.applianceInfo if washer.details else None
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, appliance_id)},
            name=washer.appliance.applianceName or "Washer",
            manufacturer=info.brand if info else "AEG",
            model=info.model if info and info.model else None,
            model_id=info.pnc if info else None,
            serial_number=info.serialNumber if info else None,
        )

    @property
    def washer(self) -> Washer:
        return self.coordinator.washers[self._appliance_id]

    @property
    def available(self) -> bool:
        return super().available and self.washer.state is not None


class GeneratedEntity(AegPrackaEntity):
    """Entity created from an appliance capability (translated when the property is known)."""

    def __init__(self, coordinator: AegPrackaCoordinator, appliance_id: str, spec) -> None:
        key = "g_" + spec.path.replace("/", "_").lower() + (f"_{spec.command.lower()}" if spec.command else "")
        super().__init__(coordinator, appliance_id, key)
        self.spec = spec
        if spec.field is not None:
            self._attr_translation_key = spec.field.key
            self._attr_icon = spec.field.icon
            if spec.field.category:
                self._attr_entity_category = EntityCategory(spec.field.category)
            return
        self._attr_translation_key = None
        self._attr_name = spec.name
        # Keep laundry/dish care devices tidy: their extra settings start disabled.
        self._attr_entity_registry_enabled_default = not coordinator.washers[appliance_id].is_care

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Tell whether the selected programme allows this option."""
        if not self.spec.path.startswith("userSelections/") or self.spec.platform not in ("switch", "select"):
            return None
        return {"supported": self.washer.supported(self.spec.path)}
