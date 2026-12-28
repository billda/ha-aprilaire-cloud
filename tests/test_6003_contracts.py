"""Behavioral regression tests with synthetic thermostat payloads."""

from dataclasses import replace

import pytest

from custom_components.aprilaire_cloud.models import DeviceRecord, HierarchyDevice
from custom_components.aprilaire_cloud.profiles import (
    CommandNotSupportedError,
    CommandValidationError,
    SetThermostatSetpoints,
)
from custom_components.aprilaire_cloud.profiles.thermostat import ThermostatProfile


def thermostat(model="6003", mode="heat", heat=21.0, cool=22.0):
    return DeviceRecord(
        hierarchy=HierarchyDevice("device-one", "location-one", "Synthetic", access="manage"),
        device_status={"model": model},
        device_settings={
            "thermostatPZ1": {"mode": mode, "fan": "auto", "heat": heat, "cool": cool}
        },
        device_setup={"type": "thermostat", "thermostat": {"temperatureUnit": "C"}},
        profile_key="thermostat",
        supported=True,
    )


def test_unknown_model_cannot_gain_writes_from_numeric_json():
    with pytest.raises(CommandNotSupportedError):
        ThermostatProfile().encode_command(
            thermostat("unverified"), SetThermostatSetpoints("PZ1", heat=22)
        )


def test_partial_auto_update_moves_companion_to_keep_deadband():
    # Heat 21 -> 22 with cool at 22: cool moves to keep the 1.5C deadband a
    # Celsius-display 6003 enforces (issue 9: 22/23.5 stored, 22/23 ignored).
    result = ThermostatProfile().encode_command(
        thermostat(mode="auto"), SetThermostatSetpoints("PZ1", heat=22)
    )
    assert result.payload == {"thermostatPZ1": {"heat": 22.0, "cool": 23.5}}


def test_auto_cool_change_moves_heat_down():
    result = ThermostatProfile().encode_command(
        thermostat(mode="auto", heat=21, cool=24), SetThermostatSetpoints("PZ1", heat=21, cool=22)
    )
    assert result.payload == {"thermostatPZ1": {"heat": 20.5, "cool": 22.0}}


def test_celsius_pair_exactly_at_the_deadband_is_sent_unchanged():
    # The pair the issue 9 raw write test stored on a 6003.
    result = ThermostatProfile().encode_command(
        thermostat(mode="auto", heat=22, cool=26), SetThermostatSetpoints("PZ1", cool=23.5)
    )
    assert result.payload == {"thermostatPZ1": {"heat": 22, "cool": 23.5}}


def test_celsius_pair_one_degree_apart_is_never_sent():
    # The thermostat silently ignored 22/23, so the companion moves instead.
    result = ThermostatProfile().encode_command(
        thermostat(mode="auto", heat=22, cool=26), SetThermostatSetpoints("PZ1", cool=23)
    )
    assert result.payload == {"thermostatPZ1": {"heat": 21.5, "cool": 23.0}}


@pytest.mark.parametrize(("cool", "allowed"), [(23.5, True), (23.0, False)])
def test_switch_to_auto_uses_the_celsius_deadband(cool, allowed):
    from custom_components.aprilaire_cloud.profiles import SetThermostatMode

    record = thermostat(heat=22, cool=cool)
    command = SetThermostatMode("PZ1", mode="auto")
    if allowed:
        assert ThermostatProfile().encode_command(record, command).payload == {
            "thermostatPZ1": {"mode": "auto"}
        }
    else:
        with pytest.raises(CommandValidationError):
            ThermostatProfile().encode_command(record, command)


def test_auto_both_sides_changed_into_deadband_is_rejected():
    with pytest.raises(CommandValidationError, match=r"at least 1\.5°C"):
        ThermostatProfile().encode_command(
            thermostat(mode="auto", heat=20, cool=25),
            SetThermostatSetpoints("PZ1", heat=22, cool=22.5),
        )


