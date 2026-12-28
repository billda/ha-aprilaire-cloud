"""Thermostat-attached dehumidifier control on the 8920W (issue 23).

The payload shapes here are synthetic. They follow the contract captured from
the official app and tested on an 8920W_GS in issue 23: an on/off `mode` and a
`humiditySetpoint` under `dehumidifier` in settings, and `setPointLimits`
under `dehumidifier` in setup.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from homeassistant.components.humidifier import HumidifierAction, HumidifierDeviceClass
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.aprilaire_cloud as integration
from custom_components.aprilaire_cloud.const import DOMAIN
from custom_components.aprilaire_cloud.coordinator import AprilaireCloudDataUpdateCoordinator
from custom_components.aprilaire_cloud.humidifier import AprilaireAttachedDehumidifierEntity
from custom_components.aprilaire_cloud.models import DeviceRecord, SocketState
from custom_components.aprilaire_cloud.profiles import (
    CommandAccessError,
    CommandNotSupportedError,
    CommandType,
    CommandValidationError,
    EvidenceLevel,
    SetAttachedDehumidifierPower,
    SetAttachedDehumidifierTarget,
    get_profile,
)
from custom_components.aprilaire_cloud.state import (
    apply_device_message,
    apply_hierarchy,
    evaluate_device_support,
)

from .common import (
    LOCATION_ID,
    PASSWORD,
    THERMOSTAT_DEVICE_ID,
    USERNAME,
    FakeClient,
    FakeWebSocket,
    bootstrap_coordinator,
    build_device_status,
    build_iaq_status,
    build_thermostat_hierarchy,
    build_thermostat_setup,
    build_thermostat_status,
    build_user,
)

LIMITS = {"minHumiditySetpoint": 40, "maxHumiditySetpoint": 90}


def _messages(
    *,
    model: str = "8920W_GS",
    mode: Any = "on",
    target: Any = 50,
    limits: Any = LIMITS,
    installed: bool = True,
    equipment_status: str | None = "idle",
    humidifier: bool = False,
    service_object: dict[str, Any] | None = None,
) -> list[dict]:
    """Return a single-zone thermostat batch with an attached dehumidifier."""
    setup = build_thermostat_setup(
        humidifier_installed=humidifier, dehumidifier_installed=installed
    )
    if limits is not None:
        setup["dehumidifier"]["setPointLimits"] = limits
    dehumidifier: dict[str, Any] = {}
    if mode is not None:
        dehumidifier["mode"] = mode
    if target is not None:
        dehumidifier["humiditySetpoint"] = target
    settings: dict[str, Any] = {
        "_type": "DeviceSettings",
        "deviceId": THERMOSTAT_DEVICE_ID,
        "asOf": "2026-03-24T00:00:01.000Z",
        "thermostatPZ1": {
            "mode": "cool",
            "heat": 20,
            "cool": 24,
            "fan": "auto",
            "holdType": "permanent",
        },
    }
    if installed:
        settings["dehumidifier"] = dehumidifier
    if humidifier:
        settings["humidifier"] = {"mode": "on", "humiditySetpoint": 40}
    messages = [
        build_device_status(THERMOSTAT_DEVICE_ID, model=model),
        setup,
        settings,
        build_thermostat_status(zone="PZ1"),
    ]
    if installed and equipment_status is not None:
        status = build_iaq_status(message_type="DehumidifierStatus", status=equipment_status)
        if service_object is not None:
            # The shape an 8920W_GS reports (issue 23): `service`, no `filterService`.
            del status["filterService"]
            status["service"] = service_object
        messages.append(status)
    return messages


def _record(**kwargs: Any) -> DeviceRecord:
    _, devices, _ = apply_hierarchy(build_thermostat_hierarchy(), {})
    record = devices[THERMOSTAT_DEVICE_ID]
    for message in _messages(**kwargs):
        record = evaluate_device_support(apply_device_message(record, message))
    assert record.supported
    return record


def _profile(record: DeviceRecord):
    profile = get_profile(record.profile_key)
    assert profile is not None
    return profile


# --------------------------------------------------------------------------
# Profile: normalization, gating, and the captured payloads
# --------------------------------------------------------------------------


def test_captured_contract_is_normalized_and_offered() -> None:
    """The issue 23 configuration gets one entity and both commands."""
    record = _record()
    profile = _profile(record)
    state = profile.normalize(record).attached_dehumidifier
    capabilities = profile.capabilities(record)

    assert state is not None
    assert (state.mode, state.target_humidity) == ("on", 50)
    assert (state.min_target, state.max_target) == (40, 90)
    assert state.equipment_status == "idle"
    # With no humidity sensor of its own it reports the sole zone's reading.
    assert state.current_humidity == 45
    assert capabilities.entities.humidifier_keys == ("attached_dehumidifier",)
    assert "dehumidifier" in capabilities.optional_equipment

    power = capabilities.commands[CommandType.ATTACHED_DEHUMIDIFIER_POWER]
    target = capabilities.commands[CommandType.ATTACHED_DEHUMIDIFIER_TARGET]
    assert power.writable is True
    assert target.writable is True
    assert power.evidence is EvidenceLevel.CAPTURED
    assert target.evidence is EvidenceLevel.CAPTURED
    assert (target.minimum, target.maximum, target.step, target.unit) == (40, 90, 1, "%RH")


@pytest.mark.parametrize(
    ("command", "payload"),
    [
        (SetAttachedDehumidifierTarget(humidity=55), {"dehumidifier": {"humiditySetpoint": 55}}),
        (SetAttachedDehumidifierPower(enabled=False), {"dehumidifier": {"mode": "off"}}),
        (SetAttachedDehumidifierPower(enabled=True), {"dehumidifier": {"mode": "on"}}),
    ],
)
def test_commands_encode_exactly_the_captured_payloads(command, payload) -> None:
    """Writes are the three requests captured from the official app."""
    record = _record()

    assert _profile(record).encode_command(record, command).payload == payload


@pytest.mark.parametrize("humidity", [40, 90])
def test_target_accepts_the_reported_limits(humidity) -> None:
    """Both reported limits are valid targets."""
    record = _record()

    assert _profile(record).encode_command(
        record, SetAttachedDehumidifierTarget(humidity=humidity)
    ).payload == {"dehumidifier": {"humiditySetpoint": humidity}}


@pytest.mark.parametrize("humidity", [39, 91, 0, 100, 50.5, float("nan")])
def test_target_outside_the_reported_limits_is_never_sent(humidity) -> None:
    """Out-of-range and fractional targets are refused before any request."""
    record = _record()

    with pytest.raises(CommandValidationError):
        _profile(record).encode_command(
            record, SetAttachedDehumidifierTarget(humidity=humidity)
        )


@pytest.mark.parametrize(
    "model", ["6003", "6003_GS", "S86WMUPR", "8476w", "8920", "unverified"]
)
def test_other_models_get_no_control(model) -> None:
    """Only the exact 8920W models share the captured contract."""
    record = _record(model=model)
    profile = _profile(record)
    capabilities = profile.capabilities(record)

    assert "attached_dehumidifier" not in capabilities.entities.humidifier_keys
    assert capabilities.commands[CommandType.ATTACHED_DEHUMIDIFIER_POWER].writable is False
    assert capabilities.commands[CommandType.ATTACHED_DEHUMIDIFIER_TARGET].writable is False
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetAttachedDehumidifierPower(enabled=False))
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetAttachedDehumidifierTarget(humidity=50))


@pytest.mark.parametrize("model", ["8920W", "8920W_GS"])
def test_both_8920w_models_are_offered(model) -> None:
    """The 8920W and 8920W_GS are treated as one contract, as for other writes."""
    record = _record(model=model)

    assert _profile(record).capabilities(record).entities.humidifier_keys == (
        "attached_dehumidifier",
    )


@pytest.mark.parametrize("mode", [None, "auto", "", 1, True])
def test_unknown_mode_gets_no_entity_and_no_power_write(mode) -> None:
    """Power is offered only for the on/off mode that was captured."""
    record = _record(mode=mode)
    profile = _profile(record)
    capabilities = profile.capabilities(record)

    assert capabilities.entities.humidifier_keys == ()
    assert capabilities.commands[CommandType.ATTACHED_DEHUMIDIFIER_POWER].writable is False
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetAttachedDehumidifierPower(enabled=True))


@pytest.mark.parametrize(
    "limits",
    [
        None,
        {},
        {"minHumiditySetpoint": 40},
        {"maxHumiditySetpoint": 90},
        {"minHumiditySetpoint": 90, "maxHumiditySetpoint": 40},
        {"minHumiditySetpoint": 40, "maxHumiditySetpoint": 40},
        {"minHumiditySetpoint": 0, "maxHumiditySetpoint": 90},
        {"minHumiditySetpoint": 40, "maxHumiditySetpoint": 101},
        {"minHumiditySetpoint": "low", "maxHumiditySetpoint": "high"},
        "40-90",
    ],
)
def test_missing_or_invalid_limits_get_no_entity_and_no_target_write(limits) -> None:
    """No limit is assumed: without reported limits no target is ever sent."""
    record = _record(limits=limits)
    profile = _profile(record)
    capabilities = profile.capabilities(record)
    target = capabilities.commands[CommandType.ATTACHED_DEHUMIDIFIER_TARGET]

    assert capabilities.entities.humidifier_keys == ()
    assert target.writable is False
    assert (target.minimum, target.maximum) == (None, None)
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetAttachedDehumidifierTarget(humidity=50))


def test_missing_target_gets_no_entity() -> None:
    """A dehumidifier that reports no setpoint is not offered as a control."""
    record = _record(target=None)
    profile = _profile(record)

    assert profile.capabilities(record).entities.humidifier_keys == ()
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetAttachedDehumidifierTarget(humidity=50))


def test_not_installed_dehumidifier_is_absent() -> None:
    """Nothing is created when setup does not report a dehumidifier."""
    record = _record(installed=False)
    profile = _profile(record)

    assert profile.normalize(record).attached_dehumidifier is None
    assert profile.capabilities(record).entities.humidifier_keys == ()
    with pytest.raises(CommandNotSupportedError):
        profile.encode_command(record, SetAttachedDehumidifierPower(enabled=False))


def test_read_only_access_shows_state_but_never_writes() -> None:
    """A shared account sees the dehumidifier and cannot change it."""
    record = _record()
    record = replace(record, hierarchy=replace(record.hierarchy, access="read"))
    profile = _profile(record)
    capabilities = profile.capabilities(record)

    assert capabilities.entities.humidifier_keys == ("attached_dehumidifier",)
    for command_type in (
        CommandType.ATTACHED_DEHUMIDIFIER_POWER,
        CommandType.ATTACHED_DEHUMIDIFIER_TARGET,
    ):
        assert capabilities.commands[command_type].writable is False
        assert capabilities.commands[command_type].unavailable_reason == (
            "account_access_read_only"
        )
    with pytest.raises(CommandAccessError):
        profile.encode_command(record, SetAttachedDehumidifierPower(enabled=False))


def test_attached_humidifier_and_dehumidifier_coexist() -> None:
    """A thermostat with both gets both entities, and each keeps its own limits."""
    record = _record(humidifier=True)
    profile = _profile(record)
    capabilities = profile.capabilities(record)

    assert capabilities.entities.humidifier_keys == (
        "attached_humidifier",
        "attached_dehumidifier",
    )
    humidifier_target = capabilities.commands[CommandType.ATTACHED_HUMIDIFIER_TARGET]
    assert (humidifier_target.minimum, humidifier_target.maximum) == (10, 50)
    assert profile.encode_command(
        record, SetAttachedDehumidifierTarget(humidity=60)
    ).payload == {"dehumidifier": {"humiditySetpoint": 60}}


def test_confirmation_compares_the_reported_mode_and_target() -> None:
    """A write is confirmed only by the value the thermostat reports back."""
    record = _record()
    profile = _profile(record)

    assert profile.command_confirmed(record, SetAttachedDehumidifierPower(enabled=True))
    assert not profile.command_confirmed(record, SetAttachedDehumidifierPower(enabled=False))
    assert profile.command_confirmed(record, SetAttachedDehumidifierTarget(humidity=50))
    assert not profile.command_confirmed(record, SetAttachedDehumidifierTarget(humidity=55))
    # A value that is only pending locally is not a confirmation.
    pending = replace(
        record, pending_device_settings={"dehumidifier": {"humiditySetpoint": 55}}
    )
    assert not profile.command_confirmed(pending, SetAttachedDehumidifierTarget(humidity=55))
    # A mismatch is inconclusive, not a rejection: the echo timing is unmeasured.
    assert not profile.mismatch_is_rejection(
        SetAttachedDehumidifierTarget(humidity=55), record=record
    )


def test_status_and_service_match_the_dehumidifier_status_sensors() -> None:
    """The entity reads the same normalized status as the existing sensors."""
    record = _record(equipment_status="dehumidifying")
    normalized = _profile(record).normalize(record)
    state = normalized.attached_dehumidifier
    iaq = normalized.iaq["dehumidifier"]

    assert state is not None
    assert state.equipment_status == iaq.status == "dehumidifying"
    assert state.service_remaining == iaq.service_remaining == 80
    assert state.needs_service is iaq.needs_service is False


def test_service_object_reported_by_the_8920w_gs_is_read() -> None:
    """Issue 23: the unit reports `service`, and both entity and sensor use it."""
    record = _record(service_object={"needsService": True, "remaining": 12})
    profile = _profile(record)
    normalized = profile.normalize(record)
    state = normalized.attached_dehumidifier

    assert state is not None
    assert (state.service_remaining, state.needs_service) == (12, True)
    assert normalized.iaq["dehumidifier"].service_remaining == 12
    assert "iaq_dehumidifier_service_remaining" in (
        profile.capabilities(record).entities.dynamic_sensor_keys
    )


def test_malformed_service_object_is_ignored() -> None:
    """A `service` value that is not an object creates nothing."""
    record = _record(service_object="soon")  # type: ignore[arg-type]
    profile = _profile(record)
    state = profile.normalize(record).attached_dehumidifier

    assert state is not None
    assert (state.service_remaining, state.needs_service) == (None, None)
    assert "iaq_dehumidifier_service_remaining" not in (
        profile.capabilities(record).entities.dynamic_sensor_keys
    )


def test_off_state_keeps_the_entity_and_shows_no_target() -> None:
    """Issue 23: while off the cloud reports a setpoint of 0, which is not a target."""
    record = _record(mode="off", target=0, equipment_status="off")
    profile = _profile(record)
    state = profile.normalize(record).attached_dehumidifier
    capabilities = profile.capabilities(record)

    assert state is not None
    assert state.mode == "off"
    assert state.target_reported is True
    assert state.target_humidity is None
    assert capabilities.entities.humidifier_keys == ("attached_dehumidifier",)
    target = capabilities.commands[CommandType.ATTACHED_DEHUMIDIFIER_TARGET]
    assert (target.minimum, target.maximum) == (40, 90)
    # Power is still offered, so the dehumidifier can be turned back on.
    assert profile.encode_command(
        record, SetAttachedDehumidifierPower(enabled=True)
    ).payload == {"dehumidifier": {"mode": "on"}}


def test_target_is_not_sent_while_the_dehumidifier_is_off() -> None:
    """A target write in the off state is untested, so it is refused locally."""
    record = _record(mode="off", target=0)

    with pytest.raises(CommandValidationError, match="turn it on before setting a target"):
        _profile(record).encode_command(record, SetAttachedDehumidifierTarget(humidity=50))


@pytest.mark.parametrize("target", [0, 39, 91, 150])
def test_reported_setpoint_outside_the_limits_is_not_shown_as_a_target(target) -> None:
    """Only a value inside the reported limits is presented as the target."""
    record = _record(target=target)
    state = _profile(record).normalize(record).attached_dehumidifier

    assert state is not None
    assert state.target_humidity is None
    assert state.target_reported is True


def test_without_a_status_payload_nothing_is_invented() -> None:
    """Settings alone give mode and target; status and service stay unknown."""
    record = _record(equipment_status=None)
    state = _profile(record).normalize(record).attached_dehumidifier

    assert state is not None
    assert (state.mode, state.target_humidity) == ("on", 50)
    assert state.equipment_status is None
    assert state.service_remaining is None
    assert state.needs_service is None


# --------------------------------------------------------------------------
# Entity and end-to-end writes
# --------------------------------------------------------------------------


class _DehumidifierWebSocket(FakeWebSocket):
    """Boot a single-zone 8920W_GS with an attached dehumidifier."""

    async def async_wait_for_initial_sync(self, wait_timeout: float) -> bool:
        await self._message_callback(self._location_id, _messages())
        await self._state_callback(
            SocketState(location_id=self._location_id, connected=True, initial_sync_complete=True)
        )
        return True


def _settings_from_messages(**kwargs: Any) -> dict:
    return next(m for m in _messages(**kwargs) if m["_type"] == "DeviceSettings")


async def _coordinator(hass, monkeypatch) -> tuple[AprilaireCloudDataUpdateCoordinator, FakeClient]:
    client = FakeClient()
    client._hierarchy = build_thermostat_hierarchy()
    client.device_settings = _settings_from_messages()
    monkeypatch.setattr(
        "custom_components.aprilaire_cloud.coordinator.AprilaireLocationWebSocket",
        _DehumidifierWebSocket,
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
    return coordinator, client


async def _report(coordinator, minute: int, **dehumidifier: Any) -> None:
    """Deliver a newer settings message as the thermostat would report it."""
    settings = _settings_from_messages()
    settings["asOf"] = f"2026-03-24T00:{minute:02d}:00.000Z"
    settings["dehumidifier"].update(dehumidifier)
    await coordinator.async_process_messages(LOCATION_ID, [settings])


async def test_entity_reports_the_dehumidifier_state(
    hass, enable_custom_integrations, monkeypatch
) -> None:
    """The entity shows mode, target, limits, and understood status only."""
    coordinator, _client = await _coordinator(hass, monkeypatch)
    entity = AprilaireAttachedDehumidifierEntity(coordinator, THERMOSTAT_DEVICE_ID)

    assert entity.unique_id == f"{THERMOSTAT_DEVICE_ID}_attached_dehumidifier"
    assert entity.device_class is HumidifierDeviceClass.DEHUMIDIFIER
    assert (entity.min_humidity, entity.max_humidity) == (40, 90)
    assert entity.is_on is True
    assert entity.target_humidity == 50
    assert entity.current_humidity == 45
    assert entity.action is HumidifierAction.IDLE
    assert entity.extra_state_attributes == {
        "equipment_status": "idle",
        "service_remaining": 80,
        "needs_service": False,
    }

    for minute, (status, action) in enumerate(
        (
            ("dehumidifying", HumidifierAction.DRYING),
            ("active", HumidifierAction.DRYING),
            ("inactive", HumidifierAction.IDLE),
            ("eq-wait", HumidifierAction.IDLE),
            ("something-new", None),
        ),
        start=20,
    ):
        message = build_iaq_status(message_type="DehumidifierStatus", status=status)
        message["asOf"] = f"2026-03-24T00:{minute}:00.000Z"
        await coordinator.async_process_messages(LOCATION_ID, [message])
        assert entity.action is action, status

    # Off as the 8920W_GS reports it: mode off and a setpoint of 0.
    await _report(coordinator, 40, mode="off", humiditySetpoint=0)
    assert entity.is_on is False
    assert entity.action is HumidifierAction.OFF
    assert entity.target_humidity is None
    assert (entity.min_humidity, entity.max_humidity) == (40, 90)


async def test_entity_refuses_a_target_while_off_and_recovers_when_turned_on(
    hass, enable_custom_integrations, monkeypatch
) -> None:
    """Off, a target is refused with no request; on, the thermostat's value is shown."""
    coordinator, client = await _coordinator(hass, monkeypatch)
    entity = AprilaireAttachedDehumidifierEntity(coordinator, THERMOSTAT_DEVICE_ID)
    await _report(coordinator, 10, mode="off", humiditySetpoint=0)

    with pytest.raises(HomeAssistantError) as raised:
        await entity.async_set_humidity(50)

    assert raised.value.translation_key == "request_refused"
    assert "turn it on" in raised.value.translation_placeholders["reason"]
    assert client.patched_payloads == []

    turn_on = asyncio.create_task(entity.async_turn_on())
    await asyncio.wait_for(client.patch_started.wait(), timeout=1)
    # The tested thermostat comes back on at its minimum, not the earlier target.
    await _report(coordinator, 11, mode="on", humiditySetpoint=40)
    await asyncio.wait_for(turn_on, timeout=1)

    assert client.patched_payloads == [{"dehumidifier": {"mode": "on"}}]
    assert entity.is_on is True
    assert entity.target_humidity == 40


