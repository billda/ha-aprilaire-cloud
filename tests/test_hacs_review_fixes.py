"""Regression tests for the defects found in the HACS default-repository review.

Each test reproduces one reported failure: the plain-text password field, the
optimistic value left behind when a write fails on token renewal, and the
endless login loop after the stored password is rejected.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from botocore.exceptions import ClientError
from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import TextSelector, TextSelectorType
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.aprilaire_cloud.vendor.auth as auth_module
import custom_components.aprilaire_cloud.vendor.websocket as websocket_module
from custom_components.aprilaire_cloud.const import DOMAIN
from custom_components.aprilaire_cloud.coordinator import AprilaireCloudDataUpdateCoordinator
from custom_components.aprilaire_cloud.models import SocketState
from custom_components.aprilaire_cloud.profiles import SetDehumidifierPower, SetDehumidifierTarget
from custom_components.aprilaire_cloud.switch import AprilaireDehumidifierPowerSwitch
from custom_components.aprilaire_cloud.vendor import (
    AprilaireCloudAuthenticationProtocolError,
    AprilaireCloudAuthenticationTransientError,
    AprilaireCloudCommunicationError,
    AprilaireCloudInvalidCredentialsError,
)
from custom_components.aprilaire_cloud.vendor.auth import AuthOperation, CognitoAuthProvider
from custom_components.aprilaire_cloud.vendor.websocket import AprilaireLocationWebSocket

from .common import (
    DEVICE_ID,
    LOCATION_ID,
    PASSWORD,
    USER_ID,
    USERNAME,
    FakeClient,
    FakeWebSocket,
    bootstrap_coordinator,
    build_device_settings,
    build_user,
)

# --------------------------------------------------------------------------
# 1. Password field
# --------------------------------------------------------------------------


def _password_selector(result: dict[str, Any]) -> Any:
    """Return the validator the form uses for the password field."""
    schema = result["data_schema"].schema
    return next(value for key, value in schema.items() if key == CONF_PASSWORD)


@pytest.mark.parametrize(
    ("source", "step_id"),
    [
        (config_entries.SOURCE_USER, "user"),
        (config_entries.SOURCE_REAUTH, "reauth_confirm"),
        (config_entries.SOURCE_RECONFIGURE, "reconfigure"),
    ],
)
async def test_password_is_masked_in_every_credentials_form(
    hass, enable_custom_integrations, source, step_id
) -> None:
    """Setup, reauth, and reconfigure all ask for the password in a masked field."""
    context: dict[str, Any] = {"source": source}
    data = None
    if source != config_entries.SOURCE_USER:
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=USER_ID,
            data={CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
            title=USERNAME,
        )
        entry.add_to_hass(hass)
        context["entry_id"] = entry.entry_id
        data = entry.data

    result = await hass.config_entries.flow.async_init(DOMAIN, context=context, data=data)

    assert result["type"] == "form"
    assert result["step_id"] == step_id
    selector = _password_selector(result)
    assert isinstance(selector, TextSelector)
    assert selector.config["type"] == TextSelectorType.PASSWORD
    assert selector.config["autocomplete"] == "current-password"


# --------------------------------------------------------------------------
# 2. A failed write must not leave its optimistic value behind
# --------------------------------------------------------------------------


@pytest.fixture
def config_entry(hass):
    """Return a mock config entry registered with Home Assistant."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=USERNAME,
        unique_id=build_user()["userId"],
        data={"username": USERNAME, "password": PASSWORD},
    )
    entry.add_to_hass(hass)
    return entry


async def _coordinator(hass, monkeypatch, config_entry, client: FakeClient):
    monkeypatch.setattr(
        "custom_components.aprilaire_cloud.coordinator.AprilaireLocationWebSocket", FakeWebSocket
    )
    coordinator = AprilaireCloudDataUpdateCoordinator(
        hass, config_entry=config_entry, client=client
    )
    await bootstrap_coordinator(coordinator)
    return coordinator


def _dehumidifier_settings(coordinator) -> dict[str, Any]:
    return coordinator.data.devices[DEVICE_ID].effective_device_settings["dehumidifier"]


def _pending_paths(coordinator) -> tuple[str, ...]:
    """Return the paths still overridden by an unconfirmed write."""
    state = coordinator._write_states.get(DEVICE_ID)
    return state.pending_paths if state is not None else ()


def _reauth_flows(hass, entry) -> list[dict[str, Any]]:
    return [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"].get("source") == config_entries.SOURCE_REAUTH
        and flow["context"].get("entry_id") == entry.entry_id
    ]