def test_companion_reaches_but_never_passes_its_limit():
    # Heat 32C is the Celsius maximum; cool moves to 33.5C, its own maximum.
    result = ThermostatProfile().encode_command(
        thermostat(mode="auto", heat=30, cool=32.5), SetThermostatSetpoints("PZ1", heat=32)
    )
    assert result.payload == {"thermostatPZ1": {"heat": 32.0, "cool": 33.5}}
    # The guard itself: a companion that would land past its range is refused.
    with pytest.raises(CommandValidationError, match=r"1\.5°C deadband .* out of range"):
        ThermostatProfile._keep_deadband(
            32.5, 33.0, heat_changed=True, cool_changed=False, whole_fahrenheit=False, gap=1.5
        )
    with pytest.raises(CommandValidationError, match=r"3°F deadband .* out of range"):
        ThermostatProfile._keep_deadband(
            fahrenheit(91), fahrenheit(93), heat_changed=True, cool_changed=False,
            whole_fahrenheit=True, gap=3,
        )


def test_8920w_boundaries_from_issue_8_capture():
    # Live capture: heat 70F/cool 75F, stored as 21.11/23.88 (truncated).
    record = replace(
        thermostat("8920W", mode="auto", heat=21.11, cool=23.88),
        device_setup={"type": "thermostat", "thermostat": {"temperatureUnit": "F"}},
    )
    # Heat 70 -> 73F: heat stays as requested, cool moves to 76F.
    assert ThermostatProfile().encode_command(
        record, SetThermostatSetpoints("PZ1", heat=22.78, cool=23.89)
    ).payload == {"thermostatPZ1": {"heat": 22.78, "cool": 24.44}}
    # Cool 75 -> 72F: heat moves to 69F (the pair the thermostat accepted).
    assert ThermostatProfile().encode_command(
        record, SetThermostatSetpoints("PZ1", heat=21.11, cool=22.22)
    ).payload == {"thermostatPZ1": {"heat": 20.56, "cool": 22.22}}


def test_single_heat_mode_preserves_crossed_inactive_setpoint():
    result = ThermostatProfile().encode_command(
        thermostat(cool=20), SetThermostatSetpoints("PZ1", heat=22.5)
    )
    assert result.payload == {"thermostatPZ1": {"heat": 22.5, "cool": 20}}


def test_8920w_preserves_whole_fahrenheit_grid():
    record = replace(
        thermostat("8920W", cool=24),
        device_setup={"type": "thermostat", "thermostat": {"temperatureUnit": "F"}},
    )
    result = ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", heat=21.11))
    assert result.payload["thermostatPZ1"]["heat"] == 21.11


def test_switch_to_auto_rejects_crossed_existing_pair():
    from custom_components.aprilaire_cloud.profiles import SetThermostatMode

    with pytest.raises(CommandValidationError):
        ThermostatProfile().encode_command(
            thermostat(heat=23, cool=21), SetThermostatMode("PZ1", mode="auto")
        )


def test_incomplete_setpoint_contract_stays_read_only():
    record = replace(thermostat(), device_settings={"thermostatPZ1": {"mode": "heat", "heat": 21}})
    with pytest.raises(CommandNotSupportedError):
        ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", heat=22))


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1, 50])
def test_nonfinite_and_out_of_range_setpoints_are_rejected(value):
    with pytest.raises(CommandValidationError):
        ThermostatProfile().encode_command(thermostat(), SetThermostatSetpoints("PZ1", heat=value))


def test_read_only_account_cannot_write():
    from custom_components.aprilaire_cloud.profiles import CommandAccessError

    record = thermostat()
    record = replace(record, hierarchy=replace(record.hierarchy, access="view"))
    with pytest.raises(CommandAccessError):
        ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", heat=22))


@pytest.mark.parametrize("scale", [{}, [], None, 12])
def test_malformed_unit_evidence_is_read_only(scale):
    record = thermostat("8920W")
    record = replace(
        record,
        device_setup={},
        device_settings={"thermostatPZ1": {"mode": "heat", "heat": 21, "cool": 24, "scale": scale}},
    )
    with pytest.raises(CommandNotSupportedError):
        ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", heat=22))


def test_only_6003_setpoint_mismatches_remain_inconclusive():
    command = SetThermostatSetpoints("PZ1", heat=22)
    profile = ThermostatProfile()
    assert profile.mismatch_is_rejection(command, record=thermostat("8920W"))
    assert not profile.mismatch_is_rejection(command, record=thermostat("6003"))


def test_settings_scale_is_explicit_unit_evidence_for_8920w():
    record = thermostat("8920W", cool=24)
    settings = {"thermostatPZ1": {"mode": "heat", "heat": 20, "cool": 24, "scale": "F"}}
    record = replace(record, device_setup={}, device_settings=settings)
    result = ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", heat=21.11))
    assert result.payload["thermostatPZ1"]["heat"] == 21.11