async def test_entity_writes_reach_the_cloud_as_the_captured_requests(
    hass, enable_custom_integrations, monkeypatch
) -> None:
    """Service calls send the captured payloads and are confirmed by the echo."""
    coordinator, client = await _coordinator(hass, monkeypatch)
    entity = AprilaireAttachedDehumidifierEntity(coordinator, THERMOSTAT_DEVICE_ID)

    async def call_and_confirm(call, minute: int, **echo: Any) -> None:
        task = asyncio.create_task(call)
        await asyncio.wait_for(client.patch_started.wait(), timeout=1)
        client.patch_started.clear()
        await _report(coordinator, minute, **echo)
        await asyncio.wait_for(task, timeout=1)

    await call_and_confirm(entity.async_set_humidity(55), 10, humiditySetpoint=55)
    assert entity.target_humidity == 55
    await call_and_confirm(entity.async_turn_off(), 11, humiditySetpoint=55, mode="off")
    assert entity.is_on is False
    await call_and_confirm(entity.async_turn_on(), 12, humiditySetpoint=55, mode="on")
    assert entity.is_on is True

    assert client.patched_payloads == [
        {"dehumidifier": {"humiditySetpoint": 55}},
        {"dehumidifier": {"mode": "off"}},
        {"dehumidifier": {"mode": "on"}},
    ]


