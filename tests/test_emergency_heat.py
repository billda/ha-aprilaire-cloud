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
        thermostat("8476w"),
        thermostat(mode=5, mode_key="ModeId"),
    ],
    ids=["6003", "6003_GS", "S86WMUPR", "8476w", "numeric-ModeId"],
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


async def test_emergency_heat_switch_is_registered_disabled(
    hass, enable_custom_integrations, monkeypatch
):
    """The switch exists for every 8920W zone but stays off the dashboard until enabled.

    The cloud does not say whether a system has emergency heat, and an enabled
    switch can be turned on by an area-wide action.
    """
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    import custom_components.aprilaire_cloud as integration
    from custom_components.aprilaire_cloud.const import DOMAIN

    from .common import (
        PASSWORD,
        USERNAME,
        FakeClient,
        FakeWebSocket,
        ThermostatFakeWebSocket,
        build_thermostat_hierarchy,
        build_thermostat_settings,
        build_user,
    )

    client = FakeClient()
    client._hierarchy = build_thermostat_hierarchy()
    client.device_settings = build_thermostat_settings()
    FakeWebSocket.instances.clear()
    monkeypatch.setattr(
        integration, "AprilaireCloudApiClient", lambda username, password, session: client
    )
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

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    switches = [
        entity
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if entity.domain == "switch" and entity.unique_id.endswith("_emergency_heat")
    ]
    assert switches, "an 8920W zone should register its emergency heat switch"
    for entity in switches:
        assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(entity.entity_id) is None
    # The climate entities of the same zones are enabled as before.
    climates = [
        entity
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if entity.domain == "climate"
    ]
    assert climates
    assert all(entity.disabled_by is None for entity in climates)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
