"""AprilAire thermostat and attached IAQ profile."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from math import ceil, floor, isclose
from typing import Any

from ..models import DeviceRecord
from .base import (
    CommandAccessError,
    CommandCapability,
    CommandNotSupportedError,
    CommandType,
    CommandValidationError,
    DeviceCapabilities,
    DeviceCommand,
    EncodedCommand,
    EvidenceLevel,
    ProfileEntitySet,
    ProfileStatusRequest,
    SetAttachedDehumidifierPower,
    SetAttachedDehumidifierTarget,
    SetAttachedHumidifierPower,
    SetAttachedHumidifierTarget,
    SetThermostatFan,
    SetThermostatHold,
    SetThermostatMode,
    SetThermostatSetpoints,
)
from .common import (
    coerce_bool,
    coerce_float,
    coerce_int,
    explicit_installation,
    explicit_temperature_unit,
    first_nested,
    first_present,
    first_value,
    normalize_string,
    select_sensor_reading,
)

THERMOSTAT_REPORTING_TYPE = "thermostat"
THERMOSTAT_ZONES = ("PZ1", "SZ2", "SZ3")
_AIR_TEMPERATURE_KEYS = {
    "outdoor": "outdoor_temperature",
    "return-air": "return_air_temperature",
    "leaving-air": "leaving_air_temperature",
}
THERMOSTAT_ZONE_SETTINGS_KEYS = {
    "PZ1": "thermostatPZ1",
    "SZ2": "thermostatSZ2",
    "SZ3": "thermostatSZ3",
}
THERMOSTAT_ZONE_BY_HIERARCHY_ZONE = {1: "PZ1", 2: "SZ2", 3: "SZ3"}
THERMOSTAT_IAQ_EQUIPMENT: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "humidifier": ("iaq_humidifier", "humidifier", ("humidifier",)),
    "dehumidifier": ("iaq_dehumidifier", "dehumidifier", ("dehumidifier",)),
    "freshair": ("iaq_freshair", "freshair", ("freshAir", "freshair")),
    "aircleaning": ("iaq_aircleaning", "aircleaning", ("airCleaning", "aircleaning")),
}
THERMOSTAT_IAQ_MESSAGE_KEYS = {
    "HumidifierStatus": "iaq_humidifier",
    "DehumidifierStatus": "iaq_dehumidifier",
    "FreshAirStatus": "iaq_freshair",
    "AirCleaningStatus": "iaq_aircleaning",
}

_MODE_BY_ID = {1: "off", 2: "heat", 3: "cool", 4: "auto", 5: "emergency-heat"}
_MODE_ID_BY_VALUE = {value: key for key, value in _MODE_BY_ID.items()}
_FAN_BY_ID = {1: "auto", 2: "on", 3: "circulate"}
_FAN_ID_BY_VALUE = {value: key for key, value in _FAN_BY_ID.items()}
_HOLD_BY_ID = {0: "none", 1: "temporary", 2: "permanent", 3: "vacation"}
_HOLD_ID_BY_VALUE = {value: key for key, value in _HOLD_BY_ID.items()}
_CONFIRMED_8920W_MODES = ("off", "heat", "cool", "auto")
# Issue 24: on an 8920W_GS (firmware 3.04.6) a string `mode` PATCH of "eheat"
# switched the wall unit to EM-HEAT and "heat" switched it back, each echoed by
# the settings. Offered only on that model family's string mode contract.
_CONFIRMED_8920W_EMERGENCY_HEAT_MODE = "emergency-heat"
_CONFIRMED_8920W_FANS = ("auto", "on", "circulate")
_CONFIRMED_8920W_HOLDS = ("none", "temporary", "permanent", "vacation")
_CONFIRMED_8920W_MODELS = frozenset({"8920W", "8920W_GS"})
# PR 27: the exact API model "8476w" (reported in lower case) was run on the
# contributor's thermostat with the 8920W native-Celsius readings and the
# mode, fan and setpoint writes; changes were followed on the wall unit and in
# the official app, in both directions. Hold, emergency heat and
# attached-dehumidifier writes were not part of that test, so those gates keep
# to the 8920W models.
_REPORTER_TESTED_8476W_MODELS = frozenset({"8476w"})
_8920W_CONTRACT_MODELS = _CONFIRMED_8920W_MODELS | _REPORTER_TESTED_8476W_MODELS
_CONFIRMED_6003_MODELS = frozenset({"6003", "6003_GS"})
_CONFIRMED_THERMOSTAT_MODELS = _8920W_CONTRACT_MODELS | _CONFIRMED_6003_MODELS
# Exact models whose readings are reporter-tested as native Celsius (issue 18)
# but whose write contracts are not confirmed. They gain typed telemetry only.
_NATIVE_CELSIUS_READ_ONLY_MODELS = frozenset({"S86WMUPR"})
_NATIVE_CELSIUS_MODELS = _CONFIRMED_THERMOSTAT_MODELS | _NATIVE_CELSIUS_READ_ONLY_MODELS
_CONFIRMED_8920W_NATIVE_TEMPERATURE_UNIT = "C"
_CONFIRMED_8920W_HEAT_RANGE_F = (40, 90)
_CONFIRMED_8920W_COOL_RANGE_F = (50, 93)
_CONFIRMED_8920W_STEP_C = 5 / 9
# A Celsius-display thermostat uses a 0.5°C grid. The Fahrenheit limits snap
# inward to that grid: heat 4.5 to 32.0°C and cool 10.0 to 33.5°C.
_CELSIUS_DISPLAY_STEP_C = 0.5
# The heat/cool gap is an installer setting (2 to 9°F, default 3°F) reported in
# device setup. These defaults apply only when it is missing. On a 6003 a 1.5°C
# pair was stored and a 1.0°C pair was silently ignored (issue 9).
_DEADBAND_RANGE_F = (2, 9)
_DEFAULT_DEADBAND_F = 3
_DEFAULT_DEADBAND_C = 1.5
_TEMPERATURE_WIRE_DECIMALS = 2
_TEMPERATURE_CONFIRM_ABS_TOLERANCE_C = 0.011
_TEMPERATURE_WIRE_RANGE_TOLERANCE_F = 0.02
_ACTIVE_HEATING_STATUSES = frozenset(
    {
        "active",
        "heating",
        "heat",
        "aux-heat",
        "emergency-heat",
        "on",
        "stage1",
        "stage2",
        "stage3",
        "stage4",
    }
)
_ACTIVE_COOLING_STATUSES = frozenset(
    {"active", "cooling", "cool", "on", "stage1", "stage2", "stage3", "stage4"}
)
_INACTIVE_OPERATING_STATUSES = frozenset({"idle", "inactive", "off"})
_OPERATING_STATE_BY_EQUIPMENT_STATUS = {
    "off": "off",
    "heating": "heating",
    "heat": "heating",
    "aux-heat": "heating",
    "emergency-heat": "heating",
    "cooling": "cooling",
    "cool": "cooling",
    "fan": "fan",
    "fan-only": "fan",
    "fan-on": "fan",
    "idle": "idle",
    "inactive": "idle",
    "standby": "idle",
}


@dataclass(frozen=True, slots=True)
class _EnumSettingCodec:
    """Describe one observed string/numeric thermostat enum contract."""

    string_key: str
    numeric_key: str
    numeric_values: dict[str, int]
    label: str
    string_values: dict[str, str] = field(default_factory=dict)


_MODE_CODEC = _EnumSettingCodec(
    "mode",
    "ModeId",
    _MODE_ID_BY_VALUE,
    "thermostat mode",
    {"emergency-heat": "eheat"},
)
_FAN_CODEC = _EnumSettingCodec(
    "fan",
    "FanId",
    _FAN_ID_BY_VALUE,
    "fan mode",
    {"circulate": "circ"},
)
_HOLD_CODEC = _EnumSettingCodec("holdType", "HoldType", _HOLD_ID_BY_VALUE, "hold mode")


@dataclass(frozen=True, slots=True)
class NormalizedThermostatZoneState:
    """Normalized per-zone thermostat state."""

    zone_key: str
    settings_key: str
    temperature_unit: str | None = None
    raw_mode: str | None = None
    raw_fan: str | None = None
    raw_hold_type: str | None = None
    current_temperature: float | None = None
    current_humidity: float | None = None
    heat_setpoint: float | None = None
    cool_setpoint: float | None = None
    equipment_status: str | None = None
    heating_status: str | None = None
    cooling_status: str | None = None
    fan_on: bool | None = None
    operating_state: str | None = None
    hvac_service_remaining: int | None = None
    outdoor_temperature: float | None = None
    outdoor_humidity: float | None = None


@dataclass(frozen=True, slots=True)
class NormalizedThermostatIAQState:
    """Normalized attached IAQ status."""

    kind: str
    status: str | None = None
    service_remaining: int | None = None
    needs_service: bool | None = None


@dataclass(frozen=True, slots=True)
class NormalizedAttachedHumidifierState:
    """Global humidifier attached to a thermostat."""

    installed: bool
    mode: str | None = None
    current_humidity: float | None = None
    target_humidity: int | None = None
    equipment_status: str | None = None
    water_panel_remaining: int | None = None
    water_panel_needs_service: bool | None = None


@dataclass(frozen=True, slots=True)
class NormalizedAttachedDehumidifierState:
    """Global dehumidifier attached to a thermostat's equipment control module."""

    installed: bool
    mode: str | None = None
    current_humidity: float | None = None
    target_humidity: int | None = None
    target_reported: bool = False
    equipment_status: str | None = None
    min_target: int | None = None
    max_target: int | None = None
    service_remaining: int | None = None
    needs_service: bool | None = None