async def test_entity_refuses_an_out_of_range_target_without_a_request(
    hass, enable_custom_integrations, monkeypatch
) -> None:
    """A target outside the reported limits is a readable error and no request."""
    coordinator, client = await _coordinator(hass, monkeypatch)
    entity = AprilaireAttachedDehumidifierEntity(coordinator, THERMOSTAT_DEVICE_ID)

    with pytest.raises(HomeAssistantError) as raised:
        await entity.async_set_humidity(95)

    assert raised.value.translation_key == "request_refused"
    assert client.patched_payloads == []
    assert entity.target_humidity == 50


async def test_setup_registers_the_attached_dehumidifier_entity(
    hass, enable_custom_integrations, monkeypatch
) -> None:
    """A full config-entry setup creates the entity on the humidifier platform."""
    client = FakeClient()
    client._hierarchy = build_thermostat_hierarchy()
    client.device_settings = _settings_from_messages()
    FakeWebSocket.instances.clear()
    monkeypatch.setattr(
        integration, "AprilaireCloudApiClient", lambda username, password, session: client
    )
    monkeypatch.setattr(
        "custom_components.aprilaire_cloud.coordinator.AprilaireLocationWebSocket",
        _DehumidifierWebSocket,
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
    entity_id = registry.async_get_entity_id(
        "humidifier", DOMAIN, f"{THERMOSTAT_DEVICE_ID}_attached_dehumidifier"
    )
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == "on"
    assert state.attributes["humidity"] == 50
    assert (state.attributes["min_humidity"], state.attributes["max_humidity"]) == (40, 90)
    assert state.attributes["device_class"] == "dehumidifier"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_attached_humidifier_reads_equipment_wait_as_idle(
    hass, enable_custom_integrations, monkeypatch
) -> None:
    """The shared equipment-wait status means not running for the humidifier too."""
    from custom_components.aprilaire_cloud.humidifier import AprilaireAttachedHumidifierEntity

    coordinator, _client = await _coordinator(hass, monkeypatch)
    messages = [
        message
        for message in _messages(humidifier=True)
        if message["_type"] in {"DeviceSetup", "DeviceSettings"}
    ]
    for message in messages:
        message["asOf"] = "2026-03-24T00:10:00.000Z"
    status = build_iaq_status(message_type="HumidifierStatus", status="eq-wait")
    status["asOf"] = "2026-03-24T00:10:00.000Z"
    await coordinator.async_process_messages(LOCATION_ID, [*messages, status])

    entity = AprilaireAttachedHumidifierEntity(coordinator, THERMOSTAT_DEVICE_ID)

    assert entity.is_on is True
    assert entity.extra_state_attributes["equipment_status"] == "eq-wait"
    assert entity.action is HumidifierAction.IDLE