def test_auto_requires_numeric_companion_before_changing_mode():
    from custom_components.aprilaire_cloud.profiles import SetThermostatMode

    record = replace(thermostat(), device_settings={"thermostatPZ1": {"mode": "heat", "heat": 21}})
    with pytest.raises(CommandNotSupportedError):
        ThermostatProfile().encode_command(record, SetThermostatMode("PZ1", mode="auto"))


def fahrenheit(value):
    return round((value - 32) * 5 / 9, 2)


def two_zone_6003(*, setup_unit=None, scales=("F", "F"), modes=("heat", "cool")):
    """Return a synthetic two-zone 6003 with whole-Fahrenheit stored values."""
    zones = {}
    for key, scale, mode in zip(("thermostatPZ1", "thermostatSZ2"), scales, modes, strict=True):
        zones[key] = {"mode": mode, "fan": "auto", "heat": fahrenheit(68), "cool": fahrenheit(76)}
        if scale is not None:
            zones[key]["scale"] = scale
    setup = {"type": "thermostat", "thermostat": {}}
    if setup_unit is not None:
        setup["thermostat"]["temperatureUnit"] = setup_unit
    return replace(thermostat(), device_settings=zones, device_setup=setup)


def setpoint_capability(record):
    from custom_components.aprilaire_cloud.profiles import CommandType

    return ThermostatProfile().capabilities(record).commands[CommandType.THERMOSTAT_SETPOINTS]


@pytest.mark.parametrize(
    ("requested_f", "wire"),
    [(70, 21.11), (71, 21.67), (72, 22.22), (73, 22.78), (74, 23.33)],
)
def test_fahrenheit_display_6003_stays_on_the_whole_fahrenheit_grid(requested_f, wire):
    # Issue 9: a Fahrenheit-display 6003 stores 79F as 26.11, not a 0.5C value.
    result = ThermostatProfile().encode_command(
        two_zone_6003(), SetThermostatSetpoints("PZ1", heat=(requested_f - 32) * 5 / 9)
    )
    assert result.payload == {"thermostatPZ1": {"heat": wire, "cool": fahrenheit(76)}}


def test_fahrenheit_display_6003_writes_only_the_requested_zone():
    result = ThermostatProfile().encode_command(
        two_zone_6003(), SetThermostatSetpoints("SZ2", cool=fahrenheit(79))
    )
    assert result.payload == {"thermostatSZ2": {"heat": fahrenheit(68), "cool": 26.11}}


def test_fahrenheit_display_6003_capability_reports_its_grid():
    capability = setpoint_capability(two_zone_6003())
    assert capability.writable is True
    assert capability.display_unit == "F"
    assert capability.step == pytest.approx(5 / 9)


def test_celsius_display_6003_capability_reports_half_degree_grid_limits():
    capability = setpoint_capability(two_zone_6003(scales=("C", "C")))
    assert capability.writable is True
    assert capability.display_unit == "C"
    assert (capability.minimum, capability.maximum, capability.step) == (4.5, 33.5, 0.5)


def test_celsius_scale_without_setup_unit_uses_half_degree_grid():
    result = ThermostatProfile().encode_command(
        two_zone_6003(scales=("C", "C")), SetThermostatSetpoints("PZ1", heat=21.74)
    )
    assert result.payload["thermostatPZ1"]["heat"] == 21.5


@pytest.mark.parametrize(("label", "requested", "resolved"), [("heat", 4.45, 4.5), ("cool", 33.8, 33.5)])
def test_celsius_grid_never_rounds_past_the_reported_limits(label, requested, resolved):
    record = two_zone_6003(scales=("C", "C"))
    result = ThermostatProfile().encode_command(
        record, SetThermostatSetpoints("PZ1", **{label: requested})
    )
    assert result.payload["thermostatPZ1"][label] == resolved


@pytest.mark.parametrize("scales", [(None, None), ("F", "C"), ("F", None), ("K", "K")])
def test_6003_without_one_explicit_display_unit_keeps_setpoints_read_only(scales):
    from custom_components.aprilaire_cloud.profiles import SetThermostatMode

    record = two_zone_6003(scales=scales)
    capability = setpoint_capability(record)
    assert capability.writable is False
    assert capability.unavailable_reason == "temperature_patch_contract_unconfirmed"
    with pytest.raises(CommandNotSupportedError):
        ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", heat=21))
    # Mode control does not depend on the setpoint grid.
    assert ThermostatProfile().encode_command(
        record, SetThermostatMode("PZ1", mode="cool")
    ).payload == {"thermostatPZ1": {"mode": "cool"}}


