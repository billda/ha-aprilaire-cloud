"""An adjusted setpoint pair must reach cards that ignore in-flight state updates."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

import custom_components.aprilaire_cloud as integration
from custom_components.aprilaire_cloud.const import DOMAIN
from custom_components.aprilaire_cloud.models import SocketState

from .common import (
    LOCATION_ID,
    PASSWORD,
    THERMOSTAT_DEVICE_ID,
    USERNAME,
    FakeClient,
    FakeWebSocket,
    build_device_status,
    build_thermostat_hierarchy,
    build_thermostat_settings,
    build_thermostat_setup,
    build_thermostat_status,
    build_user,
    wait_until,
)


def _settings_at(heat: float, cool: float, minute: int) -> dict:
    """Return the issue 8 8920W_GS zone shape: auto mode, `scale`, and a hold object."""
    settings = build_thermostat_settings()
    settings["asOf"] = f"2026-03-24T00:{minute:02d}:00.000Z"
    settings["thermostatPZ1"] = {
        "zone": 1,
        "mode": "auto",
        "heat": heat,
        "cool": cool,
        "fan": "auto",
        "hold": {},
        "scale": "F",
    }
    settings.pop("thermostatSZ2")
    settings.pop("thermostatSZ3")
    return settings


class _SingleZoneWebSocket(FakeWebSocket):
    """Fake WebSocket that boots a single-zone 8920W_GS at 70/75°F."""

    async def async_wait_for_initial_sync(self, wait_timeout: float) -> bool:
        """Inject the bootstrap batch."""
        setup = build_thermostat_setup()
        setup["thermostat"].pop("temperatureUnit", None)
        await self._message_callback(
            self._location_id,
            [
                setup,
                _settings_at(21.11, 23.88, 1),
                build_device_status(THERMOSTAT_DEVICE_ID, model="8920W_GS"),
                build_thermostat_status(THERMOSTAT_DEVICE_ID, zone="PZ1"),
            ],
        )
        await self._state_callback(
            SocketState(location_id=self._location_id, connected=True, initial_sync_complete=True)
        )
        return True


async def _setup(hass, monkeypatch):
    """Set up the integration and return the entry, client, and climate entity ID."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    client = FakeClient()
    client._hierarchy = build_thermostat_hierarchy()
    client.device_settings = _settings_at(21.11, 23.88, 1)
    FakeWebSocket.instances.clear()
    monkeypatch.setattr(
        integration, "AprilaireCloudApiClient", lambda username, password, session: client
    )
    monkeypatch.setattr(
        "custom_components.aprilaire_cloud.coordinator.AprilaireLocationWebSocket",
        _SingleZoneWebSocket,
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
    entity_id = next(state.entity_id for state in hass.states.async_all("climate"))
    return entry, client, entity_id


def _track_targets(hass, entity_id: str) -> list[tuple[float, float]]:
    """Record the target pair of every state update the frontend would receive."""
    seen: list[tuple[float, float]] = []

    @callback
    def _record(event) -> None:
        attributes = event.data["new_state"].attributes
        if "target_temp_low" in attributes:
            seen.append((attributes["target_temp_low"], attributes["target_temp_high"]))

    async_track_state_change_event(hass, [entity_id], _record)
    return seen


async def _set_targets(hass, entry, client, entity_id, low, high, echo) -> None:
    """Call the service as the thermostat card does and confirm it with a device echo."""
    task = hass.async_create_task(
        hass.services.async_call(
            "climate",
            "set_temperature",
            {"entity_id": entity_id, "target_temp_low": low, "target_temp_high": high},
            blocking=True,
        )
    )
    await wait_until(lambda: len(client.patched_payloads) == 1)
    await entry.runtime_data.coordinator.async_process_messages(LOCATION_ID, [echo])
    await task
    await hass.async_block_till_done()


async def test_moved_companion_is_reported_again_after_the_service_call(
    hass,
    enable_custom_integrations,
    monkeypatch,
) -> None:
    """Issue 8: the card showed 73/75 after the integration applied 73/76."""
    entry, client, entity_id = await _setup(hass, monkeypatch)
    seen = _track_targets(hass, entity_id)

    await _set_targets(hass, entry, client, entity_id, 73, 75, _settings_at(22.77, 24.44, 10))

    assert client.patched_payloads == [{"thermostatPZ1": {"heat": 22.78, "cool": 24.44}}]
    # The adjusted pair is published while the call is in flight, where the
    # card ignores it, and nothing changes afterwards on its own.
    assert seen == [(73, 76)]

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()

    assert seen == [(73, 76), (73, 76)]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_unadjusted_request_is_not_reported_twice(
    hass,
    enable_custom_integrations,
    monkeypatch,
) -> None:
    """A request sent as asked needs no extra state report."""
    entry, client, entity_id = await _setup(hass, monkeypatch)
    seen = _track_targets(hass, entity_id)

    await _set_targets(hass, entry, client, entity_id, 72, 75, _settings_at(22.22, 23.88, 10))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()

    assert client.patched_payloads == [{"thermostatPZ1": {"heat": 22.22, "cool": 23.89}}]
    assert seen == [(72, 75)]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_pending_report_is_cancelled_when_the_entry_unloads(
    hass,
    enable_custom_integrations,
    monkeypatch,
) -> None:
    """Unloading before the delayed report fires leaves no timer behind."""
    entry, client, entity_id = await _setup(hass, monkeypatch)
    seen = _track_targets(hass, entity_id)

    await _set_targets(hass, entry, client, entity_id, 73, 75, _settings_at(22.77, 24.44, 10))
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    reports_before = [pair for pair in seen if pair == (73, 76)]

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()

    assert [pair for pair in seen if pair == (73, 76)] == reports_before