@pytest.mark.parametrize(
    "failure",
    [
        AprilaireCloudAuthenticationTransientError("EndpointConnectionError", AuthOperation.REFRESH),
        AprilaireCloudAuthenticationProtocolError("unexpected_response", AuthOperation.REFRESH),
    ],
)
async def test_write_that_fails_on_token_renewal_drops_its_optimistic_value(
    hass, enable_custom_integrations, monkeypatch, config_entry, failure
) -> None:
    """The reported case: token due for renewal, network down, user changes a setting."""
    client = FakeClient()
    client.patch_side_effects = [failure]
    coordinator = await _coordinator(hass, monkeypatch, config_entry, client)
    assert _dehumidifier_settings(coordinator)["humiditySetpoint"] == 52

    with pytest.raises(HomeAssistantError) as raised:
        await coordinator.async_execute_command(DEVICE_ID, SetDehumidifierTarget(humidity=55))

    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "sign_in_unavailable"
    # The optimistic 55 is gone at once, not only after the next update.
    assert _dehumidifier_settings(coordinator)["humiditySetpoint"] == 52
    assert _pending_paths(coordinator) == ()
    assert _reauth_flows(hass, config_entry) == []

    # A later real update is shown as received instead of being masked.
    settings = build_device_settings(humidity=47)
    settings["asOf"] = "2026-03-24T00:10:00.000Z"
    await coordinator.async_process_messages(LOCATION_ID, [settings])
    assert _dehumidifier_settings(coordinator)["humiditySetpoint"] == 47


async def test_power_switch_shows_the_real_state_after_a_failed_renewal(
    hass, enable_custom_integrations, monkeypatch, config_entry
) -> None:
    """Turning the dehumidifier off must not leave it shown as off."""
    client = FakeClient()
    client.patch_side_effects = [
        AprilaireCloudAuthenticationTransientError("EndpointConnectionError", AuthOperation.REFRESH)
    ]
    coordinator = await _coordinator(hass, monkeypatch, config_entry, client)
    switch = AprilaireDehumidifierPowerSwitch(coordinator, DEVICE_ID)
    assert switch.is_on is True

    with pytest.raises(HomeAssistantError) as raised:
        await switch.async_turn_off()

    assert raised.value.translation_key == "sign_in_unavailable"
    assert switch.is_on is True
    assert _dehumidifier_settings(coordinator)["mode"] == "on"


@pytest.mark.parametrize(
    "failure",
    [
        AprilaireCloudCommunicationError("write failed"),
        RuntimeError("unexpected"),
    ],
)
async def test_any_other_write_failure_also_drops_its_optimistic_value(
    hass, enable_custom_integrations, monkeypatch, config_entry, failure
) -> None:
    """Cleanup does not depend on the failure being one of a list of types."""
    client = FakeClient()
    client.patch_side_effects = [failure]
    coordinator = await _coordinator(hass, monkeypatch, config_entry, client)

    with pytest.raises(type(failure)):
        await coordinator.async_execute_command(DEVICE_ID, SetDehumidifierPower(enabled=False))

    assert _dehumidifier_settings(coordinator)["mode"] == "on"
    assert _pending_paths(coordinator) == ()


async def test_write_with_rejected_credentials_starts_reauth(
    hass, enable_custom_integrations, monkeypatch, config_entry
) -> None:
    """A definite rejection during a write asks the user to sign in again."""
    client = FakeClient()
    client.patch_side_effects = [
        AprilaireCloudInvalidCredentialsError("NotAuthorizedException", AuthOperation.FULL_LOGIN)
    ]
    coordinator = await _coordinator(hass, monkeypatch, config_entry, client)

    with pytest.raises(HomeAssistantError) as raised:
        await coordinator.async_execute_command(DEVICE_ID, SetDehumidifierTarget(humidity=55))
    await hass.async_block_till_done()

    assert raised.value.translation_key == "reauth_required"
    assert _dehumidifier_settings(coordinator)["humiditySetpoint"] == 52
    assert len(_reauth_flows(hass, config_entry)) == 1


# --------------------------------------------------------------------------
# 3. A rejected password must not be retried
# --------------------------------------------------------------------------


class _RejectedClient:
    """A client whose every token request is a rejected full login."""

    def __init__(self) -> None:
        self.login_attempts = 0

    async def async_get_id_token(self, *, force_refresh: bool = False) -> str:
        self.login_attempts += 1
        raise AprilaireCloudInvalidCredentialsError(
            "NotAuthorizedException", AuthOperation.FULL_LOGIN
        )

    async def async_token_expires_within(self, seconds: int) -> bool:
        return False


class _OfflineClient(_RejectedClient):
    """A client whose token requests fail for a network reason."""

    async def async_get_id_token(self, *, force_refresh: bool = False) -> str:
        self.login_attempts += 1
        raise AprilaireCloudAuthenticationTransientError(
            "EndpointConnectionError", AuthOperation.FULL_LOGIN
        )