@dataclass(frozen=True, slots=True)
class NormalizedThermostatState:
    """Normalized thermostat state consumed by entities."""

    zones: dict[str, NormalizedThermostatZoneState] = field(default_factory=dict)
    iaq: dict[str, NormalizedThermostatIAQState] = field(default_factory=dict)
    attached_humidifier: NormalizedAttachedHumidifierState | None = None
    attached_dehumidifier: NormalizedAttachedDehumidifierState | None = None
    temperature_unit: str | None = None
    air_temperatures: dict[str, float | None] = field(default_factory=dict)


def _normalize_air_temperatures(
    record: DeviceRecord, zones: tuple[str, ...]
) -> dict[str, float | None]:
    """Return one reading for each listed device-wide air sensor.

    Every zone status repeats the same physical sensors (issue 29), but zones
    publish at different times. The newest status with a reporting entry
    supplies the value. An entry that is not reporting keeps its sensor
    without a value.
    """
    statuses = sorted(
        (_zone_mapping(record, zone)[2] for zone in zones),
        key=lambda status: str(status.get("asOf") or ""),
        reverse=True,
    )
    readings: dict[str, float | None] = {}
    for status in statuses:
        sensors = status.get("tempSensors")
        for sensor in sensors if isinstance(sensors, list) else ():
            if not isinstance(sensor, dict):
                continue
            key = _AIR_TEMPERATURE_KEYS.get(str(sensor.get("type")))
            if key is None or readings.get(key) is not None:
                continue
            readings[key] = (
                coerce_float(sensor.get("reading"))
                if sensor.get("status") == "reporting"
                else None
            )
    if any("outdoorTemperature" in status for status in statuses):
        # The zone sensors already show this value.
        readings.pop("outdoor_temperature", None)
    return readings


def _zone_dynamic_sensor_keys(
    record: DeviceRecord,
    zone: str,
) -> list[str]:
    """Return dynamic telemetry keys reported for one thermostat zone."""
    prefix = f"thermostat_{zone.lower()}"
    _, settings, status = _zone_mapping(record, zone)
    keys: list[str] = []
    if "tempSensors" in status or "currentTemperature" in status:
        keys.append(f"{prefix}_indoor_temperature")
    if "humSensors" in status or "currentHumidity" in status:
        keys.append(f"{prefix}_indoor_humidity")
    if any(key in settings for key in ("heatSetpoint", "HeatSetpoint", "heat")):
        keys.append(f"{prefix}_heat_setpoint")
    if any(key in settings for key in ("coolSetpoint", "CoolSetpoint", "cool")):
        keys.append(f"{prefix}_cool_setpoint")
    if "outdoorTemperature" in status:
        keys.append(f"{prefix}_outdoor_temperature")
    if "outdoorHumidity" in status:
        keys.append(f"{prefix}_outdoor_humidity")
    if any(
        key in status
        for key in ("equipmentStatus", "heatingStatus", "coolingStatus", "isFanOn")
    ):
        keys.append(f"{prefix}_equipment_status")
    if "hvacServiceRemaining" in status or "hvacService" in status:
        keys.append(f"{prefix}_hvac_service_remaining")
    return keys


def _iaq_dynamic_sensor_keys(
    record: DeviceRecord,
    normalized: NormalizedThermostatState,
) -> list[str]:
    """Return status/service keys for explicitly normalized attached IAQ."""
    keys: list[str] = []
    for kind in normalized.iaq:
        status_key = THERMOSTAT_IAQ_EQUIPMENT[kind][0]
        payload = record.status_payloads.get(status_key, {})
        if "equipmentStatus" in payload:
            keys.append(f"iaq_{kind}_status")
        if (
            "filterService" in payload
            or "serviceRemaining" in payload
            or isinstance(payload.get("service"), dict)
        ):
            keys.append(f"iaq_{kind}_service_remaining")
    return keys


def _attached_humidifier_entity_keys(
    record: DeviceRecord,
    attached: NormalizedAttachedHumidifierState | None,
) -> tuple[list[str], list[str]]:
    """Return reported water-panel sensor and binary-sensor keys."""
    if attached is None:
        return [], []
    status = record.status_payloads.get("iaq_humidifier", {})
    panel = status.get("waterPanelService")
    panel = panel if isinstance(panel, dict) else {}
    sensors = (
        ["attached_humidifier_water_panel_remaining"]
        if "remaining" in panel
        else []
    )
    binary = (
        ["attached_humidifier_water_panel_service"]
        if "needsService" in panel
        else []
    )
    return sensors, binary


def thermostat_zone_from_value(value: Any) -> str | None:
    """Normalize only observed zone representations."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return THERMOSTAT_ZONE_BY_HIERARCHY_ZONE.get(value)
    if isinstance(value, str):
        normalized = value.strip().upper()
        if normalized in THERMOSTAT_ZONES:
            return normalized
        if normalized.isdigit():
            return THERMOSTAT_ZONE_BY_HIERARCHY_ZONE.get(int(normalized))
    return None


def thermostat_status_key_for_zone(zone_key: str) -> str:
    """Return the settings/status key for a known zone."""
    return THERMOSTAT_ZONE_SETTINGS_KEYS[zone_key]


def thermostat_status_key_from_message(
    record: DeviceRecord,
    message: dict[str, Any],
) -> str:
    """Route a status frame without assuming a primary zone."""
    zone = thermostat_zone_from_value(
        first_value(
            first_present(message, "zone"),
            first_present(message, "Zone"),
            record.hierarchy.zone,
        )
    )
    return thermostat_status_key_for_zone(zone) if zone else "thermostat_unknown"


def record_has_thermostat_hint(record: DeviceRecord) -> bool:
    """Return whether explicit payload structure identifies a thermostat."""
    return (
        record.profile_key == "thermostat"
        or record.device_setup.get("type") == THERMOSTAT_REPORTING_TYPE
        or any(
            key in record.effective_device_settings
            for key in THERMOSTAT_ZONE_SETTINGS_KEYS.values()
        )
        or any(key in record.status_payloads for key in THERMOSTAT_ZONE_SETTINGS_KEYS.values())
    )


def thermostat_zone_keys_for_record(
    record: DeviceRecord,
    *,
    include_hierarchy: bool = False,
) -> tuple[str, ...]:
    """Return zones explicitly present in settings, status, setup, or hierarchy."""
    settings_keys = {
        zone
        for zone, settings_key in THERMOSTAT_ZONE_SETTINGS_KEYS.items()
        if settings_key in record.effective_device_settings
    }
    # DeviceSettings is the authoritative capability snapshot. WebSocket
    # settings are merged, while a full REST document can explicitly remove a
    # zone without stale status retaining its entity.
    keys: set[str] = settings_keys or {
        zone
        for zone, settings_key in THERMOSTAT_ZONE_SETTINGS_KEYS.items()
        if settings_key in record.status_payloads or settings_key in record.device_setup
    }
    if include_hierarchy:
        hierarchy_zone = thermostat_zone_from_value(record.hierarchy.zone)
        if hierarchy_zone:
            keys.add(hierarchy_zone)
    return tuple(zone for zone in THERMOSTAT_ZONES if zone in keys)


def thermostat_iaq_status_key_for_message(
    record: DeviceRecord,
    message: dict[str, Any],
) -> str | None:
    """Route IAQ status only when explicit thermostat evidence exists."""
    if not record_has_thermostat_hint(record):
        return None
    return THERMOSTAT_IAQ_MESSAGE_KEYS.get(str(message.get("_type")))


def _normalize_enum(value: Any, numeric: dict[int, str]) -> str | None:
    """Normalize an observed string or released numeric enum."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return numeric.get(value)
    return normalize_string(value)


