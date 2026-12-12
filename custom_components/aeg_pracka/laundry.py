"""Known properties of laundry and dish care appliances, with translated names.

Covers capabilities as well as values the appliance only reports in its state. Paths are written
without the model prefix (userSelections/EWX1493A_stain -> userSelections/stain).
"""

from __future__ import annotations

from dataclasses import dataclass
import re

MODEL_PREFIX = re.compile(r"^[A-Z0-9]{6,}_")


@dataclass(frozen=True)
class Field:
    """How one property is shown."""

    key: str  # translation key
    platform: str  # sensor, binary_sensor, switch, select, number
    # boolean, enum, text, number, code (255 = not set), counter, step (STEP_4 -> 4), seconds, total_seconds, offset, memory, maintenance
    kind: str = "boolean"
    category: str | None = None  # diagnostic, config
    icon: str | None = None


def _sensor(key: str, kind: str, icon: str, category: str | None = None) -> Field:
    return Field(key, "sensor", kind, category, icon)


def _flag(key: str, icon: str, category: str | None = None) -> Field:
    return Field(key, "binary_sensor", "boolean", category, icon)


def _switch(key: str, icon: str, category: str | None = None) -> Field:
    return Field(key, "switch", "boolean", category, icon)


def _select(key: str, icon: str, category: str | None = None) -> Field:
    return Field(key, "select", "enum", category, icon)


DIAG = "diagnostic"

FIELDS: dict[str, Field] = {
    # Cycle
    "cycleSubPhase": _sensor("podfaza", "enum", "mdi:state-machine"),
    "startTime": _sensor("odlozeny_start", "seconds", "mdi:clock-start"),
    "stopTime": Field("odlozene_dokoncenie", "number", "seconds", None, "mdi:clock-end"),
    "minFinishInTime": _sensor("najskor_hotove", "seconds", "mdi:clock-fast"),
    "remoteNotificationPending": _flag("cakajuca_notifikacia", "mdi:bell-outline", DIAG),
    # Programme options that can be changed
    "userSelections/extraRinseNumber": _select("extra_plakanie", "mdi:water-plus"),
    "userSelections/steamValue": _select("para", "mdi:weather-fog"),
    "userSelections/timeManagerLevel": _select("skratenie_casu", "mdi:timer-cog-outline"),
    "userSelections/preWashPhase": _switch("predpieranie", "mdi:washing-machine"),
    "userSelections/stain": _switch("skvrny", "mdi:liquid-spot"),
    "userSelections/pod": _switch("kapsula", "mdi:pill"),
    "userSelections/nightCycle": _switch("nocny_cyklus", "mdi:weather-night"),
    "userSelections/rinseHold": _switch("zastavenie_s_vodou", "mdi:waves-arrow-up"),
    "userSelections/anticreaseNoSteam": _switch("proti_pokrceniu", "mdi:tshirt-crew-outline"),
    "userSelections/anticreaseWSteam": _switch("proti_pokrceniu_para", "mdi:tshirt-crew"),
    # Programme options that are only reported
    "userSelections/wetMode": _flag("rezim_prania", "mdi:washing-machine"),
    "userSelections/dryMode": _flag("rezim_susenia", "mdi:tumble-dryer"),
    "userSelections/steamMode": _flag("rezim_pary", "mdi:weather-fog"),
    "userSelections/wmEconomy": _flag("usporny_rezim", "mdi:leaf"),
    "userSelections/intensive": _flag("intenzivne_pranie", "mdi:arm-flex"),
    "userSelections/ultraMix": _flag("ultramix", "mdi:blender"),
    "userSelections/easyIron": _flag("lahke_zehlenie", "mdi:iron"),
    "userSelections/tcSensor": _flag("snimac_tc", "mdi:help-circle-outline", DIAG),
    "userSelections/aDProDark": _flag("davkovanie_tmave", "mdi:tshirt-v"),
    "userSelections/aDProMix": _flag("davkovanie_miesane", "mdi:tshirt-v-outline"),
    "userSelections/aDProWhite": _flag("davkovanie_biele", "mdi:tshirt-v-outline"),
    "userSelections/finishNow": _flag("dokoncit_hned", "mdi:flag-checkered"),
    "userSelections/greenCare": _flag("eko_starostlivost", "mdi:sprout"),
    "userSelections/spinProfile": _flag("profil_odstredovania", "mdi:rotate-right"),
    "userSelections/memoryId": _sensor("cislo_pamate", "code", "mdi:numeric", DIAG),
    "cycleMemory1": _sensor("pamat_1", "memory", "mdi:numeric-1-box-outline"),
    "cycleMemory2": _sensor("pamat_2", "memory", "mdi:numeric-2-box-outline"),
    "cycleMemory3": _sensor("pamat_3", "memory", "mdi:numeric-3-box-outline"),
    # Water and dosing
    "fCMiscellaneousState/waterUsage": _sensor("spotreba_vody", "number", "mdi:water"),
    "fCMiscellaneousState/ecoLevel": _sensor("eko_hodnotenie", "code", "mdi:leaf"),
    "fCMiscellaneousState/tankADetLoadForNominalWeight": _sensor("davka_plna_a", "number", "mdi:cup-water", DIAG),
    "fCMiscellaneousState/tankBDetLoadForNominalWeight": _sensor("davka_plna_b", "number", "mdi:cup-water", DIAG),
    "fCMiscellaneousState/adTankADetLoaded": _sensor("nadavkovane_a", "number", "mdi:cup-water"),
    "fCMiscellaneousState/adTankBDetLoaded": _sensor("nadavkovane_b", "number", "mdi:cup-water"),
    "fCMiscellaneousState/adTankBSoftLoaded": _sensor("nadavkovana_avivaz", "number", "mdi:flower"),
    "fCMiscellaneousState/detergentExtradosage": _sensor("pridavok_prostriedku", "number", "mdi:plus-box-outline"),
    "fCMiscellaneousState/softenerExtradosage": _sensor("pridavok_avivaze", "number", "mdi:plus-box-outline"),
    "fCMiscellaneousState/tankAReserve": _flag("nadrzka_a_dochadza", "mdi:cup-outline"),
    "fCMiscellaneousState/tankBReserve": _flag("nadrzka_b_dochadza", "mdi:cup-outline"),
    "userSelections/adTankASel": _sensor("davkovanie_a", "enum", "mdi:cup"),
    "userSelections/adTankBSel": _sensor("davkovanie_b", "enum", "mdi:cup"),
    "autoDosing/adTankAConfiguration": _sensor("nadrzka_a", "enum", "mdi:cup", DIAG),
    "autoDosing/adTankBConfiguration": _sensor("nadrzka_b", "enum", "mdi:cup", DIAG),
    "autoDosing/adTankADetStandardDose": _sensor("standardna_davka_a", "number", "mdi:cup-water", DIAG),
    "autoDosing/adTankBDetStandardDose": _sensor("standardna_davka_b", "number", "mdi:cup-water", DIAG),
    "autoDosing/adTankBSoftStandardDose": _sensor("standardna_davka_avivaze", "number", "mdi:flower", DIAG),
    "autoDosing/adLocalFineTuning": _flag("doladenie_davky", "mdi:tune", DIAG),
    "waterSoftenerMode": _sensor("zmakcovanie_vody", "enum", "mdi:water-check", DIAG),
    # Counters
    "totalWashCyclesCount": _sensor("pocet_pracich_cyklov", "counter", "mdi:counter", DIAG),
    "totalWashingTime": _sensor("cas_prania", "total_seconds", "mdi:timer-outline", DIAG),
    # Appliance settings
    "uiLockMode": _switch("detska_poistka", "mdi:lock", "config"),
    "endOfCycleSound": _select("zvuk_na_konci", "mdi:volume-high", "config"),
    "displayLight": _sensor("jas_displeja", "step", "mdi:brightness-6", DIAG),
    "language": _sensor("jazyk", "enum", "mdi:translate", DIAG),
    "defaultExtraRinse": _sensor("predvolene_plakanie", "enum", "mdi:water-plus", DIAG),
    "miscellaneous/defaultSoftPlus": _flag("predvolene_soft_plus", "mdi:flower", DIAG),
    # Connection and software. Always-on Wi-Fi is read-only on purpose: off would cut the appliance off.
    "networkInterfaceAlwaysOn": _flag("wifi_stale_zapnuta", "mdi:wifi-lock", DIAG),
    "networkInterface/otaState": _sensor("aktualizacia", "enum", "mdi:update", DIAG),
    "networkInterface/swVersion": _sensor("verzia_wifi", "text", "mdi:chip", DIAG),
    "networkInterface/swAncAndRevision": _sensor("revizia_wifi", "text", "mdi:chip", DIAG),
    "networkInterface/niuSwUpdateCurrentDescription": _sensor("oznacenie_wifi", "text", "mdi:chip", DIAG),
    "networkInterface/timeZoneDatabaseName": _sensor("casove_pasmo", "text", "mdi:map-clock", DIAG),
    "networkInterface/autoLocalTimeOffset": _sensor("posun_casu", "offset", "mdi:clock-outline", DIAG),
    "applianceUiSwVersion": _sensor("verzia_panela", "text", "mdi:chip", DIAG),
    "applianceMainBoardSwVersion": _sensor("verzia_dosky", "text", "mdi:chip", DIAG),
    "cpv": _sensor("cpv", "text", "mdi:identifier", DIAG),
}

