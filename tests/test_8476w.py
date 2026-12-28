"""Regression tests for the 8476w thermostat using sanitized synthetic payloads."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from homeassistant.components.climate import ClimateEntityFeature, HVACMode
from homeassistant.const import ATTR_TEMPERATURE
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.aprilaire_cloud.climate import AprilaireThermostatClimateEntity
from custom_components.aprilaire_cloud.const import DOMAIN
from custom_components.aprilaire_cloud.coordinator import AprilaireCloudDataUpdateCoordinator
from custom_components.aprilaire_cloud.models import DeviceRecord
from custom_components.aprilaire_cloud.profiles import (
    CommandAccessError,
    CommandNotSupportedError,
    CommandType,
    CommandValidationError,
    DeviceCommand,
    NormalizedThermostatState,
    SetThermostatFan,
    SetThermostatHold,
    SetThermostatMode,
    SetThermostatSetpoints,
    get_profile,
)
from custom_components.aprilaire_cloud.profiles.thermostat import ThermostatProfile
from custom_components.aprilaire_cloud.sensor import AprilaireThermostatZoneSensor
from custom_components.aprilaire_cloud.state import (
    apply_device_message,
    apply_hierarchy,
    evaluate_device_support,
)

from .common import (
    PASSWORD,
    THERMOSTAT_DEVICE_ID,
    USERNAME,
    FakeClient,
    ThermostatFakeWebSocket,
    bootstrap_coordinator,
    build_device_status,
    build_thermostat_hierarchy,
    build_thermostat_settings,
    build_thermostat_setup,
    build_user,
)

WRITABLE_COMMANDS = (
    CommandType.THERMOSTAT_MODE,
    CommandType.THERMOSTAT_FAN,
    CommandType.THERMOSTAT_SETPOINTS,
)


def _celsius(fahrenheit: float) -> float:
    return (fahrenheit - 32) * 5 / 9


def _messages(model: str = "8476w", **settings: Any) -> list[dict[str, Any]]:
    """Build the observed payload shape; the Fahrenheit scale is display-only."""
    setup = build_thermostat_setup(
        humidifier_installed=False,
        dehumidifier_installed=False,
        freshair_installed=False,
        aircleaning_installed=False,
    )
    setup["thermostat"] = {}
    status = json.loads(
        (Path(__file__).with_name("fixtures") / "thermostat_8920w_zone_status.json").read_text()
    )
    status["tempSensors"][0]["reading"] = 23.88
    status["heatingStatus"] = "inactive"
    status["coolingStatus"] = "inactive"
    status["isFanOn"] = False
    return [
        build_device_status(THERMOSTAT_DEVICE_ID, model=model),
        setup,
        {
            "_type": "DeviceSettings",
            "deviceId": THERMOSTAT_DEVICE_ID,
            "asOf": "2026-03-24T00:00:01.000Z",
            "thermostatPZ1": {
                "mode": "heat",
                "fan": "auto",
                "heat": 23.33,
                "cool": 27.77,
                "scale": "F",
                # Synthetic nested hold object; the 8476w does not report holdType.
                "hold": {"type": "none"},
                **settings,
            },
        },
        status,
    ]


def _record(model: str = "8476w", **settings: Any) -> DeviceRecord:
    _, devices, _ = apply_hierarchy(build_thermostat_hierarchy(), {})
    record = devices[THERMOSTAT_DEVICE_ID]
    for message in _messages(model, **settings):
        record = evaluate_device_support(apply_device_message(record, message))
    assert record.supported
    assert record.profile_key == "thermostat"
    return record


async def _bootstrap_thermostat_coordinator(hass, monkeypatch):
    """Return a coordinator bootstrapped with thermostat data."""
    client = FakeClient()
    client._hierarchy = build_thermostat_hierarchy()
    client.device_settings = build_thermostat_settings()
    monkeypatch.setattr(
        "custom_components.aprilaire_cloud.coordinator.AprilaireLocationWebSocket",
        ThermostatFakeWebSocket,
    )

    entry = MockConfigEntry(
        domain=DOMAIN,
        title=USERNAME,
        unique_id=build_user()["userId"],
        data={"username": USERNAME, "password": PASSWORD},
    )
    entry.add_to_hass(hass)

    coordinator = AprilaireCloudDataUpdateCoordinator(hass, config_entry=entry, client=client)
    await bootstrap_coordinator(coordinator)
    return coordinator


def _profile() -> ThermostatProfile:
    profile = get_profile("thermostat")
    assert isinstance(profile, ThermostatProfile)
    return profile


def test_8476w_reports_native_celsius_with_fahrenheit_display() -> None:
    record = _record()
    normalized = cast(NormalizedThermostatState, _profile().normalize(record))
    zone = normalized.zones["PZ1"]

    assert normalized.temperature_unit == "C"
    assert zone.temperature_unit == "C"
    assert zone.current_temperature == 23.88
    assert zone.heat_setpoint == 23.33
    assert zone.cool_setpoint == 27.77
    assert zone.raw_mode == "heat"
    assert zone.raw_fan == "auto"
    assert zone.raw_hold_type is None


def test_8476w_enables_mode_fan_and_setpoint_capabilities() -> None:
    commands = _profile().capabilities(_record()).commands

    for command_type in WRITABLE_COMMANDS:
        assert commands[command_type].writable is True
        assert commands[command_type].unavailable_reason is None
    assert {"off", "heat", "cool", "auto"} <= set(
        commands[CommandType.THERMOSTAT_MODE].allowed_values
    )
    assert commands[CommandType.THERMOSTAT_FAN].allowed_values == ("auto", "on", "circulate")
    setpoints = commands[CommandType.THERMOSTAT_SETPOINTS]
    assert setpoints.unit == "C"
    assert setpoints.display_unit == "F"
    assert setpoints.step == pytest.approx(5 / 9)
    assert setpoints.minimum == pytest.approx(_celsius(40))
    assert setpoints.maximum == pytest.approx(_celsius(93))


@pytest.mark.parametrize("mode", ["off", "heat", "cool", "auto"])
def test_8476w_encodes_mode_writes(mode: str) -> None:
    record = _record()
    assert _profile().encode_command(record, SetThermostatMode(zone="PZ1", mode=mode)).payload == {
        "thermostatPZ1": {"mode": mode}
    }


@pytest.mark.parametrize(
    ("fan", "wire_value"),
    [("auto", "auto"), ("on", "on"), ("circulate", "circ")],
)
def test_8476w_encodes_fan_writes(fan: str, wire_value: str) -> None:
    assert _profile().encode_command(_record(), SetThermostatFan(zone="PZ1", mode=fan)).payload == {
        "thermostatPZ1": {"fan": wire_value}
    }


@pytest.mark.parametrize(
    ("mode", "heat", "cool", "expected"),
    [
        ("heat", 75, None, {"heat": 23.89, "cool": 27.77}),
        ("heat", 73, None, {"heat": 22.78, "cool": 27.77}),
        ("cool", None, 81, {"heat": 23.33, "cool": 27.22}),
        ("cool", None, 83, {"heat": 23.33, "cool": 28.33}),
        ("auto", 72, 80, {"heat": 22.22, "cool": 26.67}),
        ("auto", 40, 93, {"heat": 4.44, "cool": 33.89}),
    ],
)
def test_8476w_encodes_setpoints_as_celsius(
    mode: str,
    heat: float | None,
    cool: float | None,
    expected: dict[str, float],
) -> None:
    record = _record(mode=mode)
    before = deepcopy(record.device_settings)
    command = SetThermostatSetpoints(
        zone="PZ1",
        heat=None if heat is None else _celsius(heat),
        cool=None if cool is None else _celsius(cool),
    )

    encoded = _profile().encode_command(record, command)

    assert encoded.payload == {"thermostatPZ1": expected}
    assert encoded.command == SetThermostatSetpoints(zone="PZ1", **expected)
    assert record.device_settings == before


def test_8476w_confirms_truncated_celsius_setpoint_readback() -> None:
    profile = _profile()
    encoded = profile.encode_command(
        _record(), SetThermostatSetpoints(zone="PZ1", heat=_celsius(75))
    )
    assert not profile.command_confirmed(_record(), encoded.command)
    assert profile.command_confirmed(_record(heat=23.88), encoded.command)


@pytest.mark.parametrize(
    "command",
    [
        SetThermostatMode(zone="PZ1", mode="invented"),
        SetThermostatFan(zone="PZ1", mode="invented"),
        SetThermostatSetpoints(zone="PZ1", heat=_celsius(39)),
        SetThermostatSetpoints(zone="PZ1", heat=_celsius(91)),
        SetThermostatSetpoints(zone="PZ1", cool=_celsius(49)),
        SetThermostatSetpoints(zone="PZ1", cool=_celsius(94)),
        SetThermostatSetpoints(zone="PZ1", heat=float("nan")),
        SetThermostatSetpoints(zone="PZ1", heat=_celsius(75), cool=_celsius(76)),
    ],
)
def test_8476w_rejects_invalid_writes(command: DeviceCommand) -> None:
    with pytest.raises(CommandValidationError):
        _profile().encode_command(_record(mode="auto"), command)


@pytest.mark.parametrize(
    "hold_fields",
    [
        {},
        {"holdType": "permanent"},
        {"HoldType": 2},
        {"holdType": "none", "HoldType": 0},
    ],
    ids=["nested-hold", "holdType", "HoldType", "both-hold-keys"],
)
@pytest.mark.parametrize("hold", ["none", "temporary", "permanent", "vacation"])
def test_8476w_hold_writes_remain_disabled(hold_fields: dict[str, Any], hold: str) -> None:
    record = _record(**hold_fields)
    profile = _profile()
    commands = profile.capabilities(record).commands
    capability = commands[CommandType.THERMOSTAT_HOLD]

    assert capability.writable is False
    assert capability.allowed_values == ()
    assert capability.unavailable_reason == "command_contract_unavailable"
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetThermostatHold(zone="PZ1", hold=hold))
    for command_type in WRITABLE_COMMANDS:
        assert commands[command_type].writable is True


@pytest.mark.parametrize(
    ("hold_fields", "expected"),
    [
        ({"holdType": "none"}, {"holdType": "permanent"}),
        ({"HoldType": 0}, {"HoldType": 2}),
    ],
)
def test_8920w_hold_writes_remain_enabled(
    hold_fields: dict[str, Any], expected: dict[str, Any]
) -> None:
    """The same hold fields remain writable on the 8920W control model."""
    record = _record("8920W", **hold_fields)
    profile = _profile()

    assert profile.capabilities(record).commands[CommandType.THERMOSTAT_HOLD].writable is True
    assert profile.encode_command(
        record, SetThermostatHold(zone="PZ1", hold="permanent")
    ).payload == {"thermostatPZ1": expected}


@pytest.mark.parametrize(
    "command",
    [
        SetThermostatMode(zone="PZ1", mode="cool"),
        SetThermostatFan(zone="PZ1", mode="on"),
        SetThermostatSetpoints(zone="PZ1", heat=23.89),
        SetThermostatHold(zone="PZ1", hold="permanent"),
    ],
)
def test_8476w_read_only_account_cannot_write(command: DeviceCommand) -> None:
    record = _record()
    record = replace(record, hierarchy=replace(record.hierarchy, access="read"))
    profile = _profile()

    assert all(
        not capability.writable for capability in profile.capabilities(record).commands.values()
    )
    with pytest.raises(CommandAccessError):
        profile.encode_command(record, command)


@pytest.mark.parametrize(
    ("mode", "target"),
    [
        ("heat", 23.33),
        ("cool", 27.77),
        ("auto", None),
    ],
)
async def test_8476w_entities_report_temperatures_and_controls(
    hass,
    enable_custom_integrations,
    monkeypatch,
    mode: str,
    target: float | None,
) -> None:
    coordinator = await _bootstrap_thermostat_coordinator(hass, monkeypatch)
    device_id = coordinator.data.supported_device_ids[0]
    record = _record(mode=mode)
    coordinator._devices[device_id] = replace(
        coordinator.data.devices[device_id],
        device_status=record.device_status,
        device_settings=record.device_settings,
        pending_device_settings={},
        device_setup=record.device_setup,
        status_payloads=record.status_payloads,
    )
    coordinator.async_set_updated_data(coordinator._build_snapshot())
    hass.config.units = US_CUSTOMARY_SYSTEM

    climate = AprilaireThermostatClimateEntity(coordinator, device_id, "thermostat_pz1")
    climate.hass = hass

    assert climate.current_temperature == 23.88
    assert climate.state_attributes["current_temperature"] == pytest.approx(75)
    assert climate.target_temperature == target
    assert climate.target_temperature_low == 23.33
    assert climate.target_temperature_high == 27.77
    if target is not None:
        assert climate.state_attributes[ATTR_TEMPERATURE] == pytest.approx(
            74 if mode == "heat" else 82
        )
    assert set(climate.hvac_modes) == {
        HVACMode.OFF,
        HVACMode.HEAT,
        HVACMode.COOL,
        HVACMode.HEAT_COOL,
    }
    assert climate.fan_modes == ["auto", "on", "circulate"]
    for feature in (
        ClimateEntityFeature.TARGET_TEMPERATURE,
        ClimateEntityFeature.TARGET_TEMPERATURE_RANGE,
        ClimateEntityFeature.FAN_MODE,
    ):
        assert feature in climate.supported_features
    assert ClimateEntityFeature.PRESET_MODE not in climate.supported_features
    assert not climate.preset_modes

    for metric, expected in {
        "indoor_temperature": 23.88,
        "heat_setpoint": 23.33,
        "cool_setpoint": 27.77,
    }.items():
        sensor = AprilaireThermostatZoneSensor(
            coordinator, device_id, "PZ1", metric, f"thermostat_pz1_{metric}"
        )
        assert sensor.native_value == expected
        assert sensor.native_unit_of_measurement == "°C"


def test_8476w_with_celsius_display_keeps_setpoints_read_only() -> None:
    """Issue 21 covers the 8920W only; a Celsius display is untested on an 8476W."""
    record = _record(scale="C")
    profile = _profile()
    capability = profile.capabilities(record).commands[CommandType.THERMOSTAT_SETPOINTS]

    assert capability.display_unit == "C"
    assert capability.writable is False
    assert capability.unavailable_reason == "temperature_patch_contract_unconfirmed"
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetThermostatSetpoints(zone="PZ1", heat=20.5))
