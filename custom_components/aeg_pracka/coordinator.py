"""Data coordinator: REST polling + Electrolux SSE live stream."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass, field
import logging
from time import monotonic
from typing import Any

from electrolux_group_developer_sdk.auth.token_manager import TokenManager
from electrolux_group_developer_sdk.client.appliance_client import (
    ApplianceClient,
    apply_sse_update,
)
from electrolux_group_developer_sdk.client.dto.appliance import Appliance
from electrolux_group_developer_sdk.client.dto.appliance_details import ApplianceDetails
from electrolux_group_developer_sdk.client.dto.appliance_state import ApplianceState

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    APPLIANCE_STATES,
    CONF_ACCESS_TOKEN,
    CONF_API_KEY,
    CONF_REFRESH_TOKEN,
    DOMAIN,
    HIDDEN_PROGRAMS,
    RUNNING_STATES,
    SCAN_INTERVAL,
    ACTIVE_SCAN_INTERVAL,
    CARE_TYPES,
)
from .rules import PROGRAM, triggered

_LOGGER = logging.getLogger(__name__)

# REST lags behind the live stream: for a while after a change it still returns the previous
# programme and options. Values younger than this win over a REST answer.
FRESH_SECONDS = 30
# Re-read the state after a command: soon, and once more when nothing is held back any more.
REFRESH_AFTER_COMMAND = (12, FRESH_SECONDS + 5)


def _leaves(node: dict[str, Any], prefix: str = "") -> Iterator[tuple[str, Any]]:
    """('a/b', value) pairs of a nested command."""
    for key, value in node.items():
        if isinstance(value, dict):
            yield from _leaves(value, f"{prefix}{key}/")
        else:
            yield f"{prefix}{key}", value


@dataclass
class Washer:
    """One Electrolux appliance: static info plus the latest state."""

    appliance: Appliance
    details: ApplianceDetails | None
    state: ApplianceState | None
    # Longest timeToEnd seen in the current cycle, used for the progress %.
    cycle_total: int = 0
    extra: dict[str, Any] = field(default_factory=dict)
    # Property path -> (time, value) of recent live updates and commands, oldest first.
    fresh: dict[str, tuple[float, Any]] = field(default_factory=dict)

    def _set(self, path: str, value: Any) -> None:
        self.state = apply_sse_update(self.state, {"property": path, "value": value})

    def remember(self, path: str, value: Any) -> None:
        """Keep a value that is newer than what REST may still return."""
        self.fresh.pop(path, None)
        self.fresh[path] = (monotonic(), value)

    def set_polled(self, state: ApplianceState) -> None:
        """Take over a REST state without losing newer values."""
        limit = monotonic() - FRESH_SECONDS
        self.fresh = {p: v for p, v in self.fresh.items() if v[0] > limit}
        self.state = state
        for path, (_, value) in self.fresh.items():
            self._set(path, value)

    def command_sent(self, command: dict[str, Any]) -> None:
        """Show an accepted command at once; a later poll corrects it if the washer decided otherwise."""
        changes = dict(_leaves(command))
        if PROGRAM in changes and len(changes) > 1:
            del changes[PROGRAM]  # only accompanies the option
        if PROGRAM in changes and changes[PROGRAM] != self.get(PROGRAM):
            # A new programme brings its own temperature, spin and options.
            self.fresh = {p: v for p, v in self.fresh.items() if not p.startswith("userSelections")}
            rules = self.program_rules(changes[PROGRAM])
            for key in self.get("userSelections") or {}:
                path = f"userSelections/{key}"
                if path == PROGRAM or (cap := self.capability(path)) is None:
                    continue
                rule = rules.get(path) or {}
                if (default := rule.get("default", cap.get("default"))) is not None:
                    self._set(path, default)
        for path, value in changes.items():
            if self.get(path) is None:
                continue  # write-only, e.g. executeCommand
            self._set(path, value)
            self.remember(path, value)
            # Options that exclude each other, e.g. stain removal and prewash.
            for action in triggered(self.capability(path), value):
                for other, change in action.items():
                    if "default" in change and self.get(other) not in (None, change["default"]):
                        self._set(other, change["default"])
                        self.remember(other, change["default"])

    def program_rules(self, program: str | None = None) -> dict[str, Any]:
        """What the given (default: selected) programme allows, by property path."""
        values = (self.capability(PROGRAM) or {}).get("values")
        rules = values.get(program or self.get(PROGRAM)) if isinstance(values, dict) else None
        return rules if isinstance(rules, dict) else {}

    def supported(self, path: str) -> bool:
        """False when the selected programme or temperature does not allow this option."""
        rules = self.program_rules()
        if rules:
            rule = rules.get(path)
            if not isinstance(rule, dict) or rule.get("disabled") or rule.get("access") == "read":
                return False
        temperature = "userSelections/analogTemperature"
        return not any(
            (action.get(path) or {}).get("access") == "read"
            for action in triggered(self.capability(temperature), self.get(temperature))
        )

    def accepts(self, command: str) -> bool:
        """The appliance takes this executeCommand value in its current state."""
        known, allowed = False, set()
        for path in ("applianceState", "cyclePhase"):
            cap = self.capability(path)
            known = known or any("executeCommand" in (t.get("action") or {}) for t in (cap or {}).get("triggers") or [])
            for action in triggered(cap, self.get(path)):
                allowed |= set((action.get("executeCommand") or {}).get("values") or {})
        return command in allowed or not known

    @property
    def reported(self) -> dict[str, Any]:
        if self.state is None:
            return {}
        return self.state.properties.get("reported", {}) or {}

    def get(self, path: str, default: Any = None) -> Any:
        """Read a reported property by 'a/b/c' path."""
        node: Any = self.reported
        for key in path.split("/"):
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node

    @property
    def state_key(self) -> str | None:
        raw = self.get("applianceState")
        return APPLIANCE_STATES.get(raw, raw.lower() if isinstance(raw, str) else None)

    @property
    def connected(self) -> bool:
        if self.state is None:
            return False
        conn = self.state.connectionState or self.get("connectivityState") or ""
        return str(conn).lower() == "connected"

    @property
    def type(self) -> str:
        return self.appliance.applianceType

    @property
    def is_care(self) -> bool:
        return self.type in CARE_TYPES

    def capability(self, path: str) -> dict[str, Any] | None:
        """Capability description ({type, access, values, min, max, step}) of a property."""
        if self.details is None:
            return None
        cap = self.details.capabilities.get(path)
        if cap is None:
            node: Any = self.details.capabilities
            for key in path.split("/"):
                node = node.get(key) if isinstance(node, dict) else None
            cap = node
        return cap if isinstance(cap, dict) else None

    def has(self, path: str) -> bool:
        """The appliance reports or describes this property."""
        return self.get(path) is not None or self.capability(path) is not None

    def capability_values(self, path: str) -> list[str]:
        """Allowed values for a capability (e.g. 'userSelections/programUID')."""
        cap = self.capability(path) or {}
        values = cap.get("values") or {}
        if isinstance(values, list):
            values = {str(v): {} for v in values}
        return [
            str(k)
            for k, meta in values.items()
            if k != "DISABLED"
            and k not in HIDDEN_PROGRAMS
            and not (isinstance(meta, dict) and meta.get("disabled"))
        ]

    def track_cycle(self) -> None:
        """Remember the cycle length so progress can be computed."""
        remaining = self.get("timeToEnd")
        if self.state_key in RUNNING_STATES and isinstance(remaining, (int, float)):
            if remaining > self.cycle_total:
                self.cycle_total = int(remaining)
        elif self.state_key in ("idle", "off", "ready_to_start"):
            self.cycle_total = 0

    @property
    def progress(self) -> int | None:
        if self.state_key == "end_of_cycle":
            return 100
        remaining = self.get("timeToEnd")
        if self.state_key not in RUNNING_STATES or not self.cycle_total:
            return 0 if self.state_key else None
        if not isinstance(remaining, (int, float)):
            return None
        done = (self.cycle_total - remaining) / self.cycle_total * 100
        return max(0, min(100, round(done)))


class AegPrackaCoordinator(DataUpdateCoordinator[dict[str, Washer]]):
    """Keeps all washers of one Electrolux account up to date."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
        )
        self._token_manager = TokenManager(
            access_token=entry.data[CONF_ACCESS_TOKEN],
            refresh_token=entry.data[CONF_REFRESH_TOKEN],
            api_key=entry.data[CONF_API_KEY],
            on_token_update=self._on_token_update,
        )
        self.client = ApplianceClient(
            self._token_manager, external_user_agent="HomeAssistant-aeg_pracka"
        )
        self.washers: dict[str, Washer] = {}
        self._send_lock = asyncio.Lock()
        self._refresh_timers: list[CALLBACK_TYPE] = []

    @callback
    def _on_token_update(self, access_token: str, refresh_token: str, api_key: str) -> None:
        """Persist rotated tokens, otherwise the next restart would fail."""
        entry = self.config_entry
        if (
            entry.data.get(CONF_ACCESS_TOKEN) == access_token
            and entry.data.get(CONF_REFRESH_TOKEN) == refresh_token
        ):
            return
        self.hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_ACCESS_TOKEN: access_token,
                CONF_REFRESH_TOKEN: refresh_token,
                CONF_API_KEY: api_key,
            },
        )

    async def async_discover(self) -> None:
        """Find washers on the account (run once on setup)."""
        try:
            appliances = await self.client.get_appliances()
        except Exception as err:  # SDK wraps everything in its own exceptions
            if getattr(err, "status", None) in (401, 403):
                raise ConfigEntryAuthFailed("Electrolux rejected the credentials") from err
            # "Not ready" makes Home Assistant retry, e.g. when DNS is not up yet after a restart.
            raise ConfigEntryNotReady(f"Cannot list appliances: {err}") from err

        for appliance in appliances:
            try:
                details = await self.client.get_appliance_details(appliance.applianceId)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Details for %s not loaded: %s", appliance.applianceName, err)
                details = None
            self.washers[appliance.applianceId] = Washer(appliance, details, None)

        if not self.washers:
            _LOGGER.warning("No appliance found on the Electrolux account")

    async def _async_update_data(self) -> dict[str, Washer]:
        for appliance_id, washer in self.washers.items():
            try:
                washer.set_polled(await self.client.get_appliance_state(appliance_id))
            except Exception as err:
                if getattr(err, "status", None) in (401, 403):
                    raise ConfigEntryAuthFailed("Electrolux rejected the credentials") from err
                raise UpdateFailed(f"Cannot read washer state: {err}") from err
            washer.track_cycle()
        # Poll every minute while something runs, so phase / time to end stay fresh.
        busy = any(w.state_key in RUNNING_STATES for w in self.washers.values())
        self.update_interval = ACTIVE_SCAN_INTERVAL if busy else SCAN_INTERVAL
        return self.washers

    # ---- live stream -------------------------------------------------------

    def start_stream(self) -> None:
        """Run the SSE stream for the lifetime of the config entry."""
        for appliance_id in self.washers:
            self.client.add_listener(appliance_id, self._make_listener(appliance_id))

        async def _resync() -> None:
            await self.async_request_refresh()

        self.config_entry.async_create_background_task(
            self.hass,
            self.client.start_event_stream(do_on_livestream_opening_list=[_resync]),
            name=f"{DOMAIN}_sse",
        )

    def _make_listener(self, appliance_id: str):
        @callback
        def _listener(event: dict[str, Any]) -> None:
            washer = self.washers.get(appliance_id)
            if washer is None or washer.state is None:
                return
            before = washer.state_key
            washer.state = apply_sse_update(washer.state, event)
            if event.get("property") is not None and event.get("value") is not None:
                washer.remember(event["property"], event["value"])
                _LOGGER.debug("Live update: %s = %s", event["property"], event["value"])
            washer.track_cycle()
            # Don't use async_set_updated_data: it postpones the REST poll on every
            # SSE tick, and the stream does not always carry phase / time to end.
            self.data = self.washers
            self.async_update_listeners()
            if washer.state_key != before:
                # State changed (e.g. started) - fetch the full state right away.
                self.hass.async_create_task(self.async_request_refresh())

        return _listener

    # ---- commands ----------------------------------------------------------

    async def async_send(self, appliance_id: str, command: dict[str, Any]) -> None:
        """Send a command and refresh the state."""
        washer = self.washers[appliance_id]
        remote = str(washer.get("remoteControl", "")).upper()
        if remote and "ENABLED" not in remote:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="remote_disabled")
        async with self._send_lock:
            selections = command.get("userSelections")
            if isinstance(selections, dict) and len(selections) > 1 and "programUID" in selections:
                # The programme may have changed while this command was waiting.
                selections["programUID"] = washer.get(PROGRAM) or selections["programUID"]
            _LOGGER.debug("Command: %s", command)
            try:
                await self.client.send_command(appliance_id, command)
            except Exception as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="command_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            washer.command_sent(command)
            self.async_update_listeners()
        self._schedule_refresh()

    @callback
    def _schedule_refresh(self) -> None:
        """Poll after a command; an immediate poll would only return the old state."""
        self.cancel_refresh()

        async def _refresh(_now: Any) -> None:
            await self.async_request_refresh()

        self._refresh_timers = [async_call_later(self.hass, delay, _refresh) for delay in REFRESH_AFTER_COMMAND]

    @callback
    def cancel_refresh(self) -> None:
        """Drop planned polls."""
        while self._refresh_timers:
            self._refresh_timers.pop()()