MAINTENANCE = re.compile(r"^applianceCareAndMaintenance\d+/(\d+)$")
MAINTENANCE_FIELD = Field("udrzba", "binary_sensor", "maintenance", DIAG, "mdi:wrench-clock")


def normalize(path: str) -> str:
    """Path without the model prefix of its last part."""
    head, _, last = path.rpartition("/")
    last = MODEL_PREFIX.sub("", last)
    return f"{head}/{last}" if head else last


def field(path: str) -> Field | None:
    return MAINTENANCE_FIELD if MAINTENANCE.match(path) else FIELDS.get(normalize(path))


def unique_key(path: str) -> str:
    return "g_" + path.replace("/", "_").lower()


_BY_KEY = {unique_key(path): path for path in FIELDS}
_KEY_PREFIX = re.compile(r"^(g_userselections_)([a-z0-9]{6,}_)(.+)$")


def path_from_key(key: str) -> str | None:
    """Property path of a registered entity ('g_userselections_ewx1493a_stain'), None when unknown."""
    if key in _BY_KEY:
        return _BY_KEY[key]
    if (m := _KEY_PREFIX.match(key)) and (path := _BY_KEY.get(m[1] + m[3])):
        head, _, last = path.rpartition("/")
        return f"{head}/{m[2].upper()}{last}"
    if m := re.match(r"^g_appliancecareandmaintenance(\d+)_(\d+)$", key):
        return f"applianceCareAndMaintenance{m[1]}/{m[2]}"
    return None