def _emergency_heat_writable(record: DeviceRecord, zone: str) -> bool:
    """Return whether this zone uses the confirmed 8920W string mode contract."""
    return _thermostat_model(record) in _CONFIRMED_8920W_MODELS and isinstance(
        _zone_mapping(record, zone)[1].get("mode"), str
    )


def _normalize_mode(value: Any) -> str | None:
    """Normalize the 8920W_GS emergency-heat shorthand (issue 24)."""
    normalized = _normalize_enum(value, _MODE_BY_ID)
    return "emergency-heat" if normalized == "eheat" else normalized


def _normalize_fan(value: Any) -> str | None:
    """Normalize the live-confirmed 8920W circulation shorthand."""
    normalized = _normalize_enum(value, _FAN_BY_ID)
    return "circulate" if normalized == "circ" else normalized


def _zone_mapping(record: DeviceRecord, zone: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Return key, settings, and status for an explicit zone."""
    settings_key = thermostat_status_key_for_zone(zone)
    settings = record.effective_device_settings.get(settings_key)
    status = record.status_payloads.get(settings_key)
    return (
        settings_key,
        settings if isinstance(settings, dict) else {},
        status if isinstance(status, dict) else {},
    )


def _authoritative_zone_settings(record: DeviceRecord, zone: str) -> dict[str, Any]:
    """Return confirmed settings for a zone without optimistic overlays."""
    settings = record.device_settings.get(thermostat_status_key_for_zone(zone))
    return settings if isinstance(settings, dict) else {}


def _effective_zone_settings(record: DeviceRecord, zone: str) -> dict[str, Any]:
    """Return the latest confirmed or locally pending settings for a zone."""
    settings = record.effective_device_settings.get(
        thermostat_status_key_for_zone(zone)
    )
    return settings if isinstance(settings, dict) else {}


def _has_confirmed_setpoint_contract(
    record: DeviceRecord,
    zones: tuple[str, ...],
) -> bool:
    """Return whether every exposed zone has a confirmed setpoint contract."""
    if _setpoint_grid_unit(record, zones) is None:
        return False
    for zone in zones:
        settings = _authoritative_zone_settings(record, zone)
        _, _, status = _zone_mapping(record, zone)
        if (
            _native_temperature_unit(record, settings, status)
            != _CONFIRMED_8920W_NATIVE_TEMPERATURE_UNIT
            or "heat" not in settings
            or "cool" not in settings
            or coerce_float(settings["heat"]) is None
            or coerce_float(settings["cool"]) is None
        ):
            return False
    return True


def _numeric_from(primary: dict[str, Any], fallback: dict[str, Any], *keys: str) -> float | None:
    """Return a numeric first-present value from two payloads."""
    return coerce_float(
        first_value(first_present(primary, *keys), first_present(fallback, *keys))
    )


def _normalized_status(value: Any) -> str | None:
    """Normalize a status string while preserving unknown values."""
    return normalize_string(value)


def _thermostat_model(record: DeviceRecord) -> str | None:
    """Return an exact protocol model identifier when present."""
    model = record.device_status.get("model")
    return model if isinstance(model, str) else None


def _native_temperature_unit(
    record: DeviceRecord,
    settings: dict[str, Any],
    status: dict[str, Any],
) -> str | None:
    """Return a native payload unit, never a display-preference fallback."""
    if _thermostat_model(record) in _NATIVE_CELSIUS_MODELS:
        return _CONFIRMED_8920W_NATIVE_TEMPERATURE_UNIT
    return explicit_temperature_unit(settings, status)


def _zone_display_scale(record: DeviceRecord, zone: str) -> str | None:
    """Return an explicit C/F ``scale`` from authoritative zone settings."""
    scale = _authoritative_zone_settings(record, zone).get("scale")
    if not isinstance(scale, str):
        return None
    unit = scale.strip().upper()
    return unit if unit in {"C", "F"} else None


def _display_temperature_unit(
    record: DeviceRecord,
    zones: tuple[str, ...] = (),
) -> str | None:
    """Return only the thermostat's explicit display preference.

    Device setup wins when it reports a unit. Some 8920W_GS devices omit it
    there and instead report ``scale`` ("F"/"C") in ``thermostatPZn``
    settings; accept that only when every zone agrees.
    """
    unit = explicit_temperature_unit(record.device_setup)
    if unit is not None or not zones:
        return unit
    scales = {_zone_display_scale(record, zone) for zone in zones}
    if len(scales) == 1:
        return scales.pop()
    return None


def _setpoint_grid_unit(record: DeviceRecord, zones: tuple[str, ...]) -> str | None:
    """Return the display unit that fixes the confirmed setpoint grid.

    The thermostat keeps setpoints on its display grid: whole °F for a
    Fahrenheit display and 0.5°C for a Celsius display. The grid therefore
    follows the explicit display preference, never the model. The 8920W
    contract is confirmed only for one zone and the 6003 contract per zone,
    each for either explicit display unit. A Celsius-display 8920W must also
    report its deadband.
    Without an explicit unit the grid is unknown and writes stay disabled.
    """
    model = _thermostat_model(record)
    unit = _display_temperature_unit(record, zones)
    if model in _8920W_CONTRACT_MODELS:
        if len(zones) != 1:
            return None
        # A Celsius display is untested on the 8476W (PR 27). On an 8920W its
        # gap is known only from the reported setting (issue 21). The Celsius
        # units seen so far report it through the zone ``scale``; a Celsius
        # setup unit beside a Fahrenheit ``scale`` has not been seen, and
        # which one the display follows is unknown.
        if unit == "C" and (
            model in _REPORTER_TESTED_8476W_MODELS
            or _reported_deadband(record) is None
            or _zone_display_scale(record, zones[0]) == "F"
        ):
            return None
        return unit
    if model in _CONFIRMED_6003_MODELS and zones:
        return unit
    return None


def _celsius_grid(value: float) -> float:
    """Return the nearest 0.5°C thermostat grid value."""
    return floor(value / _CELSIUS_DISPLAY_STEP_C + 0.5) * _CELSIUS_DISPLAY_STEP_C


def _celsius_grid_limits(limits: tuple[int, int]) -> tuple[float, float]:
    """Snap a captured Fahrenheit range inward to the 0.5°C grid."""
    step = _CELSIUS_DISPLAY_STEP_C
    return (
        ceil(_fahrenheit_to_celsius(limits[0]) / step) * step,
        floor(_fahrenheit_to_celsius(limits[1]) / step) * step,
    )


def _reported_deadband(record: DeviceRecord) -> float | None:
    """Return the installer deadband from device setup in Celsius degrees.

    The cloud reports it as a Celsius difference truncated to two decimals,
    so the 3°F default reads 1.66. A value outside the thermostat's 2 to 9°F
    setting range is treated as not reported.
    """
    thermostat = record.device_setup.get("thermostat")
    if not isinstance(thermostat, dict):
        return None
    deadband = coerce_float(thermostat.get("deadband"))
    if deadband is None or not (
        _DEADBAND_RANGE_F[0] <= _deadband_fahrenheit(deadband) <= _DEADBAND_RANGE_F[1]
    ):
        return None
    return deadband


def thermostat_setpoint_diagnostics(record: DeviceRecord) -> dict[str, Any]:
    """Describe what selects the setpoint grid and the heat/cool gap.

    Only unit enums and the deadband setting as whole °F (2 to 9) are returned
    as values. A deadband that is present but not usable shows as present
    with no setting, which is how a different wire format would be noticed.
    """
    zones = thermostat_zone_keys_for_record(record)
    thermostat = record.device_setup.get("thermostat")
    deadband = _reported_deadband(record)
    return {
        "setup_display_unit": explicit_temperature_unit(record.device_setup),
        "zone_scales": {zone: _zone_display_scale(record, zone) for zone in zones},
        "setpoint_grid_unit": _setpoint_grid_unit(record, zones),
        "has_deadband": isinstance(thermostat, dict) and "deadband" in thermostat,
        "deadband_fahrenheit": None if deadband is None else _deadband_fahrenheit(deadband),
    }


def _deadband_fahrenheit(deadband: float) -> int:
    """Return a reported deadband in whole °F, undoing the wire truncation."""
    return ceil(deadband * 9 / 5 - _TEMPERATURE_WIRE_RANGE_TOLERANCE_F)


def _deadband_gap(record: DeviceRecord, *, whole_fahrenheit: bool) -> float:
    """Return the smallest heat/cool gap on the display grid, in its unit.

    A Celsius display rounds the setting down to its 0.5°C grid: 3°F keeps
    1.5°C apart and 5°F keeps 2.5°C apart (issues 8, 9 and 21).
    """
    deadband = _reported_deadband(record)
    if deadband is None:
        return _DEFAULT_DEADBAND_F if whole_fahrenheit else _DEFAULT_DEADBAND_C
    if whole_fahrenheit:
        return _deadband_fahrenheit(deadband)
    step = _CELSIUS_DISPLAY_STEP_C
    return floor((deadband + _TEMPERATURE_CONFIRM_ABS_TOLERANCE_C) / step) * step


def _deadband_satisfied(
    heat: float, cool: float, *, whole_fahrenheit: bool, gap: float
) -> bool:
    """Return whether a native-C pair keeps ``gap``, given in the grid's unit.

    Whole-Fahrenheit pairs are compared on that grid because the thermostat
    stores them as truncated two-decimal Celsius. Other pairs are compared as
    raw Celsius. With the gap rounded down to 0.5°C, that raw test also
    separates whole-Fahrenheit pairs correctly across the 2 to 9°F range.
    """
    if whole_fahrenheit:
        return _fahrenheit_grid(cool) - _fahrenheit_grid(heat) >= gap
    return cool - heat >= gap - _TEMPERATURE_CONFIRM_ABS_TOLERANCE_C


def _same_grid_value(requested: float, current: float, *, whole_fahrenheit: bool) -> bool:
    """Compare a request with the current value on the display grid.

    A Fahrenheit-display thermostat stores Celsius truncated to two decimals
    (75°F reads back as 23.88 although 23.89 was written), so values are
    compared on the whole-Fahrenheit grid rather than as raw Celsius.
    """
    if whole_fahrenheit:
        return _fahrenheit_grid(requested) == _fahrenheit_grid(current)
    return _celsius_grid(requested) == _celsius_grid(current)


def _fahrenheit_to_celsius(value: float) -> float:
    """Convert a Fahrenheit contract value to native Celsius."""
    return (value - 32) * 5 / 9


def _celsius_to_fahrenheit(value: float) -> float:
    """Convert a native Celsius value to the display contract."""
    return value * 9 / 5 + 32


def _fahrenheit_grid(value: float) -> int:
    """Return the nearest whole-Fahrenheit thermostat grid value."""
    return floor(_celsius_to_fahrenheit(value) + 0.5)


def _wire_celsius_from_fahrenheit(value: int) -> float:
    """Encode a whole-Fahrenheit setpoint using the observed wire precision."""
    return round(_fahrenheit_to_celsius(value), _TEMPERATURE_WIRE_DECIMALS)


def _derive_operating_state(
    *,
    raw_mode: str | None,
    equipment_status: str | None,
    heating_status: str | None,
    cooling_status: str | None,
    fan_on: bool | None,
) -> str | None:
    """Derive one conservative state from observed aggregate and split fields."""
    state: str | None
    if raw_mode == "off":
        state = "off"
    elif heating_status in _ACTIVE_HEATING_STATUSES:
        state = "heating"
    elif cooling_status in _ACTIVE_COOLING_STATUSES:
        state = "cooling"
    elif fan_on is True:
        state = "fan"
    else:
        statuses = tuple(
            status for status in (heating_status, cooling_status) if status is not None
        )
        if (
            statuses
            and all(status in _INACTIVE_OPERATING_STATUSES for status in statuses)
            and fan_on is False
        ):
            state = "idle"
        elif equipment_status is not None:
            state = _OPERATING_STATE_BY_EQUIPMENT_STATUS.get(equipment_status)
        else:
            state = None
    return state


def _explicit_equipment_installation(
    record: DeviceRecord,
    payload_keys: tuple[str, ...],
    status_key: str,
) -> bool | None:
    """Return explicit IAQ installation state from setup/settings/status."""
    values = [
        record.device_setup.get(key)
        for key in payload_keys
        if key in record.device_setup
    ]
    values.extend(
        record.effective_device_settings.get(key)
        for key in payload_keys
        if key in record.effective_device_settings
    )
    installation = explicit_installation(*values)
    if installation is not None:
        return installation
    return True if status_key in record.status_payloads else None


class ThermostatProfile:
    """Recognition, normalization, capabilities, and commands for thermostats."""

    key = "thermostat"

    def unsupported_reason(self, record: DeviceRecord) -> str | None:
        """Return why a record cannot yet be represented as a thermostat."""
        if not record_has_thermostat_hint(record):
            return "unsupported_equipment_type"
        if not thermostat_zone_keys_for_record(record):
            return "awaiting_device_settings"
        return None

    def matches(self, record: DeviceRecord) -> bool:
        """Return whether the thermostat has at least one explicit zone."""
        return self.unsupported_reason(record) is None

    def status_requests(self, record: DeviceRecord) -> tuple[ProfileStatusRequest, ...]:
        """Plan explicit zone and installed IAQ endpoints."""
        requests = [
            ProfileStatusRequest(
                thermostat_status_key_for_zone(zone),
                f"thermostat/{zone}",
            )
            for zone in thermostat_zone_keys_for_record(record, include_hierarchy=True)
        ]
        requests.extend(
            ProfileStatusRequest(status_key, endpoint)
            for status_key, endpoint in self._installed_iaq_status_requests(record)
        )
        return tuple(requests)

    def has_required_status(self, record: DeviceRecord) -> bool:
        """Return whether all explicit zones and installed equipment have status."""
        zones = thermostat_zone_keys_for_record(record, include_hierarchy=True)
        return bool(zones) and all(
            thermostat_status_key_for_zone(zone) in record.status_payloads for zone in zones
        ) and all(
            status_key in record.status_payloads
            for status_key, _ in self._installed_iaq_status_requests(record)
        )

    def normalize(self, record: DeviceRecord) -> NormalizedThermostatState:
        """Normalize released and community-confirmed thermostat fields."""
        zones = {
            zone: self._normalize_zone(record, zone)
            for zone in thermostat_zone_keys_for_record(record)
        }
        native_units = {
            zone.temperature_unit for zone in zones.values() if zone.temperature_unit is not None
        }
        iaq = self._normalize_iaq(record)
        return NormalizedThermostatState(
            zones=zones,
            iaq=iaq,
            attached_humidifier=self._normalize_attached_humidifier(record, zones),
            attached_dehumidifier=self._normalize_attached_dehumidifier(
                record, zones, iaq.get("dehumidifier")
            ),
            temperature_unit=(native_units.pop() if len(native_units) == 1 else None),
            air_temperatures=_normalize_air_temperatures(record, tuple(zones)),
        )

    def _normalize_zone(
        self,
        record: DeviceRecord,
        zone: str,
    ) -> NormalizedThermostatZoneState:
        """Normalize one explicit thermostat zone."""
        settings_key, settings, status = _zone_mapping(record, zone)
        current_temperature = select_sensor_reading(status.get("tempSensors"))
        if current_temperature is None:
            current_temperature = _numeric_from(
                status, settings, "currentTemperature", "CurrentTemperature"
            )
        current_humidity = select_sensor_reading(status.get("humSensors"))
        if current_humidity is None:
            current_humidity = _numeric_from(
                status, settings, "currentHumidity", "CurrentHumidity"
            )
        service = first_nested(
            status,
            ("hvacService", "remaining"),
            ("service", "remaining"),
        )
        raw_mode = _normalize_mode(
            first_value(
                first_present(settings, "mode", "ModeId"),
                first_present(status, "mode", "ModeId"),
            )
        )
        raw_fan = _normalize_fan(
            first_value(
                first_present(settings, "fan", "FanId"),
                first_present(status, "fan", "FanId"),
            )
        )
        equipment_status = _normalized_status(first_present(status, "equipmentStatus"))
        heating_status = _normalized_status(first_present(status, "heatingStatus"))
        cooling_status = _normalized_status(first_present(status, "coolingStatus"))
        fan_on = coerce_bool(first_present(status, "isFanOn"))
        return NormalizedThermostatZoneState(
            zone_key=zone,
            settings_key=settings_key,
            temperature_unit=_native_temperature_unit(record, settings, status),
            raw_mode=raw_mode,
            raw_fan=raw_fan,
            raw_hold_type=_normalize_enum(
                first_value(
                    first_present(settings, "holdType", "HoldType"),
                    first_present(status, "holdType", "HoldType"),
                ),
                _HOLD_BY_ID,
            ),
            current_temperature=current_temperature,
            current_humidity=current_humidity,
            heat_setpoint=_numeric_from(
                settings, status, "heatSetpoint", "HeatSetpoint", "heat"
            ),
            cool_setpoint=_numeric_from(
                settings, status, "coolSetpoint", "CoolSetpoint", "cool"
            ),
            equipment_status=equipment_status,
            heating_status=heating_status,
            cooling_status=cooling_status,
            fan_on=fan_on,
            operating_state=_derive_operating_state(
                raw_mode=raw_mode,
                equipment_status=equipment_status,
                heating_status=heating_status,
                cooling_status=cooling_status,
                fan_on=fan_on,
            ),
            hvac_service_remaining=coerce_int(
                first_value(
                    first_present(status, "hvacServiceRemaining"),
                    service,
                )
            ),
            outdoor_temperature=_numeric_from(
                status, settings, "outdoorTemperature", "OutdoorTemperature"
            ),
            outdoor_humidity=_numeric_from(
                status, settings, "outdoorHumidity", "OutdoorHumidity"
            ),
        )

    def capabilities(self, record: DeviceRecord) -> DeviceCapabilities:
        """Return stable zone/entity and evidence-gated command capabilities."""
        zones = thermostat_zone_keys_for_record(record)
        normalized = self.normalize(record)
        dynamic = []
        for zone in zones:
            dynamic.extend(_zone_dynamic_sensor_keys(record, zone))
        dynamic.extend(normalized.air_temperatures)
        dynamic.extend(_iaq_dynamic_sensor_keys(record, normalized))

        attached = normalized.attached_humidifier
        attached_sensors, binary = _attached_humidifier_entity_keys(record, attached)
        dynamic.extend(attached_sensors)
        entities = ProfileEntitySet(
            climate_keys=tuple(f"thermostat_{zone.lower()}" for zone in zones),
            switch_keys=tuple(
                f"thermostat_{zone.lower()}_emergency_heat"
                for zone in zones
                if record.hierarchy.access == "manage"
                and _emergency_heat_writable(record, zone)
            ),
            humidifier_keys=(
                (("attached_humidifier",) if attached is not None else ())
                + (
                    ("attached_dehumidifier",)
                    if self._attached_dehumidifier_controllable(record, normalized)
                    else ()
                )
            ),
            dynamic_sensor_keys=tuple(dynamic),
            binary_sensor_keys=tuple(binary),
        )
        command_types = (
            CommandType.THERMOSTAT_MODE,
            CommandType.THERMOSTAT_SETPOINTS,
            CommandType.THERMOSTAT_FAN,
            CommandType.THERMOSTAT_HOLD,
            CommandType.ATTACHED_HUMIDIFIER_POWER,
            CommandType.ATTACHED_HUMIDIFIER_TARGET,
        )
        commands = {
            command_type: self._command_capability(
                record, command_type, zones, attached
            )
            for command_type in command_types
        }
        for command_type in (
            CommandType.ATTACHED_DEHUMIDIFIER_POWER,
            CommandType.ATTACHED_DEHUMIDIFIER_TARGET,
        ):
            commands[command_type] = self._attached_dehumidifier_capability(
                record, command_type, normalized.attached_dehumidifier
            )
        optional_equipment = tuple(
            kind
            for kind, (status_key, _, payload_keys) in THERMOSTAT_IAQ_EQUIPMENT.items()
            if _explicit_equipment_installation(record, payload_keys, status_key) is True
        )
        return DeviceCapabilities(
            profile_key=self.key,
            state_family="thermostat",
            entities=entities,
            commands=commands,
            optional_equipment=optional_equipment,
        )

    def entity_descriptions(self, record: DeviceRecord) -> ProfileEntitySet:
        """Return stable entity keys."""
        return self.capabilities(record).entities

    def _command_capability(
        self,
        record: DeviceRecord,
        command_type: CommandType,
        zones: tuple[str, ...],
        attached: NormalizedAttachedHumidifierState | None,
    ) -> CommandCapability:
        """Build one access- and evidence-aware command capability."""
        access_reason = (
            None if record.hierarchy.access == "manage" else "account_access_read_only"
        )
        model_confirmed = _thermostat_model(record) in _CONFIRMED_THERMOSTAT_MODELS
        available = False
        reason = "command_contract_unavailable"
        allowed: tuple[str, ...] = ()
        minimum: float | None = None
        maximum: float | None = None
        step: float | None = None
        unit: str | None = None
        display_unit: str | None = None
        evidence = EvidenceLevel.LIVE_CONFIRMED
        if command_type is CommandType.THERMOSTAT_MODE:
            available = model_confirmed and any(
                any(key in _zone_mapping(record, zone)[1] for key in ("mode", "ModeId"))
                for zone in zones
            )
            allowed = _CONFIRMED_8920W_MODES if available else ()
            if available and any(
                _emergency_heat_writable(record, zone) for zone in zones
            ):
                allowed += (_CONFIRMED_8920W_EMERGENCY_HEAT_MODE,)
        elif command_type is CommandType.THERMOSTAT_FAN:
            available = model_confirmed and any(
                any(key in _zone_mapping(record, zone)[1] for key in ("fan", "FanId"))
                for zone in zones
            )
            allowed = _CONFIRMED_8920W_FANS if available else ()
        elif command_type is CommandType.THERMOSTAT_HOLD:
            available = (
                model_confirmed
                and _thermostat_model(record) not in _REPORTER_TESTED_8476W_MODELS
                and any(
                    any(
                        key in _zone_mapping(record, zone)[1]
                        for key in ("holdType", "HoldType")
                    )
                    for zone in zones
                )
            )
            allowed = _CONFIRMED_8920W_HOLDS if available else ()
        elif command_type is CommandType.THERMOSTAT_SETPOINTS:
            available = _has_confirmed_setpoint_contract(record, zones)
            reason = "temperature_patch_contract_unconfirmed"
            evidence = EvidenceLevel.CAPTURED
            display_unit = _display_temperature_unit(record, zones)
            if available and display_unit == "C":
                minimum = _celsius_grid_limits(_CONFIRMED_8920W_HEAT_RANGE_F)[0]
                maximum = _celsius_grid_limits(_CONFIRMED_8920W_COOL_RANGE_F)[1]
                step = _CELSIUS_DISPLAY_STEP_C
                unit = _CONFIRMED_8920W_NATIVE_TEMPERATURE_UNIT
            elif available:
                minimum = _fahrenheit_to_celsius(_CONFIRMED_8920W_HEAT_RANGE_F[0])
                maximum = _fahrenheit_to_celsius(_CONFIRMED_8920W_COOL_RANGE_F[1])
                step = _CONFIRMED_8920W_STEP_C
                unit = _CONFIRMED_8920W_NATIVE_TEMPERATURE_UNIT
        elif command_type is CommandType.ATTACHED_HUMIDIFIER_POWER:
            settings = record.effective_device_settings.get("humidifier")
            available = (
                attached is not None
                and isinstance(settings, dict)
                and settings.get("mode") in {"on", "off"}
            )
        elif command_type is CommandType.ATTACHED_HUMIDIFIER_TARGET:
            settings = record.effective_device_settings.get("humidifier")
            available = (
                attached is not None
                and isinstance(settings, dict)
                and "humiditySetpoint" in settings
            )
            # Issue 8 live-confirmed that the cloud rejects values above 50.
            # The 10% minimum is the official app's own limit from the same
            # report; cloud behavior below it is untested, so it is not sent.
            minimum = 10
            maximum = 50
            unit = "%RH"
        return CommandCapability(
            type=command_type,
            evidence=evidence,
            writable=available and access_reason is None,
            unavailable_reason=access_reason or (None if available else reason),
            minimum=minimum,
            maximum=maximum,
            step=step,
            unit=unit,
            display_unit=display_unit,
            allowed_values=allowed,
        )

    def _attached_dehumidifier_controllable(
        self,
        record: DeviceRecord,
        normalized: NormalizedThermostatState,
    ) -> bool:
        """Return whether the attached dehumidifier entity should exist.

        The entity is offered only for the whole captured contract: an exact
        8920W model, an on/off mode, a reported target, and reported target
        limits. Without the limits no target write is allowed, and an entity
        showing a target it cannot change would mislead.
        """
        state = normalized.attached_dehumidifier
        return (
            state is not None
            and _thermostat_model(record) in _CONFIRMED_8920W_MODELS
            and state.mode in {"on", "off"}
            and state.target_reported
            and state.min_target is not None
            and state.max_target is not None
        )

    def _attached_dehumidifier_capability(
        self,
        record: DeviceRecord,
        command_type: CommandType,
        state: NormalizedAttachedDehumidifierState | None,
    ) -> CommandCapability:
        """Gate attached-dehumidifier writes on the captured 8920W_GS contract.

        Captured from the official iOS app (2.31.39) against an 8920W_GS
        (firmware 3.04.5), each answered 200 and reflected on the thermostat:
        PATCH /{deviceId}/settings {"dehumidifier": {"humiditySetpoint": 55}}
        PATCH /{deviceId}/settings {"dehumidifier": {"mode": "off"}} / "on".
        """
        access_reason = (
            None if record.hierarchy.access == "manage" else "account_access_read_only"
        )
        settings = record.effective_device_settings.get("dehumidifier")
        settings = settings if isinstance(settings, dict) else {}
        model_confirmed = _thermostat_model(record) in _CONFIRMED_8920W_MODELS
        minimum: float | None = None
        maximum: float | None = None
        unit: str | None = None
        if command_type is CommandType.ATTACHED_DEHUMIDIFIER_POWER:
            available = (
                model_confirmed
                and state is not None
                and settings.get("mode") in {"on", "off"}
            )
        else:
            available = (
                model_confirmed
                and state is not None
                and "humiditySetpoint" in settings
                and state.min_target is not None
                and state.max_target is not None
            )
            if available and state is not None:
                minimum = state.min_target
                maximum = state.max_target
                unit = "%RH"
        return CommandCapability(
            type=command_type,
            evidence=EvidenceLevel.CAPTURED,
            writable=available and access_reason is None,
            unavailable_reason=access_reason
            or (None if available else "command_contract_unavailable"),
            minimum=minimum,
            maximum=maximum,
            step=1 if minimum is not None else None,
            unit=unit,
        )

    def encode_command(
        self,
        record: DeviceRecord,
        command: DeviceCommand,
    ) -> EncodedCommand:
        """Validate and encode a thermostat-family command."""
        capability = self.capabilities(record).commands.get(command.type)
        if capability is None or not capability.writable:
            if record.hierarchy.access != "manage":
                raise CommandAccessError("manage access is required")
            raise CommandNotSupportedError(
                capability.unavailable_reason if capability else "unsupported command"
            )
        payload: dict[str, Any]
        encoded_command = command
        if isinstance(command, SetAttachedDehumidifierPower):
            payload = {"dehumidifier": {"mode": "on" if command.enabled else "off"}}
        elif isinstance(command, SetAttachedDehumidifierTarget):
            self._validate_numeric(command.humidity, capability)
            if int(command.humidity) != command.humidity:
                raise CommandValidationError("humidity target must be a whole percent")
            dehumidifier_settings = record.effective_device_settings.get("dehumidifier")
            if (
                not isinstance(dehumidifier_settings, dict)
                or dehumidifier_settings.get("mode") != "on"
            ):
                # The thermostat holds no target while off and starts from its
                # minimum when turned on (issue 23). A target write in that
                # state is untested, so none is sent.
                raise CommandValidationError(
                    "the dehumidifier is off; turn it on before setting a target"
                )
            encoded_command = SetAttachedDehumidifierTarget(humidity=int(command.humidity))
            payload = {"dehumidifier": {"humiditySetpoint": int(command.humidity)}}
        elif isinstance(command, SetAttachedHumidifierPower):
            payload = {"humidifier": {"mode": "on" if command.enabled else "off"}}
        elif isinstance(command, SetAttachedHumidifierTarget):
            self._validate_numeric(command.humidity, capability)
            payload = {"humidifier": {"humiditySetpoint": command.humidity}}
        elif isinstance(
            command,
            (
                SetThermostatMode,
                SetThermostatSetpoints,
                SetThermostatFan,
                SetThermostatHold,
            ),
        ):
            zone_payload = self._encode_zone_command(record, command, capability)
            payload = {
                thermostat_status_key_for_zone(command.zone): zone_payload
            }
            if isinstance(command, SetThermostatSetpoints):
                encoded_command = SetThermostatSetpoints(
                    zone=command.zone,
                    heat=zone_payload["heat"],
                    cool=zone_payload["cool"],
                )
        else:
            raise CommandNotSupportedError("command belongs to another profile")
        return EncodedCommand(payload=payload, command=encoded_command)

    def _encode_zone_command(
        self,
        record: DeviceRecord,
        command: SetThermostatMode
        | SetThermostatSetpoints
        | SetThermostatFan
        | SetThermostatHold,
        capability: CommandCapability,
    ) -> dict[str, Any]:
        """Encode one validated zone command in the observed key style."""
        if command.zone not in thermostat_zone_keys_for_record(record):
            raise CommandNotSupportedError("unknown thermostat zone")
        _, settings, _ = _zone_mapping(record, command.zone)
        if isinstance(command, SetThermostatMode):
            if command.mode == _CONFIRMED_8920W_EMERGENCY_HEAT_MODE and not (
                _emergency_heat_writable(record, command.zone)
            ):
                raise CommandNotSupportedError("emergency heat is not confirmed for this zone")
            if command.mode == "auto" and _thermostat_model(record) in _CONFIRMED_6003_MODELS:
                self._require_auto_ready_pair(record, settings)
            return self._encode_enum_setting(
                settings,
                value=command.mode,
                allowed_values=capability.allowed_values,
                codec=_MODE_CODEC,
            )
        if isinstance(command, SetThermostatFan):
            return self._encode_enum_setting(
                settings,
                value=command.mode,
                allowed_values=capability.allowed_values,
                codec=_FAN_CODEC,
            )
        if isinstance(command, SetThermostatHold):
            return self._encode_enum_setting(
                settings,
                value=command.hold,
                allowed_values=capability.allowed_values,
                codec=_HOLD_CODEC,
            )
        if isinstance(command, SetThermostatSetpoints):
            return self._encode_setpoint_pair(record, command)
        raise CommandNotSupportedError("unsupported thermostat command")

    @staticmethod
    def _encode_setpoint_pair(
        record: DeviceRecord,
        command: SetThermostatSetpoints,
    ) -> dict[str, Any]:
        """Encode one safe atomic heat/cool pair on the confirmed display grid."""
        grid_unit = _setpoint_grid_unit(record, thermostat_zone_keys_for_record(record))
        if grid_unit is None:
            raise CommandNotSupportedError("temperature_patch_contract_unconfirmed")
        settings = _effective_zone_settings(record, command.zone)
        current_heat = coerce_float(settings.get("heat"))
        current_cool = coerce_float(settings.get("cool"))
        if current_heat is None or current_cool is None:
            raise CommandNotSupportedError("authoritative heat/cool setpoints are unavailable")
        if command.heat is None and command.cool is None:
            raise CommandValidationError("at least one thermostat setpoint is required")

        heat = (
            round(current_heat, _TEMPERATURE_WIRE_DECIMALS)
            if command.heat is None
            else ThermostatProfile._requested_setpoint(
                command.heat,
                limits=_CONFIRMED_8920W_HEAT_RANGE_F,
                label="heat",
                grid_unit=grid_unit,
            )
        )
        cool = (
            round(current_cool, _TEMPERATURE_WIRE_DECIMALS)
            if command.cool is None
            else ThermostatProfile._requested_setpoint(
                command.cool,
                limits=_CONFIRMED_8920W_COOL_RANGE_F,
                label="cool",
                grid_unit=grid_unit,
            )
        )
        ThermostatProfile._validate_setpoint_range(
            heat,
            limits=_CONFIRMED_8920W_HEAT_RANGE_F,
            label="heat",
        )
        ThermostatProfile._validate_setpoint_range(
            cool,
            limits=_CONFIRMED_8920W_COOL_RANGE_F,
            label="cool",
        )
        # The 8920W rejects a narrow pair in every captured mode. A 6003 keeps
        # the inactive setpoint as-is in heat or cool mode, so its deadband
        # applies only while the zone is in auto.
        deadband_applies = (
            _thermostat_model(record) in _8920W_CONTRACT_MODELS
            or _normalize_enum(first_present(settings, "mode", "ModeId"), _MODE_BY_ID) == "auto"
        )
        whole_fahrenheit = grid_unit == "F"
        gap = _deadband_gap(record, whole_fahrenheit=whole_fahrenheit)
        if deadband_applies and not _deadband_satisfied(
            heat,
            cool,
            whole_fahrenheit=whole_fahrenheit,
            gap=gap,
        ):
            heat, cool = ThermostatProfile._keep_deadband(
                heat,
                cool,
                heat_changed=not _same_grid_value(
                    heat, current_heat, whole_fahrenheit=whole_fahrenheit
                ),
                cool_changed=not _same_grid_value(
                    cool, current_cool, whole_fahrenheit=whole_fahrenheit
                ),
                whole_fahrenheit=whole_fahrenheit,
                gap=gap,
            )
        return {"heat": heat, "cool": cool}

    @staticmethod
    def _keep_deadband(
        heat: float,
        cool: float,
        *,
        heat_changed: bool,
        cool_changed: bool,
        whole_fahrenheit: bool,
        gap: float,
    ) -> tuple[float, float]:
        """Move the unchanged setpoint away so the pair keeps the deadband.

        This matches the thermostat's own behavior and the issue 8 capture:
        raising heat into the deadband pushes cool up, and lowering cool
        pushes heat down. A request that changes both sides into the
        deadband, or that would push the other side past its range, is
        rejected instead.
        """
        label = f"{gap}°F" if whole_fahrenheit else f"{gap}°C"
        if heat_changed == cool_changed:
            raise CommandValidationError(
                f"heat and cool setpoints must be separated by at least {label}"
            )
        if whole_fahrenheit:
            if heat_changed:
                cool = _wire_celsius_from_fahrenheit(
                    _fahrenheit_grid(heat) + int(gap)
                )
            else:
                heat = _wire_celsius_from_fahrenheit(
                    _fahrenheit_grid(cool) - int(gap)
                )
        elif heat_changed:
            cool = heat + gap
        else:
            heat = cool - gap
        try:
            ThermostatProfile._validate_setpoint_range(
                heat, limits=_CONFIRMED_8920W_HEAT_RANGE_F, label="heat"
            )
            ThermostatProfile._validate_setpoint_range(
                cool, limits=_CONFIRMED_8920W_COOL_RANGE_F, label="cool"
            )
        except CommandValidationError as err:
            raise CommandValidationError(
                f"keeping the {label} deadband would move the other setpoint out of range: {err}"
            ) from err
        return heat, cool

    @staticmethod
    def _require_auto_ready_pair(record: DeviceRecord, settings: dict[str, Any]) -> None:
        """Refuse a 6003 auto request while its stored pair is missing or crossed."""
        heat = coerce_float(settings.get("heat"))
        cool = coerce_float(settings.get("cool"))
        if heat is None or cool is None:
            raise CommandNotSupportedError("auto mode requires confirmed setpoints")
        # Raw Celsius comparison holds on either grid and needs no display unit.
        if not _deadband_satisfied(
            heat,
            cool,
            whole_fahrenheit=False,
            gap=_deadband_gap(record, whole_fahrenheit=False),
        ):
            raise CommandValidationError("auto mode requires a valid heat/cool deadband")

    @staticmethod
    def _requested_setpoint(
        value: float,
        *,
        limits: tuple[int, int],
        label: str,
        grid_unit: str,
    ) -> float:
        """Resolve one native-C request to the thermostat's display grid."""
        number = coerce_float(value)
        if number is None:
            raise CommandValidationError(f"{label} setpoint must be finite")
        ThermostatProfile._validate_setpoint_range(number, limits=limits, label=label)
        if grid_unit == "F":
            return _wire_celsius_from_fahrenheit(_fahrenheit_grid(number))
        minimum, maximum = _celsius_grid_limits(limits)
        return min(max(_celsius_grid(number), minimum), maximum)

    @staticmethod
    def _validate_setpoint_range(
        value: float,
        *,
        limits: tuple[int, int],
        label: str,
    ) -> None:
        """Validate one native-C value against a captured Fahrenheit range."""
        fahrenheit = _celsius_to_fahrenheit(value)
        if fahrenheit < limits[0] - _TEMPERATURE_WIRE_RANGE_TOLERANCE_F:
            raise CommandValidationError(
                f"{label} setpoint is below the supported {limits[0]}°F minimum"
            )
        if fahrenheit > limits[1] + _TEMPERATURE_WIRE_RANGE_TOLERANCE_F:
            raise CommandValidationError(
                f"{label} setpoint is above the supported {limits[1]}°F maximum"
            )

    @staticmethod
    def _encode_enum_setting(
        settings: dict[str, Any],
        *,
        value: str,
        allowed_values: tuple[str, ...],
        codec: _EnumSettingCodec,
    ) -> dict[str, Any]:
        """Encode one confirmed enum using the device's observed key style."""
        if value not in allowed_values:
            raise CommandValidationError(f"unsupported {codec.label}")
        if codec.string_key in settings:
            return {codec.string_key: codec.string_values.get(value, value)}
        if codec.numeric_key in settings:
            return {codec.numeric_key: codec.numeric_values[value]}
        raise CommandNotSupportedError(f"zone {codec.label} contract is unavailable")

    def command_confirmed(
        self,
        record: DeviceRecord,
        command: DeviceCommand,
    ) -> bool:
        """Compare normalized confirmed state with numeric tolerance."""
        normalized = self.normalize(replace(record, pending_device_settings={}))
        confirmed = False
        if isinstance(command, SetAttachedDehumidifierPower):
            dstate = normalized.attached_dehumidifier
            confirmed = dstate is not None and dstate.mode == (
                "on" if command.enabled else "off"
            )
        elif isinstance(command, SetAttachedDehumidifierTarget):
            dstate = normalized.attached_dehumidifier
            confirmed = (
                dstate is not None and dstate.target_humidity == command.humidity
            )
        elif isinstance(command, SetAttachedHumidifierPower):
            state = normalized.attached_humidifier
            confirmed = state is not None and state.mode == (
                "on" if command.enabled else "off"
            )
        elif isinstance(command, SetAttachedHumidifierTarget):
            state = normalized.attached_humidifier
            confirmed = state is not None and state.target_humidity == command.humidity
        elif isinstance(
            command,
            (
                SetThermostatMode,
                SetThermostatSetpoints,
                SetThermostatFan,
                SetThermostatHold,
            ),
        ):
            zone = normalized.zones.get(command.zone)
            if zone is not None:
                if isinstance(command, SetThermostatMode):
                    confirmed = zone.raw_mode == command.mode
                elif isinstance(command, SetThermostatSetpoints):
                    confirmed = (
                        command.heat is not None
                        and command.cool is not None
                        and zone.heat_setpoint is not None
                        and zone.cool_setpoint is not None
                        and isclose(
                            zone.heat_setpoint,
                            command.heat,
                            rel_tol=0,
                            abs_tol=_TEMPERATURE_CONFIRM_ABS_TOLERANCE_C,
                        )
                        and isclose(
                            zone.cool_setpoint,
                            command.cool,
                            rel_tol=0,
                            abs_tol=_TEMPERATURE_CONFIRM_ABS_TOLERANCE_C,
                        )
                    )
                elif isinstance(command, SetThermostatFan):
                    confirmed = zone.raw_fan == command.mode
                elif isinstance(command, SetThermostatHold):
                    confirmed = zone.raw_hold_type == command.hold
        return confirmed

    def mismatch_is_rejection(
        self, command: DeviceCommand, *, record: DeviceRecord | None = None
    ) -> bool:
        """Use the captured settings echo only for the 8920W setpoint contract.

        A 6003 can echo an accepted change a few seconds late, so its
        mismatches stay inconclusive rather than rejecting the write.
        """
        return isinstance(command, SetThermostatSetpoints) and not (
            record is not None and _thermostat_model(record) in _CONFIRMED_6003_MODELS
        )

    def _installed_iaq_status_requests(
        self,
        record: DeviceRecord,
    ) -> tuple[tuple[str, str], ...]:
        """Return endpoints only for explicitly installed equipment."""
        return tuple(
            (status_key, endpoint)
            for _, (status_key, endpoint, payload_keys) in THERMOSTAT_IAQ_EQUIPMENT.items()
            if _explicit_equipment_installation(record, payload_keys, status_key) is True
        )

    def _normalize_iaq(
        self,
        record: DeviceRecord,
    ) -> dict[str, NormalizedThermostatIAQState]:
        """Normalize observed attached IAQ status payloads."""
        normalized: dict[str, NormalizedThermostatIAQState] = {}
        for kind, (status_key, _, _) in THERMOSTAT_IAQ_EQUIPMENT.items():
            payload = record.status_payloads.get(status_key)
            if not isinstance(payload, dict):
                continue
            # `service` is what an 8920W_GS reports for its dehumidifier and
            # air cleaner (issue 23).
            service = first_nested(
                payload,
                ("filterService", "remaining"),
                ("waterPanelService", "remaining"),
                ("service", "remaining"),
            )
            needs_service = first_nested(
                payload,
                ("filterService", "needsService"),
                ("waterPanelService", "needsService"),
                ("service", "needsService"),
            )
            normalized[kind] = NormalizedThermostatIAQState(
                kind=kind,
                status=_normalized_status(first_present(payload, "equipmentStatus")),
                service_remaining=coerce_int(
                    first_value(first_present(payload, "serviceRemaining"), service)
                ),
                needs_service=coerce_bool(
                    first_value(first_present(payload, "needsService"), needs_service)
                ),
            )
        return normalized

    def _normalize_attached_humidifier(
        self,
        record: DeviceRecord,
        zones: dict[str, NormalizedThermostatZoneState],
    ) -> NormalizedAttachedHumidifierState | None:
        """Normalize the global attached humidifier without assigning a zone."""
        status_key, _, payload_keys = THERMOSTAT_IAQ_EQUIPMENT["humidifier"]
        if _explicit_equipment_installation(record, payload_keys, status_key) is not True:
            return None
        settings = record.effective_device_settings.get("humidifier")
        settings = settings if isinstance(settings, dict) else {}
        status = record.status_payloads.get(status_key)
        status = status if isinstance(status, dict) else {}
        panel = status.get("waterPanelService")
        panel = panel if isinstance(panel, dict) else {}
        current_humidity = select_sensor_reading(status.get("humSensors"))
        if current_humidity is None:
            current_humidity = coerce_float(first_present(status, "currentHumidity"))
        if current_humidity is None and len(zones) == 1:
            current_humidity = next(iter(zones.values())).current_humidity
        return NormalizedAttachedHumidifierState(
            installed=True,
            mode=(
                normalize_string(settings.get("mode"))
                if "mode" in settings
                else None
            ),
            current_humidity=current_humidity,
            target_humidity=coerce_int(settings.get("humiditySetpoint")),
            equipment_status=_normalized_status(
                first_present(status, "equipmentStatus")
            ),
            water_panel_remaining=coerce_int(panel.get("remaining")),
            water_panel_needs_service=coerce_bool(panel.get("needsService")),
        )

    def _normalize_attached_dehumidifier(
        self,
        record: DeviceRecord,
        zones: dict[str, NormalizedThermostatZoneState],
        iaq: NormalizedThermostatIAQState | None,
    ) -> NormalizedAttachedDehumidifierState | None:
        """Normalize the global attached dehumidifier without assigning a zone.

        Equipment status and service values come from the same normalized IAQ
        state as the dehumidifier status sensors, so the entity and those
        sensors cannot disagree.
        """
        status_key, _, payload_keys = THERMOSTAT_IAQ_EQUIPMENT["dehumidifier"]
        if _explicit_equipment_installation(record, payload_keys, status_key) is not True:
            return None
        settings = record.effective_device_settings.get("dehumidifier")
        settings = settings if isinstance(settings, dict) else {}
        setup = record.device_setup.get("dehumidifier")
        setup = setup if isinstance(setup, dict) else {}
        limits = setup.get("setPointLimits")
        limits = limits if isinstance(limits, dict) else {}
        status = record.status_payloads.get(status_key)
        status = status if isinstance(status, dict) else {}
        current_humidity = select_sensor_reading(status.get("humSensors"))
        if current_humidity is None and len(zones) == 1:
            current_humidity = next(iter(zones.values())).current_humidity
        min_target = coerce_int(limits.get("minHumiditySetpoint"))
        max_target = coerce_int(limits.get("maxHumiditySetpoint"))
        if (
            min_target is None
            or max_target is None
            or not 0 < min_target < max_target <= 100
        ):
            min_target = max_target = None
        # While the mode is off the cloud reports a setpoint of 0 (issue 23).
        # A value outside the reported limits is not a target, so it is not
        # shown as one.
        target = coerce_int(settings.get("humiditySetpoint"))
        if (
            target is not None
            and min_target is not None
            and max_target is not None
            and not min_target <= target <= max_target
        ):
            target = None
        return NormalizedAttachedDehumidifierState(
            installed=True,
            mode=(
                normalize_string(settings.get("mode"))
                if "mode" in settings
                else None
            ),
            current_humidity=current_humidity,
            target_humidity=target,
            target_reported=coerce_int(settings.get("humiditySetpoint")) is not None,
            equipment_status=None if iaq is None else iaq.status,
            min_target=min_target,
            max_target=max_target,
            service_remaining=None if iaq is None else iaq.service_remaining,
            needs_service=None if iaq is None else iaq.needs_service,
        )

    @staticmethod
    def _validate_numeric(value: float, capability: CommandCapability) -> None:
        """Validate finite explicit numeric constraints."""
        number = coerce_float(value)
        if number is None:
            raise CommandValidationError("setpoint must be finite")
        if capability.minimum is not None and number < capability.minimum:
            raise CommandValidationError("setpoint is below the supported minimum")
        if capability.maximum is not None and number > capability.maximum:
            raise CommandValidationError("setpoint is above the supported maximum")
