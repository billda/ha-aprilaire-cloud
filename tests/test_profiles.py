"""Capability and command-codec contracts for device profiles."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from custom_components.aprilaire_cloud.models import DeviceRecord
from custom_components.aprilaire_cloud.profiles import (
    CommandAccessError,
    CommandNotSupportedError,
    CommandType,
    CommandValidationError,
    EvidenceLevel,
    NormalizedThermostatState,
    SetAttachedHumidifierPower,
    SetAttachedHumidifierTarget,
    SetDehumidifierPower,
    SetDehumidifierTarget,
    SetHighHumidityAlert,
    SetThermostatFan,
    SetThermostatHold,
    SetThermostatMode,
    SetThermostatSetpoints,
    dehumidifier_control_diagnostics,
    get_profile,
    thermostat_setpoint_diagnostics,
)
from custom_components.aprilaire_cloud.state import (
    apply_device_message,
    apply_hierarchy,
    evaluate_device_support,
)

from .common import (
    DEVICE_ID,
    THERMOSTAT_DEVICE_ID,
    build_device_status,
    build_hierarchy,
    build_initial_messages,
    build_thermostat_hierarchy,
    build_thermostat_initial_messages,
    build_thermostat_setup,
)

FIXTURES = Path(__file__).with_name("fixtures")


def _fixture(name: str):
    """Load one sanitized protocol fixture."""
    return json.loads((FIXTURES / name).read_text())


def _record(
    hierarchy: dict,
    device_id: str,
    messages: list[dict],
) -> DeviceRecord:
    """Build a recognized record from synthetic protocol evidence."""
    _, devices, _ = apply_hierarchy(hierarchy, {})
    record = devices[device_id]
    for message in messages:
        record = evaluate_device_support(apply_device_message(record, message))
    assert record.supported
    return record


def _dehumidifier() -> DeviceRecord:
    """Return a fully hydrated E100W-compatible record."""
    return _record(build_hierarchy(), DEVICE_ID, build_initial_messages())


def _thermostat() -> DeviceRecord:
    """Return a fully hydrated 8920W-compatible record."""
    return _record(
        build_thermostat_hierarchy(),
        THERMOSTAT_DEVICE_ID,
        build_thermostat_initial_messages(),
    )


def _thermostat_setpoint_contract(
    *,
    model: str = "8920W",
    display_unit: str | None = "F",
    zone_scale: str | None = None,
) -> DeviceRecord:
    """Return the exact captured single-zone setpoint contract."""
    setup = build_thermostat_setup()
    if display_unit is None:
        setup["thermostat"].pop("temperatureUnit", None)
    else:
        setup["thermostat"]["temperatureUnit"] = display_unit
    settings = _fixture("thermostat_8920w_settings.json")
    if zone_scale is not None:
        settings["thermostatPZ1"]["scale"] = zone_scale
    return _record(
        build_thermostat_hierarchy(),
        THERMOSTAT_DEVICE_ID,
        [
            build_device_status(THERMOSTAT_DEVICE_ID, model=model),
            setup,
            settings,
            _fixture("thermostat_8920w_zone_status.json"),
        ],
    )


def test_read_only_access_never_encodes_a_patch() -> None:
    """A shared/read hierarchy cannot acquire write access from payload shape."""
    record = _dehumidifier()
    record = replace(
        record,
        hierarchy=replace(record.hierarchy, access="read"),
    )
    profile = get_profile(record.profile_key)
    assert profile is not None

    capabilities = profile.capabilities(record)
    assert all(not capability.writable for capability in capabilities.commands.values())
    assert {
        capability.unavailable_reason for capability in capabilities.commands.values()
    } == {"account_access_read_only"}
    with pytest.raises(CommandAccessError):
        profile.encode_command(record, SetDehumidifierPower(enabled=False))


def test_manage_access_allows_only_profile_declared_commands() -> None:
    """Manage is necessary but does not bypass family capability declarations."""
    record = _dehumidifier()
    profile = get_profile(record.profile_key)
    assert profile is not None

    assert profile.encode_command(
        record, SetDehumidifierPower(enabled=False)
    ).payload == {"dehumidifier": {"mode": "off"}}
    assert profile.encode_command(
        record, SetDehumidifierTarget(humidity=55)
    ).payload == {"dehumidifier": {"humiditySetpoint": 55}}
    assert profile.encode_command(
        record, SetHighHumidityAlert(humidity=70)
    ).payload == {"dehumidifier": {"alertLimits": {"highHum": 70}}}
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(
            record,
            SetThermostatMode(zone="PZ1", mode="heat"),
        )


def test_command_constraints_are_validated_by_the_profile() -> None:
    """Out-of-range numeric intent fails before a vendor payload is returned."""
    record = _dehumidifier()
    profile = get_profile(record.profile_key)
    assert profile is not None

    with pytest.raises(CommandValidationError):
        profile.encode_command(record, SetDehumidifierTarget(humidity=39))
    with pytest.raises(CommandValidationError):
        profile.encode_command(record, SetHighHumidityAlert(humidity=91))


def test_capability_entities_survive_partial_falsy_frames() -> None:
    """A partial frame preserves stable entity descriptors and falsy values."""
    record = _dehumidifier()
    profile = get_profile(record.profile_key)
    assert profile is not None
    before = profile.entity_descriptions(record)

    record = evaluate_device_support(
        apply_device_message(
            record,
            {
                "_type": "DeviceSettings",
                "deviceId": DEVICE_ID,
                "asOf": "2026-03-24T00:10:00.000Z",
                "dehumidifier": {"mode": "off", "forceHvacFan": False},
            },
        )
    )

    assert profile.entity_descriptions(record) == before
    assert record.device_settings["dehumidifier"]["mode"] == "off"
    assert record.device_settings["dehumidifier"]["forceHvacFan"] is False


def test_external_control_exposes_sensors_and_on_off_without_target() -> None:
    """External control keeps honest telemetry and the confirmed power contract."""
    record = _record(
        build_hierarchy(),
        DEVICE_ID,
        build_initial_messages(control_type="external"),
    )
    profile = get_profile(record.profile_key)
    assert profile is not None
    capabilities = profile.capabilities(record)

    assert capabilities.entities.humidifier_keys == ()
    assert capabilities.entities.switch_keys == ("dehumidifier_power",)
    assert {"current_humidity", "current_temperature"}.issubset(
        capabilities.entities.sensor_keys
    )
    assert capabilities.commands[CommandType.DEHUMIDIFIER_POWER].writable is True
    assert capabilities.commands[CommandType.DEHUMIDIFIER_TARGET].writable is False
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetDehumidifierTarget(humidity=55))


def test_wireless_control_offers_the_live_confirmed_target() -> None:
    """Discussion 22: wireless-sensor control keeps the `%RH` target writable.

    Reporter-tested on two E130W units, so it carries the same evidence level
    as internal control.
    """
    record = _record(
        build_hierarchy(),
        DEVICE_ID,
        build_initial_messages(control_type="wireless"),
    )
    profile = get_profile(record.profile_key)
    assert profile is not None
    capabilities = profile.capabilities(record)

    assert capabilities.entities.humidifier_keys == ("dehumidifier",)
    assert capabilities.entities.switch_keys == ()
    target = capabilities.commands[CommandType.DEHUMIDIFIER_TARGET]
    assert target.writable is True
    assert target.evidence is EvidenceLevel.LIVE_CONFIRMED
    assert (target.minimum, target.maximum) == (40, 80)
    assert profile.encode_command(
        record, SetDehumidifierTarget(humidity=45)
    ).payload == {"dehumidifier": {"humiditySetpoint": 45}}
    with pytest.raises(CommandValidationError):
        profile.encode_command(record, SetDehumidifierTarget(humidity=39))



def test_wireless_control_offers_the_untested_alert_limit_as_inferred() -> None:
    """Discussion 22: the cloud reports the limit and the app offers it.

    No write has been tested under wireless control, so the capability says
    so, while internal control stays live-confirmed.
    """
    wireless = _record(
        build_hierarchy(),
        DEVICE_ID,
        build_initial_messages(control_type="wireless"),
    )
    profile = get_profile(wireless.profile_key)
    assert profile is not None
    capabilities = profile.capabilities(wireless)

    assert capabilities.entities.number_keys == ("high_humidity",)
    alert = capabilities.commands[CommandType.DEHUMIDIFIER_HIGH_HUMIDITY_ALERT]
    assert alert.writable is True
    assert alert.evidence is EvidenceLevel.INFERRED
    assert (alert.minimum, alert.maximum) == (40, 90)
    assert profile.encode_command(
        wireless, SetHighHumidityAlert(humidity=60)
    ).payload == {"dehumidifier": {"alertLimits": {"highHum": 60}}}
    with pytest.raises(CommandValidationError):
        profile.encode_command(wireless, SetHighHumidityAlert(humidity=39))

    internal = _dehumidifier()
    internal_alert = profile.capabilities(internal).commands[
        CommandType.DEHUMIDIFIER_HIGH_HUMIDITY_ALERT
    ]
    assert internal_alert.writable is True
    assert internal_alert.evidence is EvidenceLevel.LIVE_CONFIRMED


def test_wireless_control_without_a_reported_alert_limit_has_no_number() -> None:
    """The number appears only when the cloud reports the nested setting."""
    messages = build_initial_messages(control_type="wireless")
    for message in messages:
        dehumidifier = message.get("dehumidifier")
        if isinstance(dehumidifier, dict):
            dehumidifier.pop("alertLimits", None)
    record = _record(build_hierarchy(), DEVICE_ID, messages)
    profile = get_profile(record.profile_key)
    assert profile is not None
    capabilities = profile.capabilities(record)

    assert capabilities.entities.humidifier_keys == ("dehumidifier",)
    assert capabilities.entities.number_keys == ()
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetHighHumidityAlert(humidity=60))
    alert = capabilities.commands[CommandType.DEHUMIDIFIER_HIGH_HUMIDITY_ALERT]
    assert alert.writable is False
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetHighHumidityAlert(humidity=70))


def test_internal_control_target_stays_live_confirmed() -> None:
    """The confirmed internal contract keeps its evidence level and alert limit."""
    record = _dehumidifier()
    profile = get_profile(record.profile_key)
    assert profile is not None
    capabilities = profile.capabilities(record)

    target = capabilities.commands[CommandType.DEHUMIDIFIER_TARGET]
    assert target.writable is True
    assert target.evidence is EvidenceLevel.LIVE_CONFIRMED
    assert capabilities.entities.number_keys == ("high_humidity",)


@pytest.mark.parametrize(
    "control_type",
    ["remote", "Wireless", "wireless ", "", None, 7, ["wireless"], {"wireless": 1}],
)
def test_other_control_types_do_not_offer_the_target(control_type) -> None:
    """Only the exact confirmed control types enable the target."""
    messages = build_initial_messages()
    setup = next(m for m in messages if m["_type"] == "DeviceSetup")
    setup["dehumidifier"]["controlType"] = control_type
    record = _record(build_hierarchy(), DEVICE_ID, messages)
    profile = get_profile(record.profile_key)
    assert profile is not None
    capabilities = profile.capabilities(record)

    assert capabilities.entities.humidifier_keys == ()
    assert capabilities.entities.switch_keys == ("dehumidifier_power",)
    target = capabilities.commands[CommandType.DEHUMIDIFIER_TARGET]
    assert target.writable is False
    assert target.unavailable_reason == "humidity_target_not_applicable"


@pytest.mark.parametrize(
    ("scale", "extra_settings"),
    [("dewPoint", {}), ("%RH", {"drynessSetpoint": 4})],
)
def test_wireless_control_without_a_percent_target_stays_read_only(
    scale, extra_settings
) -> None:
    """A wireless control type alone never enables a non-`%RH` target."""
    messages = build_initial_messages(control_type="wireless")
    setup = next(m for m in messages if m["_type"] == "DeviceSetup")
    setup["dehumidifier"]["scale"] = scale
    settings = next(m for m in messages if m["_type"] == "DeviceSettings")
    settings["dehumidifier"].update(extra_settings)
    record = _record(build_hierarchy(), DEVICE_ID, messages)
    profile = get_profile(record.profile_key)
    assert profile is not None

    assert profile.capabilities(record).entities.humidifier_keys == ()
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetDehumidifierTarget(humidity=55))


def test_wireless_control_without_manage_access_is_read_only() -> None:
    """Shared access never gets the target, whatever the control type."""
    record = _record(
        build_hierarchy(),
        DEVICE_ID,
        build_initial_messages(control_type="wireless"),
    )
    record = replace(record, hierarchy=replace(record.hierarchy, access="read"))
    profile = get_profile(record.profile_key)
    assert profile is not None

    assert profile.capabilities(record).entities.humidifier_keys == ()
    with pytest.raises(CommandAccessError):
        profile.encode_command(record, SetDehumidifierTarget(humidity=55))


def test_dehumidifier_control_diagnostics_report_enums_and_presence_only() -> None:
    """Diagnostics name the control contract without readings or setpoints."""
    record = _record(
        build_hierarchy(),
        DEVICE_ID,
        build_initial_messages(control_type="wireless"),
    )
    details = dehumidifier_control_diagnostics(record)

    assert details["control_type"] == "wireless"
    assert details["scale"] == "%RH"
    assert details["has_mode"] is True
    assert details["has_humidity_setpoint"] is True
    assert details["has_dryness_setpoint"] is False
    assert details["humidity_sensor_count"] >= 1
    assert (
        0
        <= details["controlling_humidity_sensor_count"]
        <= details["humidity_sensor_count"]
    )
    assert set(details) == {
        "control_type",
        "scale",
        "has_mode",
        "has_humidity_setpoint",
        "has_dryness_setpoint",
        "humidity_sensor_count",
        "controlling_humidity_sensor_count",
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("internal", "internal"),
        ("external", "external"),
        ("%RH", "%RH"),
        (None, None),
        ("someone@example.com", "unrecognized_format"),
        ("a value with spaces", "unrecognized_format"),
        ("x" * 25, "unrecognized_format"),
        (52, "unrecognized_format"),
        ({"nested": "value"}, "unrecognized_format"),
    ],
)
def test_dehumidifier_control_diagnostics_never_echo_free_text(value, expected) -> None:
    """Only short enum-shaped values are shown; anything else is a placeholder."""
    messages = build_initial_messages()
    setup = next(m for m in messages if m["_type"] == "DeviceSetup")
    setup["dehumidifier"]["controlType"] = value
    messages[0]["humSensors"] = "not a list"
    record = _record(build_hierarchy(), DEVICE_ID, messages)

    details = dehumidifier_control_diagnostics(record)
    assert details["control_type"] == expected
    assert details["humidity_sensor_count"] == 0
    assert details["controlling_humidity_sensor_count"] == 0


def test_read_only_device_has_telemetry_but_no_control_entity() -> None:
    """Read access does not expose a UI control that can only fail."""
    record = _dehumidifier()
    record = replace(
        record,
        hierarchy=replace(record.hierarchy, access="read"),
    )
    profile = get_profile(record.profile_key)
    assert profile is not None
    entities = profile.entity_descriptions(record)

    assert entities.humidifier_keys == ()
    assert entities.switch_keys == ()
    assert entities.number_keys == ()
    assert entities.sensor_keys


def test_sensor_selection_is_deterministic_for_partial_control() -> None:
    """Controlling, reporting-primary, then first valid is the fixed priority."""
    messages = build_initial_messages(control_type="external")
    status = messages[0]
    status["humSensors"] = [
        {"uid": 1, "reading": 41, "status": "reporting"},
        {
            "uid": 2,
            "reading": 42,
            "status": "reporting",
            "isPrimary": True,
        },
        {"uid": 3, "reading": 43, "isControlling": True},
    ]
    record = _record(build_hierarchy(), DEVICE_ID, messages)
    profile = get_profile(record.profile_key)
    assert profile is not None

    assert profile.normalize(record).current_humidity == 43  # type: ignore[union-attr]
    status["humSensors"][2].pop("isControlling")
    record = _record(build_hierarchy(), DEVICE_ID, messages)
    assert profile.normalize(record).current_humidity == 42  # type: ignore[union-attr]
    status["humSensors"][1].pop("isPrimary")
    record = _record(build_hierarchy(), DEVICE_ID, messages)
    assert profile.normalize(record).current_humidity == 41  # type: ignore[union-attr]


def test_thermostat_codecs_use_only_observed_zone_keys() -> None:
    """The 8920W codec preserves the settings contract of the selected zone."""
    record = _thermostat()
    profile = get_profile(record.profile_key)
    assert profile is not None

    assert profile.encode_command(
        record,
        SetThermostatMode(zone="PZ1", mode="cool"),
    ).payload == {"thermostatPZ1": {"mode": "cool"}}
    assert profile.encode_command(
        record,
        SetThermostatMode(zone="SZ2", mode="heat"),
    ).payload == {"thermostatSZ2": {"ModeId": 2}}
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(
            record,
            SetThermostatMode(zone="not-a-zone", mode="heat"),
        )
    assert profile.encode_command(
        record,
        SetThermostatFan(zone="PZ1", mode="circulate"),
    ).payload == {"thermostatPZ1": {"fan": "circ"}}
    assert profile.encode_command(
        record,
        SetThermostatFan(zone="SZ2", mode="on"),
    ).payload == {"thermostatSZ2": {"FanId": 2}}
    assert profile.encode_command(
        record,
        SetThermostatFan(zone="SZ2", mode="circulate"),
    ).payload == {"thermostatSZ2": {"FanId": 3}}
    assert profile.encode_command(
        record,
        SetThermostatHold(zone="PZ1", hold="vacation"),
    ).payload == {"thermostatPZ1": {"holdType": "vacation"}}
    assert profile.encode_command(
        record,
        SetThermostatHold(zone="SZ2", hold="none"),
    ).payload == {"thermostatSZ2": {"HoldType": 0}}
    with pytest.raises(CommandValidationError):
        profile.encode_command(
            record,
            SetThermostatFan(zone="PZ1", mode="invented"),
        )
    with pytest.raises(CommandValidationError):
        profile.encode_command(
            record,
            SetThermostatHold(zone="PZ1", hold="invented"),
        )


def test_unproven_thermostat_temperature_key_contract_stays_read_only() -> None:
    """Setpoint PATCHes remain disabled without the exact captured heat/cool keys."""
    record = _thermostat()
    profile = get_profile(record.profile_key)
    assert profile is not None
    capability = profile.capabilities(record).commands[
        CommandType.THERMOSTAT_SETPOINTS
    ]

    assert capability.writable is False
    assert capability.evidence is EvidenceLevel.CAPTURED
    assert capability.unavailable_reason == "temperature_patch_contract_unconfirmed"
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(
            record,
            SetThermostatSetpoints(zone="PZ1", heat=68),
        )


def test_8920w_fahrenheit_setpoint_contract_encodes_safe_atomic_pairs() -> None:
    """Native-C commands snap to whole F and preserve the authoritative companion."""
    record = _thermostat_setpoint_contract()
    profile = get_profile(record.profile_key)
    assert profile is not None
    capability = profile.capabilities(record).commands[
        CommandType.THERMOSTAT_SETPOINTS
    ]

    assert capability.writable is True
    assert capability.evidence is EvidenceLevel.CAPTURED
    assert capability.minimum == pytest.approx(4.444444)
    assert capability.maximum == pytest.approx(33.888889)
    assert capability.step == pytest.approx(0.555556)
    assert capability.unit == "C"

    heat_only = profile.encode_command(
        record,
        SetThermostatSetpoints(zone="PZ1", heat=(69 - 32) * 5 / 9),
    )
    assert heat_only.payload == {"thermostatPZ1": {"heat": 20.56, "cool": 24}}
    assert heat_only.command == SetThermostatSetpoints(
        zone="PZ1",
        heat=20.56,
        cool=24,
    )

    cool_only = profile.encode_command(
        record,
        SetThermostatSetpoints(zone="PZ1", cool=(72 - 32) * 5 / 9),
    )
    assert cool_only.payload == {"thermostatPZ1": {"heat": 20, "cool": 22.22}}
    assert profile.encode_command(
        record,
        SetThermostatSetpoints(
            zone="PZ1",
            heat=(69 - 32) * 5 / 9,
            cool=(72 - 32) * 5 / 9,
        ),
    ).payload == {"thermostatPZ1": {"heat": 20.56, "cool": 22.22}}


def test_8920w_setpoint_contract_validates_side_limits_and_deadband() -> None:
    """Captured F limits reject locally; both sides changed into the deadband is rejected."""
    record = _thermostat_setpoint_contract()
    profile = get_profile(record.profile_key)
    assert profile is not None

    assert profile.encode_command(
        record,
        SetThermostatSetpoints(
            zone="PZ1",
            heat=(40 - 32) * 5 / 9,
            cool=(93 - 32) * 5 / 9,
        ),
    ).payload == {"thermostatPZ1": {"heat": 4.44, "cool": 33.89}}

    invalid_commands = (
        SetThermostatSetpoints(zone="PZ1", heat=(39 - 32) * 5 / 9),
        SetThermostatSetpoints(zone="PZ1", heat=(91 - 32) * 5 / 9),
        SetThermostatSetpoints(zone="PZ1", cool=(49 - 32) * 5 / 9),
        SetThermostatSetpoints(zone="PZ1", cool=(94 - 32) * 5 / 9),
        SetThermostatSetpoints(
            zone="PZ1",
            heat=(69 - 32) * 5 / 9,
            cool=(71 - 32) * 5 / 9,
        ),
    )
    for command in invalid_commands:
        with pytest.raises(CommandValidationError):
            profile.encode_command(record, command)


def test_8920w_deadband_moves_the_unchanged_companion() -> None:
    """One side changed into the 3 F deadband pushes the other, as the thermostat does.

    Live 8920W capture in issue #8: a write leaving a 1 F gap was ignored by the
    thermostat, while moving the companion (heat 69 F for cool 72 F) applied.
    """
    record = _thermostat_setpoint_contract()
    profile = get_profile(record.profile_key)
    assert profile is not None

    # Fixture is heat 68 F / cool 75 F.
    assert profile.encode_command(
        record,
        SetThermostatSetpoints(zone="PZ1", heat=(74 - 32) * 5 / 9),
    ).payload == {"thermostatPZ1": {"heat": 23.33, "cool": 25.0}}
    assert profile.encode_command(
        record,
        SetThermostatSetpoints(zone="PZ1", cool=(70 - 32) * 5 / 9),
    ).payload == {"thermostatPZ1": {"heat": 19.44, "cool": 21.11}}


@pytest.mark.parametrize("display_unit", ("F", "C"))
def test_setpoints_stay_disabled_for_unconfirmed_models(display_unit: str) -> None:
    """Unknown models do not acquire write support on either display unit."""
    record = _thermostat_setpoint_contract(
        model="unconfirmed-model", display_unit=display_unit
    )
    profile = get_profile(record.profile_key)
    assert profile is not None

    capability = profile.capabilities(record).commands[
        CommandType.THERMOSTAT_SETPOINTS
    ]
    assert capability.writable is False
    assert capability.unavailable_reason == "temperature_patch_contract_unconfirmed"


def test_setpoints_stay_disabled_for_uncaptured_multi_zone_writes() -> None:
    """Single-zone live evidence cannot silently authorize a multi-zone layout."""
    record = _thermostat_setpoint_contract()
    settings = dict(record.device_settings)
    settings["thermostatSZ2"] = {
        "mode": "auto",
        "heat": 19,
        "cool": 23,
        "fan": "auto",
        "holdType": "permanent",
    }
    record = replace(record, device_settings=settings)
    profile = get_profile(record.profile_key)
    assert profile is not None

    capability = profile.capabilities(record).commands[
        CommandType.THERMOSTAT_SETPOINTS
    ]
    assert capability.writable is False
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(
            record,
            SetThermostatSetpoints(zone="PZ1", heat=(69 - 32) * 5 / 9),
        )


def test_setpoint_confirmation_requires_the_complete_wire_pair_with_tolerance() -> None:
    """Both authoritative values must match the encoded pair within wire precision."""
    record = _thermostat_setpoint_contract()
    profile = get_profile(record.profile_key)
    assert profile is not None
    command = SetThermostatSetpoints(zone="PZ1", heat=20.56, cool=22.22)

    confirmed = apply_device_message(
        record,
        {
            "_type": "DeviceSettings",
            "deviceId": THERMOSTAT_DEVICE_ID,
            "asOf": "2026-03-24T00:10:00.000Z",
            "thermostatPZ1": {"heat": 20.55, "cool": 22.23},
        },
    )
    rejected = apply_device_message(
        record,
        {
            "_type": "DeviceSettings",
            "deviceId": THERMOSTAT_DEVICE_ID,
            "asOf": "2026-03-24T00:10:00.000Z",
            "thermostatPZ1": {"heat": 20.54, "cool": 22.22},
        },
    )

    assert profile.command_confirmed(confirmed, command)
    assert not profile.command_confirmed(rejected, command)


def test_8920w_fixture_normalizes_native_units_staged_cooling_and_read_sensors() -> None:
    """Issue 8 telemetry remains Celsius and drives one canonical operating state."""
    record = _record(
        build_thermostat_hierarchy(),
        THERMOSTAT_DEVICE_ID,
        [
            build_device_status(THERMOSTAT_DEVICE_ID, model="8920W_GS"),
            _fixture("thermostat_8920w_settings.json"),
            _fixture("thermostat_8920w_zone_status.json"),
        ],
    )
    profile = get_profile(record.profile_key)
    assert profile is not None
    normalized = cast(NormalizedThermostatState, profile.normalize(record))
    zone = normalized.zones["PZ1"]

    assert zone.current_temperature == 21
    assert zone.current_humidity == 45
    assert zone.heat_setpoint == 20
    assert zone.cool_setpoint == 24
    assert zone.heating_status == "inactive"
    assert zone.cooling_status == "stage1"
    assert zone.fan_on is True
    assert zone.equipment_status is None
    assert zone.operating_state == "cooling"
    assert zone.temperature_unit == "C"
    assert {
        "thermostat_pz1_indoor_temperature",
        "thermostat_pz1_heat_setpoint",
        "thermostat_pz1_cool_setpoint",
        "thermostat_pz1_equipment_status",
    }.issubset(profile.capabilities(record).entities.dynamic_sensor_keys)


@pytest.mark.parametrize("model", ("8920W", "8920W_GS"))
def test_8920w_family_uses_observed_circulation_token_for_string_fan_contract(
    model: str,
) -> None:
    """Both confirmed 8920W identifiers map HA circulate to vendor circ."""
    settings = _fixture("thermostat_8920w_settings.json")
    settings["thermostatPZ1"]["fan"] = "circ"
    record = _record(
        build_thermostat_hierarchy(),
        THERMOSTAT_DEVICE_ID,
        [
            build_device_status(THERMOSTAT_DEVICE_ID, model=model),
            settings,
            _fixture("thermostat_8920w_zone_status.json"),
        ],
    )
    profile = get_profile(record.profile_key)
    assert profile is not None

    capability = profile.capabilities(record).commands[CommandType.THERMOSTAT_FAN]
    assert capability.writable is True
    assert profile.encode_command(
        record,
        SetThermostatFan(zone="PZ1", mode="circulate"),
    ).payload == {"thermostatPZ1": {"fan": "circ"}}
    assert profile.command_confirmed(
        record,
        SetThermostatFan(zone="PZ1", mode="circulate"),
    )


def test_unknown_thermostat_model_does_not_treat_display_preference_as_native_unit() -> None:
    """An unconfirmed model keeps numeric telemetry untyped instead of mislabeling it."""
    record = _record(
        build_thermostat_hierarchy(),
        THERMOSTAT_DEVICE_ID,
        [
            build_device_status(THERMOSTAT_DEVICE_ID, model="unconfirmed-model"),
            build_thermostat_setup(),
            _fixture("thermostat_8920w_settings.json"),
            _fixture("thermostat_8920w_zone_status.json"),
        ],
    )
    profile = get_profile(record.profile_key)
    assert profile is not None
    zone = cast(NormalizedThermostatState, profile.normalize(record)).zones["PZ1"]

    assert zone.current_temperature == 21
    assert zone.temperature_unit is None


def test_s86wmupr_reads_native_celsius_but_stays_read_only() -> None:
    """Issue 18: the S86WMUPR gains typed temperatures without any write contract."""
    record = _record(
        build_thermostat_hierarchy(),
        THERMOSTAT_DEVICE_ID,
        [
            build_device_status(THERMOSTAT_DEVICE_ID, model="S86WMUPR"),
            build_thermostat_setup(),
            _fixture("thermostat_8920w_settings.json"),
            _fixture("thermostat_8920w_zone_status.json"),
        ],
    )
    profile = get_profile(record.profile_key)
    assert profile is not None
    normalized = cast(NormalizedThermostatState, profile.normalize(record))
    zone = normalized.zones["PZ1"]

    assert zone.current_temperature == 21
    assert zone.temperature_unit == "C"
    assert normalized.temperature_unit == "C"
    commands = profile.capabilities(record).commands
    for command_type in (
        CommandType.THERMOSTAT_MODE,
        CommandType.THERMOSTAT_FAN,
        CommandType.THERMOSTAT_HOLD,
        CommandType.THERMOSTAT_SETPOINTS,
    ):
        assert commands[command_type].writable is False
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetThermostatSetpoints(zone="PZ1", heat=21))
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetThermostatMode(zone="PZ1", mode="cool"))


def test_attached_humidifier_fixture_has_global_exact_codecs() -> None:
    """The attached humidifier contract is global and uses captured keys exactly."""
    settings = _fixture("thermostat_8920w_settings.json")
    attached = _fixture("thermostat_attached_humidifier.json")
    settings.update(attached["settings"])
    record = _record(
        build_thermostat_hierarchy(),
        THERMOSTAT_DEVICE_ID,
        [
            build_device_status(THERMOSTAT_DEVICE_ID, model="8920W"),
            settings,
            _fixture("thermostat_8920w_zone_status.json"),
            attached["status"],
        ],
    )
    profile = get_profile(record.profile_key)
    assert profile is not None
    capabilities = profile.capabilities(record)
    normalized = cast(NormalizedThermostatState, profile.normalize(record))

    assert capabilities.entities.humidifier_keys == ("attached_humidifier",)
    assert "attached_humidifier_water_panel_remaining" in (
        capabilities.entities.dynamic_sensor_keys
    )
    assert "attached_humidifier_water_panel_service" in (
        capabilities.entities.binary_sensor_keys
    )
    assert normalized.attached_humidifier is not None
    assert normalized.attached_humidifier.current_humidity == 45
    assert normalized.attached_humidifier.water_panel_remaining == 80
    assert normalized.attached_humidifier.water_panel_needs_service is False
    target_capability = capabilities.commands[CommandType.ATTACHED_HUMIDIFIER_TARGET]
    assert target_capability.minimum == 10
    assert target_capability.maximum == 50
    assert profile.encode_command(
        record,
        SetAttachedHumidifierPower(enabled=False),
    ).payload == {"humidifier": {"mode": "off"}}
    assert profile.encode_command(
        record,
        SetAttachedHumidifierTarget(humidity=42),
    ).payload == {"humidifier": {"humiditySetpoint": 42}}
    assert profile.encode_command(
        record,
        SetAttachedHumidifierTarget(humidity=50),
    ).payload == {"humidifier": {"humiditySetpoint": 50}}
    with pytest.raises(CommandValidationError):
        profile.encode_command(
            record,
            SetAttachedHumidifierTarget(humidity=51),
        )
    assert profile.encode_command(
        record,
        SetAttachedHumidifierTarget(humidity=10),
    ).payload == {"humidifier": {"humiditySetpoint": 10}}
    with pytest.raises(CommandValidationError):
        profile.encode_command(
            record,
            SetAttachedHumidifierTarget(humidity=9),
        )
    assert profile.command_confirmed(
        record,
        SetAttachedHumidifierPower(enabled=True),
    )
    assert profile.command_confirmed(
        record,
        SetAttachedHumidifierTarget(humidity=40),
    )
    assert profile.command_confirmed(
        record,
        SetThermostatMode(zone="PZ1", mode="heat"),
    )
    assert profile.command_confirmed(
        record,
        SetThermostatFan(zone="PZ1", mode="auto"),
    )
    assert profile.command_confirmed(
        record,
        SetThermostatHold(zone="PZ1", hold="permanent"),
    )
    assert not profile.command_confirmed(
        record,
        SetThermostatSetpoints(zone="PZ1", heat=20),
    )
    assert not profile.command_confirmed(
        record,
        SetThermostatMode(zone="SZ3", mode="heat"),
    )


def test_attached_humidifier_does_not_choose_between_multiple_zones() -> None:
    """A global humidifier remains unbound when more than one zone can report humidity."""
    record = _thermostat()
    profile = get_profile(record.profile_key)
    assert profile is not None
    normalized = cast(NormalizedThermostatState, profile.normalize(record))

    assert normalized.attached_humidifier is not None
    assert normalized.attached_humidifier.current_humidity is None


def test_optional_attached_value_loss_does_not_remove_entities() -> None:
    """A present-but-null incremental value keeps its stable entity descriptor."""
    settings = _fixture("thermostat_8920w_settings.json")
    attached = _fixture("thermostat_attached_humidifier.json")
    settings.update(attached["settings"])
    record = _record(
        build_thermostat_hierarchy(),
        THERMOSTAT_DEVICE_ID,
        [
            build_device_status(THERMOSTAT_DEVICE_ID, model="8920W"),
            settings,
            _fixture("thermostat_8920w_zone_status.json"),
            attached["status"],
        ],
    )
    profile = get_profile(record.profile_key)
    assert profile is not None
    before = profile.entity_descriptions(record)

    record = evaluate_device_support(
        apply_device_message(
            record,
            {
                "_type": "HumidifierStatus",
                "deviceId": THERMOSTAT_DEVICE_ID,
                "asOf": "2026-03-24T00:10:00.000Z",
                "waterPanelService": {
                    "remaining": None,
                    "needsService": None,
                },
            },
        )
    )

    assert profile.entity_descriptions(record) == before
    normalized = cast(NormalizedThermostatState, profile.normalize(record))
    assert normalized.attached_humidifier is not None
    assert normalized.attached_humidifier.water_panel_remaining is None
    assert normalized.attached_humidifier.water_panel_needs_service is None


def test_ha_write_adapters_contain_no_vendor_patch_schema() -> None:
    """Home Assistant platform code creates commands, not vendor dictionaries."""
    component = Path(__file__).parents[1] / "custom_components" / "aprilaire_cloud"
    platform_source = "\n".join(
        (component / filename).read_text()
        for filename in ("climate.py", "humidifier.py", "number.py")
    )

    for vendor_key in (
        "humiditySetpoint",
        "alertLimits",
        "highHum",
        "heatSetpoint",
        "coolSetpoint",
        "ModeId",
        "FanId",
        "HoldType",
    ):
        assert vendor_key not in platform_source


@pytest.mark.parametrize("zone_scale", ("F", " f "))
def test_zone_settings_scale_confirms_fahrenheit_display(zone_scale: str) -> None:
    """8920W_GS devices report display units as thermostatPZ1.scale."""
    record = _thermostat_setpoint_contract(
        model="8920W_GS", display_unit=None, zone_scale=zone_scale
    )
    profile = get_profile(record.profile_key)
    assert profile is not None
    capability = profile.capabilities(record).commands[
        CommandType.THERMOSTAT_SETPOINTS
    ]
    assert capability.writable is True


@pytest.mark.parametrize(
    ("display_unit", "zone_scale"),
    ((None, "K"), (None, None)),
)
def test_unknown_or_missing_scale_keeps_setpoints_read_only(
    display_unit: str | None,
    zone_scale: str | None,
) -> None:
    """Without an explicit C or F display unit the setpoint grid is unknown."""
    record = _thermostat_setpoint_contract(
        model="8920W_GS", display_unit=display_unit, zone_scale=zone_scale
    )
    profile = get_profile(record.profile_key)
    assert profile is not None
    capability = profile.capabilities(record).commands[
        CommandType.THERMOSTAT_SETPOINTS
    ]
    assert capability.writable is False
    assert capability.unavailable_reason == "temperature_patch_contract_unconfirmed"


@pytest.mark.parametrize(
    ("display_unit", "zone_scale", "resolved"),
    ((None, "C", "C"), ("C", "C", "C"), ("F", "C", "F")),
)
def test_setup_unit_wins_over_zone_scale_for_the_8920w_grid(
    display_unit: str | None,
    zone_scale: str,
    resolved: str,
) -> None:
    """The zone scale selects the grid only when device setup has no unit."""
    record = _thermostat_setpoint_contract(
        model="8920W_GS", display_unit=display_unit, zone_scale=zone_scale
    )
    setup = dict(record.device_setup)
    setup["thermostat"] = {**setup["thermostat"], "deadband": 1.66}
    record = replace(record, device_setup=setup)
    profile = get_profile(record.profile_key)
    assert profile is not None
    capability = profile.capabilities(record).commands[
        CommandType.THERMOSTAT_SETPOINTS
    ]
    assert capability.writable is True
    assert capability.display_unit == resolved


def test_celsius_setup_unit_beside_a_fahrenheit_scale_keeps_an_8920w_read_only() -> None:
    """Which field the display follows is unknown, so the new grid is not offered."""
    record = _thermostat_setpoint_contract(
        model="8920W_GS", display_unit="C", zone_scale="F"
    )
    setup = dict(record.device_setup)
    setup["thermostat"] = {**setup["thermostat"], "deadband": 1.66}
    record = replace(record, device_setup=setup)
    profile = get_profile(record.profile_key)
    assert profile is not None
    capability = profile.capabilities(record).commands[
        CommandType.THERMOSTAT_SETPOINTS
    ]
    assert capability.writable is False
    assert capability.unavailable_reason == "temperature_patch_contract_unconfirmed"


@pytest.mark.parametrize(
    ("deadband", "present", "setting"),
    ((2.77, True, 5), (1.66, True, 3), (12, True, None), (None, False, None)),
)
def test_thermostat_setpoint_diagnostics_name_the_grid_and_deadband(
    deadband: float | None, present: bool, setting: int | None
) -> None:
    """Diagnostics show the units and the deadband setting, never a reading."""
    record = _thermostat_setpoint_contract(
        model="8920W_GS", display_unit=None, zone_scale="F"
    )
    if deadband is not None:
        setup = dict(record.device_setup)
        setup["thermostat"] = {**setup["thermostat"], "deadband": deadband}
        record = replace(record, device_setup=setup)

    details = thermostat_setpoint_diagnostics(record)

    assert details == {
        "setup_display_unit": None,
        "zone_scales": {"PZ1": "F"},
        "setpoint_grid_unit": "F",
        "has_deadband": present,
        "deadband_fahrenheit": setting,
    }


async def test_wireless_control_target_write_reaches_the_cloud(
    hass, enable_custom_integrations, monkeypatch
) -> None:
    """End to end: the entity under wireless control sends the E100W target payload."""
    import asyncio

    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.aprilaire_cloud.const import DOMAIN
    from custom_components.aprilaire_cloud.coordinator import (
        AprilaireCloudDataUpdateCoordinator,
    )
    from custom_components.aprilaire_cloud.humidifier import AprilaireCloudHumidifierEntity
    from custom_components.aprilaire_cloud.models import SocketState

    from .common import (
        LOCATION_ID,
        PASSWORD,
        USERNAME,
        FakeClient,
        FakeWebSocket,
        bootstrap_coordinator,
        build_device_settings,
        build_user,
    )

    class WirelessWebSocket(FakeWebSocket):
        async def async_wait_for_initial_sync(self, wait_timeout: float) -> bool:
            await self._message_callback(
                self._location_id, build_initial_messages(control_type="wireless")
            )
            await self._state_callback(
                SocketState(
                    location_id=self._location_id, connected=True, initial_sync_complete=True
                )
            )
            return True

    client = FakeClient()
    monkeypatch.setattr(
        "custom_components.aprilaire_cloud.coordinator.AprilaireLocationWebSocket",
        WirelessWebSocket,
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

    record = coordinator.data.devices[DEVICE_ID]
    profile = get_profile(record.profile_key)
    assert profile is not None
    assert profile.capabilities(record).entities.humidifier_keys == ("dehumidifier",)
    entity = AprilaireCloudHumidifierEntity(coordinator, DEVICE_ID)
    assert (entity.min_humidity, entity.max_humidity) == (40, 80)

    write = asyncio.create_task(entity.async_set_humidity(45))
    await asyncio.wait_for(client.patch_started.wait(), timeout=1)
    settings = build_device_settings(humidity=45)
    settings["asOf"] = "2026-03-24T00:10:00.000Z"
    await coordinator.async_process_messages(LOCATION_ID, [settings])
    await asyncio.wait_for(write, timeout=1)

    assert client.patched_payloads == [{"dehumidifier": {"humiditySetpoint": 45}}]
    assert entity.target_humidity == 45
