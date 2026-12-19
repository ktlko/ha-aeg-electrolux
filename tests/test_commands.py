"""Commands against a simulated cloud whose REST state lags behind the live stream."""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from electrolux_group_developer_sdk.client.dto.appliance_state import ApplianceState

from custom_components.aeg_pracka import button, coordinator as module
from custom_components.aeg_pracka.coordinator import PROGRAM, AegPrackaCoordinator, Washer

from test_entities import DATA

COTTON, SYNTHETIC = "COTTON_PR_COTTONS", "SYNTHETIC_PR_SYNTHETICS"
STAIN, PREWASH, POD = (f"userSelections/EWX1493A_{k}" for k in ("stain", "preWashPhase", "pod"))


class Cloud:
    """Coordinator with one washer, a controllable clock and a stale REST state."""

    def __init__(self, monkeypatch, program=SYNTHETIC, state="READY_TO_START"):
        self.now, self.sent, self.timers = 1000.0, [], []
        monkeypatch.setattr(module, "monotonic", lambda: self.now)
        monkeypatch.setattr(module, "async_call_later", lambda h, delay, f: (self.timers.append(delay), lambda: None)[1])
        self.rest = self.make_state(program, state)
        c = self.c = object.__new__(AegPrackaCoordinator)
        c.hass = MagicMock()
        c.client = SimpleNamespace(send_command=self.send, get_appliance_state=self.get)
        c.async_update_listeners = lambda: None
        c._send_lock, c._refresh_timers = asyncio.Lock(), []
        details = SimpleNamespace(applianceInfo=None, capabilities=copy.deepcopy(DATA["capabilities"]))
        self.w = Washer(SimpleNamespace(applianceType="WM", applianceName="W"), details, self.rest)
        c.washers = {"x": self.w}
        self.live = c._make_listener("x")

    @staticmethod
    def make_state(program, state="READY_TO_START", **options):
        props = copy.deepcopy(DATA["state"]["properties"])
        props["reported"].update(applianceState=state, remoteControl="ENABLED", cyclePhase="UNAVAILABLE")
        props["reported"]["userSelections"].update(
            programUID=program, analogTemperature="40_CELSIUS", EWX1493A_stain=False,
            EWX1493A_preWashPhase=False, EWX1493A_pod=False, **options)
        return ApplianceState(applianceId="x", connectionState="connected", status="enabled", properties=props)

    async def send(self, _id, command):
        await asyncio.sleep(0)
        self.sent.append(copy.deepcopy(command))

    async def get(self, _id):
        return self.rest.model_copy(deep=True)

    def command(self, **selections):
        return self.c.async_send("x", {"userSelections": selections})

    def poll(self, after):
        self.now += after
        asyncio.run(self.c._async_update_data())


def test_stale_rest_does_not_undo_a_programme_change(monkeypatch):
    cloud = Cloud(monkeypatch)
    asyncio.run(cloud.command(programUID=COTTON))
    assert cloud.w.get(PROGRAM) == COTTON
    cloud.live({"property": PROGRAM, "value": COTTON})
    cloud.poll(10)  # REST still says synthetics
    assert cloud.w.get(PROGRAM) == COTTON
    assert cloud.timers == [12, 35]


def test_option_keeps_the_current_programme(monkeypatch):
    cloud = Cloud(monkeypatch)

    async def taps():
        # All three are built while synthetics is still selected.
        await asyncio.gather(
            cloud.command(programUID=COTTON),
            cloud.command(EWX1493A_stain=True, programUID=SYNTHETIC),
            cloud.command(EWX1493A_pod=True, programUID=SYNTHETIC),
        )

    asyncio.run(taps())
    assert [c["userSelections"]["programUID"] for c in cloud.sent] == [COTTON] * 3
    assert cloud.w.get(STAIN) is True and cloud.w.get(POD) is True


def test_excluded_option_goes_off(monkeypatch):
    cloud = Cloud(monkeypatch, COTTON)
    asyncio.run(cloud.command(EWX1493A_stain=True, programUID=COTTON))
    asyncio.run(cloud.command(EWX1493A_preWashPhase=True, programUID=COTTON))
    cloud.poll(10)
    assert cloud.w.get(PREWASH) is True and cloud.w.get(STAIN) is False


def test_rest_wins_again_later(monkeypatch):
    cloud = Cloud(monkeypatch, COTTON)
    asyncio.run(cloud.command(EWX1493A_pod=True, programUID=COTTON))
    cloud.poll(35)  # the washer did not take it
    assert cloud.w.get(POD) is False and not cloud.w.fresh


def test_knob_on_the_washer_wins_over_a_command(monkeypatch):
    cloud = Cloud(monkeypatch)
    asyncio.run(cloud.command(programUID=COTTON))
    cloud.live({"property": PROGRAM, "value": SYNTHETIC})
    cloud.poll(1)
    assert cloud.w.get(PROGRAM) == SYNTHETIC


def test_rejected_command_changes_nothing(monkeypatch):
    cloud = Cloud(monkeypatch)

    async def reject(*_):
        raise RuntimeError("406")

    cloud.c.client.send_command = reject
    with pytest.raises(module.HomeAssistantError):
        asyncio.run(cloud.command(programUID=COTTON))
    assert cloud.w.get(PROGRAM) == SYNTHETIC and not cloud.c._send_lock.locked()


def test_options_follow_programme_and_temperature(monkeypatch):
    w = Cloud(monkeypatch, COTTON).w
    assert w.supported(STAIN) and not w.supported("userSelections/steamValue")
    w._set("userSelections/analogTemperature", "30_CELSIUS")
    assert not w.supported(STAIN) and w.supported(PREWASH)
    w._set("userSelections/analogTemperature", "COLD")
    assert not w.supported(STAIN)
    w._set("userSelections/analogTemperature", "60_CELSIUS")
    assert w.supported(STAIN)
    w._set(PROGRAM, "DRUM_CLEAN_PR_MACHINECLEAN")
    assert not any(w.supported(p) for p in (STAIN, PREWASH, POD))


@pytest.mark.parametrize(("state", "phase", "expected"), [
    ("IDLE", "UNAVAILABLE", {"ON"}), ("READY_TO_START", "UNAVAILABLE", {"START"}),
    ("RUNNING", "WASH", {"PAUSE"}), ("PAUSED", "WASH", {"RESUME", "STOPRESET"}),
    ("DELAYED_START", "UNAVAILABLE", {"PAUSE"}), ("RUNNING", "ANTICREASE", {"PAUSE", "STOPRESET"}),
])
def test_buttons_follow_the_state(monkeypatch, state, phase, expected):
    w = Cloud(monkeypatch, state=state).w
    w._set("cyclePhase", phase)
    assert {c for _, c in button.BUTTONS if w.accepts(c)} == expected


def test_appliance_without_rules_accepts_everything(monkeypatch):
    w = Cloud(monkeypatch).w
    w.details = None
    assert w.accepts("OFF") and w.supported(STAIN)
