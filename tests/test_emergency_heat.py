"""Emergency heat writes on the 8920W string mode contract (issue 24).

An 8920W_GS (firmware 3.04.6) reporter sent `{"thermostatPZ1": {"mode": "eheat"}}`
and `"heat"` and saw the wall unit and the settings echo follow both ways.
"""

import pytest

from custom_components.aprilaire_cloud.models import DeviceRecord, HierarchyDevice
from custom_components.aprilaire_cloud.profiles import (
    CommandNotSupportedError,
    CommandType,
    SetThermostatMode,
)
from custom_components.aprilaire_cloud.profiles.thermostat import ThermostatProfile


def thermostat(model="8920W_GS", mode="heat", access="manage", mode_key="mode"):
    return DeviceRecord(
        hierarchy=HierarchyDevice("device-one", "location-one", "Synthetic", access=access),
        device_status={"model": model},
        device_settings={
            "thermostatPZ1": {mode_key: mode, "fan": "auto", "heat": 20.0, "cool": 24.0}
        },
        device_setup={"type": "thermostat", "thermostat": {"temperatureUnit": "C"}},
        profile_key="thermostat",
        supported=True,
    )


@pytest.mark.parametrize("model", ["8920W", "8920W_GS"])
def test_8920w_offers_emergency_heat_switch_and_mode(model):
    profile = ThermostatProfile()
    capabilities = profile.capabilities(thermostat(model))
    assert capabilities.entities.switch_keys == ("thermostat_pz1_emergency_heat",)
    mode = capabilities.commands[CommandType.THERMOSTAT_MODE]
    assert "emergency-heat" in mode.allowed_values


def test_emergency_heat_encodes_as_the_vendor_eheat_token():
    profile = ThermostatProfile()
    record = thermostat()
    assert profile.encode_command(
        record, SetThermostatMode("PZ1", mode="emergency-heat")
    ).payload == {"thermostatPZ1": {"mode": "eheat"}}
    assert profile.encode_command(
        record, SetThermostatMode("PZ1", mode="heat")
    ).payload == {"thermostatPZ1": {"mode": "heat"}}


def test_emergency_heat_write_is_confirmed_by_the_eheat_echo():
    profile = ThermostatProfile()
    command = SetThermostatMode("PZ1", mode="emergency-heat")
    assert profile.command_confirmed(thermostat(mode="eheat"), command)
    assert not profile.command_confirmed(thermostat(mode="heat"), command)


@pytest.mark.parametrize(
    "record",
    [
        thermostat("6003"),
        thermostat("6003_GS"),
        thermostat("S86WMUPR"),
        thermostat(mode=5, mode_key="ModeId"),
    ],
    ids=["6003", "6003_GS", "S86WMUPR", "numeric-ModeId"],
)
def test_emergency_heat_is_not_offered_without_the_confirmed_contract(record):
    profile = ThermostatProfile()
    capabilities = profile.capabilities(record)
    assert capabilities.entities.switch_keys == ()
    mode = capabilities.commands[CommandType.THERMOSTAT_MODE]
    assert "emergency-heat" not in mode.allowed_values
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetThermostatMode("PZ1", mode="emergency-heat"))


def test_read_only_access_gets_no_emergency_heat_switch():
    capabilities = ThermostatProfile().capabilities(thermostat(access="view"))
    assert capabilities.entities.switch_keys == ()
