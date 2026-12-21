"""Switch platform for on/off-only AprilAire capabilities."""

from __future__ import annotations

from typing import cast

from homeassistant.components.switch import SwitchEntity

from .coordinator import AprilaireCloudDataUpdateCoordinator
from .data import AprilaireCloudConfigEntry
from .entity import (
    AprilaireCloudEntity,
    DynamicEntityDescriptor,
    async_execute_device_command,
    setup_dynamic_platform_entities,
)
from .profiles import (
    NormalizedDehumidifierState,
    NormalizedThermostatState,
    NormalizedThermostatZoneState,
    SetDehumidifierPower,
    SetThermostatMode,
    get_profile,
)


async def async_setup_entry(hass, entry: AprilaireCloudConfigEntry, async_add_entities) -> None:
    """Set up honest on/off-only control entities."""
    coordinator = entry.runtime_data.coordinator

    def _descriptors_for_device(device_id: str, device):
        profile = get_profile(device.profile_key)
        if profile is None:
            return
        switch_keys = profile.entity_descriptions(device).switch_keys
        for key in switch_keys:
            if key.endswith("_emergency_heat"):
                yield DynamicEntityDescriptor(
                    unique_id=f"{device_id}_{key}",
                    factory=AprilaireThermostatEmergencyHeatSwitch,
                    args=(coordinator, device_id, key),
                )
        if "dehumidifier_power" in switch_keys:
            yield DynamicEntityDescriptor(
                unique_id=f"{device_id}_dehumidifier_power",
                factory=AprilaireDehumidifierPowerSwitch,
                args=(coordinator, device_id),
            )

    setup_dynamic_platform_entities(
        entry,
        async_add_entities,
        _descriptors_for_device,
    )


class AprilaireDehumidifierPowerSwitch(AprilaireCloudEntity, SwitchEntity):
    """On/off control for a dehumidifier without a usable humidity target."""

    _attr_translation_key = "dehumidifier_power"

    def __init__(
        self,
        coordinator: AprilaireCloudDataUpdateCoordinator,
        device_id: str,
    ) -> None:
        """Initialize the on/off-only entity."""
        super().__init__(coordinator, device_id, "dehumidifier_power")

    @property
    def is_on(self) -> bool | None:
        """Return the normalized power state."""
        normalized = cast(NormalizedDehumidifierState | None, self.normalized_state)
        if normalized is None or normalized.mode not in {"on", "off"}:
            return None
        return normalized.mode == "on"

    async def async_turn_on(self, **kwargs) -> None:
        """Turn the dehumidifier on."""
        await self._async_set_power(True)

    async def async_turn_off(self, **kwargs) -> None:
        """Turn the dehumidifier off."""
        await self._async_set_power(False)

    async def _async_set_power(self, enabled: bool) -> None:
        """Execute the profile-owned power command."""
        await async_execute_device_command(
            self.coordinator, self._device_id, SetDehumidifierPower(enabled=enabled)
        )


class AprilaireThermostatEmergencyHeatSwitch(AprilaireCloudEntity, SwitchEntity):
    """Emergency heat on/off for one 8920W zone (issue 24).

    On sends the vendor `eheat` mode. Off returns the zone to `heat`, which
    the tested thermostat accepted from emergency heat.

    The entity is created disabled. The cloud does not report whether a
    system has emergency heat, the write is untested on a system without it,
    and an enabled switch can be turned on by an area-wide action, which would
    start auxiliary heat by accident. Whoever wants the control enables it.
    """

    _attr_translation_key = "emergency_heat"
    _attr_entity_registry_enabled_default = False

    def __init__(
        self,
        coordinator: AprilaireCloudDataUpdateCoordinator,
        device_id: str,
        entity_key: str,
    ) -> None:
        """Initialize the zone's emergency heat switch."""
        self._zone_key = entity_key.removeprefix("thermostat_").removesuffix(
            "_emergency_heat"
        ).upper()
        super().__init__(coordinator, device_id, entity_key)
        self._attr_translation_placeholders = {"zone": self._zone_key}

    @property
    def _zone(self) -> NormalizedThermostatZoneState | None:
        """Return the normalized zone state."""
        normalized = cast(NormalizedThermostatState | None, self.normalized_state)
        return None if normalized is None else normalized.zones.get(self._zone_key)

    @property
    def available(self) -> bool:
        """Return whether the zone is reported."""
        return super().available and self._zone is not None

    @property
    def is_on(self) -> bool | None:
        """Return whether the zone is in emergency heat."""
        zone = self._zone
        if zone is None or zone.raw_mode is None:
            return None
        return zone.raw_mode == "emergency-heat"

    async def async_turn_on(self, **kwargs) -> None:
        """Switch the zone to emergency heat."""
        await self._async_set_mode("emergency-heat")

    async def async_turn_off(self, **kwargs) -> None:
        """Leave emergency heat for heat; other modes are left alone."""
        if self.is_on:
            await self._async_set_mode("heat")

    async def _async_set_mode(self, mode: str) -> None:
        """Execute the profile-owned mode command."""
        await async_execute_device_command(
            self.coordinator,
            self._device_id,
            SetThermostatMode(zone=self._zone_key, mode=mode),
        )
