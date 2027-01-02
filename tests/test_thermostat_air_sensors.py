"""Outdoor, return-air, and leaving-air sensors (issue 29).

Sensor lists follow an 8920W_GS capture and a two-zone 6003 report. Readings
are in Celsius; identifiers are synthetic.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.aprilaire_cloud as integration
from custom_components.aprilaire_cloud.const import DOMAIN
from custom_components.aprilaire_cloud.models import DeviceRecord, HierarchyDevice, SocketState
from custom_components.aprilaire_cloud.profiles.thermostat import (
    ThermostatProfile,
    thermostat_status_key_for_zone,
)

from .common import (
    LOCATION_ID,
    PASSWORD,
    THERMOSTAT_DEVICE_ID,
    USERNAME,
    FakeClient,
    FakeWebSocket,
    build_device_status,
    build_thermostat_hierarchy,
    build_user,
)

AIR_KEYS = ("outdoor_temperature", "return_air_temperature", "leaving_air_temperature")
ZONES = {"PZ1": 1, "SZ2": 2}


def _sensor(kind: str, reading: float, status: str = "reporting") -> dict:
    return {
        "type": kind,
        "reading": reading,
        "status": status,
        "isControlling": kind in {"control", "internal"},
        "isWireless": False,
    }


def _8920w_sensors() -> dict[str, list[dict]]:
    return {
        "PZ1": [
            _sensor("control", 22.77),
            _sensor("internal", 22.22),
            _sensor("outdoor", 20.55),
            _sensor("return-air", 22.22),
            _sensor("leaving-air", 21.11),
        ]
    }


def _6003_sensors() -> dict[str, list[dict]]:
    return {
        zone: [
            _sensor("control", indoor),
            _sensor("internal", indoor),
            _sensor("outdoor", 5.5),
            _sensor("leaving-air", 21.5),
        ]
        for zone, indoor in (("PZ1", 23.5), ("SZ2", 19.5))
    }


def _settings(zones) -> dict:
    return {
        f"thermostat{zone}": {"mode": "heat", "fan": "auto", "heat": 20, "cool": 24, "scale": "F"}
        for zone in zones
    }


def _status(zone: str, sensors: list[dict]) -> dict:
    return {
        "_type": "ThermostatStatus",
        "deviceId": THERMOSTAT_DEVICE_ID,
        "asOf": "2026-03-24T00:00:03.000Z",
        "zone": ZONES[zone],
        "tempSensors": sensors,
    }


def _record(model: str, sensors: dict[str, list[dict]]) -> DeviceRecord:
    return DeviceRecord(
        hierarchy=HierarchyDevice("device-one", "location-one", "Synthetic", access="manage"),
        device_status={"model": model},
        device_settings=_settings(sensors),
        device_setup={"type": "thermostat", "thermostat": {}},
        status_payloads={
            thermostat_status_key_for_zone(zone): _status(zone, listed)
            for zone, listed in sensors.items()
        },
        profile_key="thermostat",
        supported=True,
    )


def _air_keys(record: DeviceRecord) -> list[str]:
    keys = ThermostatProfile().capabilities(record).entities.dynamic_sensor_keys
    return [key for key in keys if key.endswith(AIR_KEYS)]


def _readings(record: DeviceRecord) -> dict[str, float | None]:
    return ThermostatProfile().normalize(record).air_temperatures


def test_one_zone_8920w_reports_all_three() -> None:
    record = _record("8920W_GS", _8920w_sensors())
    assert _air_keys(record) == list(AIR_KEYS)
    assert _readings(record) == dict(zip(AIR_KEYS, (20.55, 22.22, 21.11), strict=True))


def test_two_zone_6003_gets_one_sensor_per_device() -> None:
    record = _record("6003", _6003_sensors())
    assert _air_keys(record) == ["outdoor_temperature", "leaving_air_temperature"]
    assert _readings(record) == {"outdoor_temperature": 5.5, "leaving_air_temperature": 21.5}
    zones = ThermostatProfile().normalize(record).zones
    assert [zone.current_temperature for zone in zones.values()] == [23.5, 19.5]


@pytest.mark.parametrize(
    ("pz1", "sz2", "expected"),
    [
        # Reported on a two-zone 6003 cooling down after heating (PR 30).
        ((34.5, "2027-01-02T18:46:28.000Z"), (30.5, "2027-01-02T18:47:45.000Z"), 30.5),
        ((34.5, "2027-01-02T18:47:45.000Z"), (30.5, "2027-01-02T18:46:28.000Z"), 34.5),
        ((34.5, None), (30.5, "2027-01-02T18:47:45.000Z"), 30.5),
    ],
)
def test_the_newest_zone_status_supplies_the_reading(pz1, sz2, expected) -> None:
    sensors = _6003_sensors()
    record = _record("6003", sensors)
    payloads = {}
    for zone, (reading, as_of) in (("PZ1", pz1), ("SZ2", sz2)):
        sensors[zone][3] = _sensor("leaving-air", reading)
        payloads[thermostat_status_key_for_zone(zone)] = {
            **_status(zone, sensors[zone]),
            "asOf": as_of,
        }
    record = replace(record, status_payloads=payloads)
    assert _readings(record)["leaving_air_temperature"] == expected


def test_a_sensor_that_is_not_reporting_has_no_value() -> None:
    sensors = _6003_sensors()
    sensors["PZ1"][3] = _sensor("leaving-air", 99, "missing")
    # The other zone still reports the shared probe.
    assert _readings(_record("6003", sensors))["leaving_air_temperature"] == 21.5
    sensors["SZ2"][3] = _sensor("leaving-air", 99, "missing")
    record = _record("6003", sensors)
    assert _readings(record)["leaving_air_temperature"] is None
    assert "leaving_air_temperature" in _air_keys(record)


@pytest.mark.parametrize("listed", [None, "invalid", [], ["invalid"], [{"reading": 20}]])
def test_unlisted_sensors_are_not_created(listed) -> None:
    record = _record("8920W_GS", {"PZ1": listed})
    assert _air_keys(record) == []
    assert _readings(record) == {}


def test_a_flat_outdoor_reading_keeps_its_zone_sensor() -> None:
    record = _record("8920W_GS", _8920w_sensors())
    key = next(iter(record.status_payloads))
    status = {**record.status_payloads[key], "outdoorTemperature": 20.5}
    record = replace(record, status_payloads={key: status})
    assert _air_keys(record) == ["thermostat_pz1_outdoor_temperature", *AIR_KEYS[1:]]


async def _set_up(hass, monkeypatch, model: str, sensors: dict[str, list[dict]]):
    """Set up the integration in a Fahrenheit Home Assistant."""
    messages = [
        build_device_status(THERMOSTAT_DEVICE_ID, model=model),
        {
            "_type": "DeviceSetup",
            "deviceId": THERMOSTAT_DEVICE_ID,
            "asOf": "2026-03-24T00:00:02.000Z",
            "type": "thermostat",
            "thermostat": {},
        },
        {
            "_type": "DeviceSettings",
            "deviceId": THERMOSTAT_DEVICE_ID,
            "asOf": "2026-03-24T00:00:01.000Z",
            **_settings(sensors),
        },
        *(_status(zone, listed) for zone, listed in sensors.items()),
    ]

    class AirSensorWebSocket(FakeWebSocket):
        async def async_wait_for_initial_sync(self, wait_timeout: float) -> bool:
            await self._message_callback(self._location_id, messages)
            await self._state_callback(
                SocketState(
                    location_id=self._location_id, connected=True, initial_sync_complete=True
                )
            )
            return True

    hass.config.units = US_CUSTOMARY_SYSTEM
    client = FakeClient()
    client._hierarchy = build_thermostat_hierarchy()
    client.device_settings = messages[2]
    FakeWebSocket.instances.clear()
    monkeypatch.setattr(
        integration, "AprilaireCloudApiClient", lambda username, password, session: client
    )
    monkeypatch.setattr(
        "custom_components.aprilaire_cloud.coordinator.AprilaireLocationWebSocket",
        AirSensorWebSocket,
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
    return [
        item
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if item.unique_id.endswith(AIR_KEYS)
    ]


async def test_home_assistant_shows_one_entity_per_device(
    hass, monkeypatch, enable_custom_integrations
) -> None:
    entities = await _set_up(hass, monkeypatch, "6003", _6003_sensors())
    assert {item.unique_id: hass.states.get(item.entity_id).state for item in entities} == {
        f"{THERMOSTAT_DEVICE_ID}_outdoor_temperature": "41.9",
        f"{THERMOSTAT_DEVICE_ID}_leaving_air_temperature": "70.7",
    }
    assert {item.original_name for item in entities} == {
        "Outdoor temperature",
        "Leaving air temperature",
    }


async def test_a_sensor_that_stops_reporting_becomes_unknown(
    hass, monkeypatch, enable_custom_integrations
) -> None:
    sensors = _8920w_sensors()
    entities = await _set_up(hass, monkeypatch, "8920W_GS", sensors)
    by_id = {item.unique_id: item.entity_id for item in entities}
    assert len(by_id) == 3
    leaving = by_id[f"{THERMOSTAT_DEVICE_ID}_leaving_air_temperature"]
    state = hass.states.get(leaving)
    assert float(state.state) == pytest.approx(70, abs=0.01)
    assert state.attributes["state_class"] == "measurement"

    sensors["PZ1"][4] = _sensor("leaving-air", 0, "missing")
    update = {**_status("PZ1", sensors["PZ1"]), "asOf": "2026-03-24T00:01:00.000Z"}
    await FakeWebSocket.instances[LOCATION_ID].push_messages([update])
    await hass.async_block_till_done()
    assert hass.states.get(leaving).state == "unknown"


async def test_an_unconfirmed_unit_has_no_value(
    hass, monkeypatch, enable_custom_integrations
) -> None:
    entities = await _set_up(hass, monkeypatch, "unverified", _8920w_sensors())
    assert len(entities) == 3
    assert {hass.states.get(item.entity_id).state for item in entities} == {"unknown"}