def test_setup_unit_wins_over_zone_scale_for_the_6003_grid():
    record = two_zone_6003(setup_unit="C", scales=("F", "F"))
    result = ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", heat=21.74))
    assert result.payload["thermostatPZ1"]["heat"] == 21.5


def test_fahrenheit_display_6003_keeps_deadband_only_in_auto():
    narrow = SetThermostatSetpoints("PZ1", heat=fahrenheit(74))
    # Auto: heat 68 -> 74F with cool at 76F pushes cool to 77F on the whole-F grid.
    result = ThermostatProfile().encode_command(two_zone_6003(modes=("auto", "cool")), narrow)
    assert result.payload == {"thermostatPZ1": {"heat": 23.33, "cool": fahrenheit(77)}}
    # Heat mode: the inactive cool target is sent back unchanged.
    result = ThermostatProfile().encode_command(two_zone_6003(), narrow)
    assert result.payload == {"thermostatPZ1": {"heat": 23.33, "cool": fahrenheit(76)}}


def test_fahrenheit_display_6003_cool_change_moves_heat_down_in_auto():
    result = ThermostatProfile().encode_command(
        two_zone_6003(modes=("auto", "cool")), SetThermostatSetpoints("PZ1", cool=fahrenheit(70))
    )
    assert result.payload == {"thermostatPZ1": {"heat": fahrenheit(67), "cool": fahrenheit(70)}}


def test_celsius_companion_stays_inside_the_snapped_limits():
    # The Celsius limits sit exactly one deadband apart at both ends: cool at
    # its 10.0C minimum puts heat at 8.5C, and heat at its 32.0C maximum puts
    # cool at its 33.5C maximum.
    record = two_zone_6003(scales=("C", "C"), modes=("auto", "cool"))
    result = ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", cool=10.0))
    assert result.payload == {"thermostatPZ1": {"heat": 8.5, "cool": 10.0}}
    result = ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", heat=32.0))
    assert result.payload == {"thermostatPZ1": {"heat": 32.0, "cool": 33.5}}


def test_8920w_mode_change_to_auto_is_not_prechecked():
    # The auto precheck is 6003 behavior; the 8920W contract is unchanged.
    from custom_components.aprilaire_cloud.profiles import SetThermostatMode

    record = replace(
        thermostat("8920W", heat=fahrenheit(70), cool=fahrenheit(71)),
        device_setup={"type": "thermostat", "thermostat": {"temperatureUnit": "F"}},
    )
    assert ThermostatProfile().encode_command(
        record, SetThermostatMode("PZ1", mode="auto")
    ).payload == {"thermostatPZ1": {"mode": "auto"}}


def with_deadband(record, deadband, unit="C"):
    """Report the installer deadband the way device setup does."""
    return replace(
        record,
        device_setup={
            "type": "thermostat",
            "thermostat": {"temperatureUnit": unit, "deadband": deadband},
        },
    )


@pytest.mark.parametrize("model", ["8920W", "8920W_GS"])
def test_8920w_with_celsius_display_offers_the_half_degree_grid(model):
    # Issue 21: exact 0.5C values are stored and the app's lowest heat is 4.5C.
    capability = setpoint_capability(with_deadband(thermostat(model, cool=24), 1.66))
    assert capability.writable is True
    assert capability.display_unit == "C"
    assert (capability.minimum, capability.maximum, capability.step) == (4.5, 33.5, 0.5)


@pytest.mark.parametrize("deadband", [None, "1.66", True, 0, -1.66, 0.55, 5.55, 10])
def test_8920w_celsius_without_a_usable_deadband_stays_read_only(deadband):
    record = with_deadband(thermostat("8920W_GS", cool=24), deadband)
    if deadband == "1.66":  # Numeric strings are accepted like other readings.
        assert setpoint_capability(record).writable is True
        return
    assert setpoint_capability(record).writable is False
    with pytest.raises(CommandNotSupportedError):
        ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", heat=20.5))