async def _run_websocket(monkeypatch, client, *, until_attempts: int):
    """Run a real WebSocket manager against a failing client with instant sleeps."""
    real_sleep = asyncio.sleep
    waits: list[float] = []

    async def instant_sleep(seconds: float) -> None:
        waits.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(websocket_module.asyncio, "sleep", instant_sleep)
    states: list[SocketState] = []
    rejections: list[bool] = []

    async def message_callback(location_id: str, messages: list[dict[str, Any]]) -> None:
        return None

    async def state_callback(state: SocketState) -> None:
        states.append(state)

    manager = AprilaireLocationWebSocket(
        client=client,  # type: ignore[arg-type]
        session=object(),  # type: ignore[arg-type]
        location_id=LOCATION_ID,
        message_callback=message_callback,
        state_callback=state_callback,
        credentials_rejected_callback=lambda: rejections.append(True),
    )
    await manager.async_start()
    runner = manager._runner_task
    assert runner is not None
    for _ in range(500):
        await real_sleep(0)
        if runner.done() or client.login_attempts >= until_attempts:
            break
    stopped_by_itself = runner.done()
    await manager.async_stop()
    return stopped_by_itself, states, rejections, waits


async def test_websocket_stops_after_one_rejected_login(monkeypatch) -> None:
    """The loop ends on a rejected password instead of logging in every 30 seconds."""
    client = _RejectedClient()

    stopped_by_itself, states, rejections, waits = await _run_websocket(
        monkeypatch, client, until_attempts=12
    )

    assert client.login_attempts == 1
    assert stopped_by_itself is True
    assert rejections == [True]
    assert waits == []
    assert states[-1].transport_connected is False
    assert states[-1].last_error == "AprilaireCloudInvalidCredentialsError"


async def test_websocket_keeps_backing_off_on_network_errors(monkeypatch) -> None:
    """Network failures still reconnect with the existing backoff."""
    client = _OfflineClient()

    stopped_by_itself, _states, rejections, waits = await _run_websocket(
        monkeypatch, client, until_attempts=8
    )

    assert client.login_attempts >= 8
    assert stopped_by_itself is False
    assert rejections == []
    assert waits[0] < waits[3] < waits[6] <= 31


async def test_rejected_websocket_login_starts_reauth(
    hass, enable_custom_integrations, monkeypatch, config_entry
) -> None:
    """The coordinator turns the transport's rejection signal into a reauth flow."""
    coordinator = await _coordinator(hass, monkeypatch, config_entry, FakeClient())
    callback = FakeWebSocket.instances[LOCATION_ID].credentials_rejected_callback
    assert callback is not None

    callback()
    callback()
    await hass.async_block_till_done()

    assert len(_reauth_flows(hass, config_entry)) == 1
    await coordinator.async_shutdown()


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "private"}}, "InitiateAuth")


async def test_sign_in_layer_never_retries_a_rejected_password(monkeypatch, caplog) -> None:
    """After one definite rejection nothing contacts AprilAire with that password again."""
    attempts = 0

    def rejected(*_: object) -> None:
        nonlocal attempts
        attempts += 1
        raise _client_error("NotAuthorizedException")

    monkeypatch.setattr(auth_module, "_sync_authenticate", rejected)
    provider = CognitoAuthProvider(USERNAME, PASSWORD)
    assert provider.credentials_rejected is False

    with pytest.raises(AprilaireCloudInvalidCredentialsError):
        await provider.async_get_id_token()
    assert attempts == 1
    assert provider.credentials_rejected is True

    for call in (
        provider.async_get_id_token,
        lambda: provider.async_get_id_token(force_refresh=True),
        provider.async_authenticate,
    ):
        with pytest.raises(AprilaireCloudInvalidCredentialsError) as raised:
            await call()
        assert raised.value.code == "NotAuthorizedException"

    assert attempts == 1
    assert USERNAME not in caplog.text
    assert PASSWORD not in caplog.text


async def test_sign_in_layer_keeps_retrying_after_a_network_failure(monkeypatch) -> None:
    """A transient failure is not remembered: the next call tries again."""
    attempts = 0

    def offline(*_: object) -> None:
        nonlocal attempts
        attempts += 1
        raise _client_error("ServiceUnavailableException")

    monkeypatch.setattr(auth_module, "_sync_authenticate", offline)
    provider = CognitoAuthProvider(USERNAME, PASSWORD)

    for _ in range(3):
        with pytest.raises(AprilaireCloudAuthenticationTransientError):
            await provider.async_get_id_token()

    assert attempts == 3
    assert provider.credentials_rejected is False