def test_8920w_celsius_write_matches_the_issue_21_app_capture():
    record = with_deadband(thermostat("8920W_GS", mode="auto", heat=20.0, cool=24), 2.77)
    result = ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", heat=20.5))
    assert result.payload == {"thermostatPZ1": {"heat": 20.5, "cool": 24}}


@pytest.mark.parametrize("mode", ["auto", "heat", "cool"])
@pytest.mark.parametrize(
    ("deadband", "heat", "cool", "request_", "expected"),
    [
        # Issue 21, 5F setting: the app moved heat to 21.0 for cool at 23.5.
        (2.77, 21.5, 24, {"cool": 23.5}, {"heat": 21.0, "cool": 23.5}),
        (2.77, 20, 24, {"heat": 22}, {"heat": 22.0, "cool": 24.5}),
        (2.77, 20, 24, {"heat": 21.5}, {"heat": 21.5, "cool": 24}),
        # Issue 8, 3F setting: the app kept 1.5C.
        (1.66, 20, 24, {"heat": 22.5}, {"heat": 22.5, "cool": 24}),
        (1.66, 20, 24, {"heat": 23}, {"heat": 23.0, "cool": 24.5}),
    ],
)
def test_8920w_celsius_companion_follows_the_reported_deadband(
    mode, deadband, heat, cool, request_, expected
):
    record = with_deadband(thermostat("8920W_GS", mode=mode, heat=heat, cool=cool), deadband)
    result = ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", **request_))
    assert result.payload == {"thermostatPZ1": expected}


@pytest.mark.parametrize("model", ["8920W_GS", "8476w", "6003"])
def test_fahrenheit_companion_follows_the_reported_deadband(model):
    # Issue 21: with a 5F setting the app pushed cool to 74 for heat at 69.
    record = with_deadband(
        thermostat(model, mode="auto", heat=fahrenheit(67), cool=fahrenheit(73)), 2.77, "F"
    )
    result = ThermostatProfile().encode_command(
        record, SetThermostatSetpoints("PZ1", heat=fahrenheit(69))
    )
    assert result.payload == {"thermostatPZ1": {"heat": fahrenheit(69), "cool": fahrenheit(74)}}


@pytest.mark.parametrize("setting", range(2, 10))
def test_every_deadband_setting_resolves_on_both_grids(setting):
    from custom_components.aprilaire_cloud.profiles.thermostat import (
        _deadband_gap,
        _deadband_satisfied,
    )

    truncated = int(setting * 5 / 9 * 100 + 1e-6) / 100
    record = with_deadband(thermostat(), truncated)
    assert _deadband_gap(record, whole_fahrenheit=True) == setting
    gap = _deadband_gap(record, whole_fahrenheit=False)
    assert gap == int(setting * 5 / 9 * 2 + 1e-6) / 2
    # The raw comparison used before a 6003 enters auto also holds on whole F.
    for heat in range(40, 85):
        for apart, allowed in ((setting, True), (setting - 1, False)):
            assert _deadband_satisfied(
                int((heat - 32) * 5 / 9 * 100 + 1e-6) / 100,
                int((heat + apart - 32) * 5 / 9 * 100 + 1e-6) / 100,
                whole_fahrenheit=False,
                gap=gap,
            ) is allowed


def test_6003_auto_change_uses_the_reported_deadband():
    from custom_components.aprilaire_cloud.profiles import SetThermostatMode

    command = SetThermostatMode("PZ1", mode="auto")
    record = with_deadband(thermostat(heat=22, cool=24), 2.77)
    with pytest.raises(CommandValidationError):
        ThermostatProfile().encode_command(record, command)
    record = with_deadband(thermostat(heat=22, cool=24.5), 2.77)
    assert ThermostatProfile().encode_command(record, command).payload == {
        "thermostatPZ1": {"mode": "auto"}
    }


def test_8920w_celsius_rejects_pairs_it_cannot_separate():
    record = with_deadband(thermostat("8920W_GS", mode="auto", heat=20, cool=25), 2.77)
    with pytest.raises(CommandValidationError, match=r"at least 2\.5°C"):
        ThermostatProfile().encode_command(
            record, SetThermostatSetpoints("PZ1", heat=22, cool=24)
        )
    # Heat 31.5C would need cool at 34C, past its 33.5C maximum.
    with pytest.raises(CommandValidationError, match=r"2\.5°C deadband .* out of range"):
        ThermostatProfile().encode_command(record, SetThermostatSetpoints("PZ1", heat=31.5))
