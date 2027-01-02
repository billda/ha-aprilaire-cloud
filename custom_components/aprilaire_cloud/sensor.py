"""Sensor platform for AprilAire Cloud."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.helpers.entity import EntityCategory

from .coordinator import AprilaireCloudDataUpdateCoordinator
from .data import AprilaireCloudConfigEntry
from .entity import (
    AprilaireCloudEntity,
    DynamicEntityDescriptor,
    setup_dynamic_platform_entities,
)
from .profiles import (
    NormalizedAttachedHumidifierState,
    NormalizedDehumidifierState,
    NormalizedThermostatState,
    NormalizedThermostatZoneState,
    get_profile,
)

DynamicSensorFactory = Callable[
    [AprilaireCloudDataUpdateCoordinator, str, str],
    AprilaireCloudEntity | None,
]


@dataclass(frozen=True, kw_only=True)
class AprilaireSensorDescription(SensorEntityDescription):
    """Entity description for a fixed sensor."""

    value_fn: Callable[[object], object | None]
    enabled_default: bool = True


def _dehumidifier_state(normalized: object) -> NormalizedDehumidifierState:
    """Return dehumidifier-normalized state."""
    return cast(NormalizedDehumidifierState, normalized)


DEHUMIDIFIER_SENSORS: dict[str, AprilaireSensorDescription] = {
    "current_humidity": AprilaireSensorDescription(
        key="current_humidity",
        translation_key="current_humidity",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda normalized: _dehumidifier_state(normalized).current_humidity,
    ),
    "current_temperature": AprilaireSensorDescription(
        key="current_temperature",
        translation_key="current_temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda normalized: _dehumidifier_state(normalized).current_temperature,
    ),
    "filter_life": AprilaireSensorDescription(
        key="filter_life",
        translation_key="filter_life",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda normalized: _dehumidifier_state(normalized).filter_remaining,
    ),
    "fan_runtime": AprilaireSensorDescription(
        key="fan_runtime",
        translation_key="fan_runtime",
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda normalized: _dehumidifier_state(normalized).fan_runtime_hours,
        enabled_default=False,
    ),
    "wifi_signal": AprilaireSensorDescription(
        key="wifi_signal",
        translation_key="wifi_signal",
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda normalized: _dehumidifier_state(normalized).wifi_rssi,
        enabled_default=False,
    ),
    "equipment_status": AprilaireSensorDescription(
        key="equipment_status",
        translation_key="equipment_status",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda normalized: _dehumidifier_state(normalized).equipment_status,
        enabled_default=False,
    ),
}
PROFILE_SENSOR_DESCRIPTIONS: dict[str, dict[str, AprilaireSensorDescription]] = {
    "dehumidifier": DEHUMIDIFIER_SENSORS,
}


def _dehumidifier_dynamic_sensor(
    coordinator: AprilaireCloudDataUpdateCoordinator,
    device_id: str,
    key: str,
) -> AprilaireCloudEntity | None:
    """Create a dehumidifier-owned dynamic sensor."""
    prefix = "temperature_"
    if not key.startswith(prefix):
        return None
    try:
        uid = int(key.removeprefix(prefix))
    except ValueError:
        return None
    return AprilaireDehumidifierExtraTemperatureSensor(coordinator, device_id, uid)


PROFILE_DYNAMIC_SENSOR_FACTORIES: dict[str, DynamicSensorFactory] = {
    "dehumidifier": _dehumidifier_dynamic_sensor,
}


THERMOSTAT_ZONE_SENSOR_NAMES = {
    "indoor_temperature": "Indoor temperature",
    "indoor_humidity": "Indoor humidity",
    "heat_setpoint": "Heat setpoint",
    "cool_setpoint": "Cool setpoint",
    "outdoor_temperature": "Outdoor temperature",
    "outdoor_humidity": "Outdoor humidity",
    "equipment_status": "Equipment status",
    "hvac_service_remaining": "HVAC service remaining",
}
THERMOSTAT_TEMPERATURE_METRICS = frozenset(
    {
        "indoor_temperature",
        "heat_setpoint",
        "cool_setpoint",
        "outdoor_temperature",
    }
)
THERMOSTAT_ZONE_SENSOR_VALUES: dict[
    str,
    Callable[[NormalizedThermostatZoneState], str | float | int | None],
] = {
    "indoor_temperature": lambda zone: zone.current_temperature,
    "indoor_humidity": lambda zone: zone.current_humidity,
    "heat_setpoint": lambda zone: zone.heat_setpoint,
    "cool_setpoint": lambda zone: zone.cool_setpoint,
    "outdoor_temperature": lambda zone: zone.outdoor_temperature,
    "outdoor_humidity": lambda zone: zone.outdoor_humidity,
    "equipment_status": lambda zone: zone.operating_state,
    "hvac_service_remaining": lambda zone: zone.hvac_service_remaining,
}

THERMOSTAT_AIR_TEMPERATURE_KEYS = frozenset(
    {"outdoor_temperature", "return_air_temperature", "leaving_air_temperature"}
)

THERMOSTAT_IAQ_SENSOR_NAMES = {
    "status": "Status",
    "service_remaining": "Service remaining",
}


def _thermostat_dynamic_sensor(
    coordinator: AprilaireCloudDataUpdateCoordinator,
    device_id: str,
    key: str,
) -> AprilaireCloudEntity | None:
    """Create a thermostat-owned dynamic sensor."""
    thermostat_prefix = "thermostat_"
    if key.startswith(thermostat_prefix):
        remainder = key.removeprefix(thermostat_prefix)
        parts = remainder.split("_", 1)
        if len(parts) != 2:
            return None
        zone_key, metric = parts[0].upper(), parts[1]
        if metric not in THERMOSTAT_ZONE_SENSOR_NAMES:
            return None
        return AprilaireThermostatZoneSensor(coordinator, device_id, zone_key, metric, key)

    if key in THERMOSTAT_AIR_TEMPERATURE_KEYS:
        return AprilaireThermostatAirTemperatureSensor(coordinator, device_id, key)

    iaq_prefix = "iaq_"
    if key.startswith(iaq_prefix):
        remainder = key.removeprefix(iaq_prefix)
        for metric in THERMOSTAT_IAQ_SENSOR_NAMES:
            suffix = f"_{metric}"
            if remainder.endswith(suffix):
                kind = remainder[: -len(suffix)]
                return AprilaireThermostatIAQSensor(coordinator, device_id, kind, metric, key)

    if key == "attached_humidifier_water_panel_remaining":
        return AprilaireAttachedHumidifierSensor(coordinator, device_id, key)

    return None


PROFILE_DYNAMIC_SENSOR_FACTORIES["thermostat"] = _thermostat_dynamic_sensor


def _create_dynamic_sensor(
    factory: DynamicSensorFactory,
    coordinator: AprilaireCloudDataUpdateCoordinator,
    device_id: str,
    key: str,
) -> AprilaireCloudEntity:
    """Construct a validated profile-owned dynamic sensor."""
    entity = factory(coordinator, device_id, key)
    if entity is None:
        raise ValueError(f"Unsupported dynamic sensor descriptor: {key}")
    return entity


async def async_setup_entry(hass, entry: AprilaireCloudConfigEntry, async_add_entities) -> None:
    """Set up AprilAire sensors."""
    coordinator = entry.runtime_data.coordinator

    def _descriptors_for_device(device_id: str, device):
        profile = get_profile(coordinator.data.devices[device_id].profile_key)
        if profile is None:
            return
        entity_set = profile.entity_descriptions(coordinator.data.devices[device_id])
        descriptions = PROFILE_SENSOR_DESCRIPTIONS.get(device.profile_key, {})
        for key in entity_set.sensor_keys:
            description = descriptions.get(key)
            if description is not None:
                yield DynamicEntityDescriptor(
                    unique_id=f"{device_id}_{description.key}",
                    factory=AprilaireStaticSensorEntity,
                    args=(coordinator, device_id, description),
                )

        dynamic_sensor_factory = PROFILE_DYNAMIC_SENSOR_FACTORIES.get(device.profile_key)
        if dynamic_sensor_factory is None:
            return
        for key in entity_set.dynamic_sensor_keys:
            yield DynamicEntityDescriptor(
                unique_id=f"{device_id}_{key}",
                factory=_create_dynamic_sensor,
                args=(dynamic_sensor_factory, coordinator, device_id, key),
            )

    setup_dynamic_platform_entities(
        entry,
        async_add_entities,
        _descriptors_for_device,
    )


class AprilaireStaticSensorEntity(AprilaireCloudEntity, SensorEntity):
    """Static sensor backed by a description."""

    entity_description: AprilaireSensorDescription

    def __init__(
        self,
        coordinator: AprilaireCloudDataUpdateCoordinator,
        device_id: str,
        description: AprilaireSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, device_id, description.key)
        self.entity_description = description
        self._attr_translation_key = description.translation_key
        self._attr_entity_category = description.entity_category
        self._attr_entity_registry_enabled_default = description.enabled_default or (
            description.entity_category is EntityCategory.DIAGNOSTIC
            and coordinator.extra_diagnostics_enabled
        )

    @property
    def native_value(self):
        """Return the sensor state."""
        normalized = self.normalized_state
        if normalized is None:
            return None
        return self.entity_description.value_fn(normalized)


class AprilaireDehumidifierExtraTemperatureSensor(AprilaireCloudEntity, SensorEntity):
    """A dehumidifier-owned non-controlling temperature sensor."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: AprilaireCloudDataUpdateCoordinator, device_id: str, uid: int
    ) -> None:
        """Initialize the sensor."""
        self._uid = uid
        super().__init__(coordinator, device_id, f"temperature_{uid}")
        self._attr_entity_registry_enabled_default = coordinator.extra_diagnostics_enabled

    @property
    def name(self) -> str:
        """Return the entity name."""
        normalized = cast(NormalizedDehumidifierState | None, self.normalized_state)
        if normalized is None:
            return f"Temperature {self._uid}"
        for probe in normalized.extra_temperature_probes:
            if probe.uid == self._uid:
                return probe.name
        return f"Temperature {self._uid}"

    @property
    def native_value(self):
        """Return the current sensor reading."""
        normalized = cast(NormalizedDehumidifierState | None, self.normalized_state)
        if normalized is None:
            return None
        for probe in normalized.extra_temperature_probes:
            if probe.uid == self._uid:
                return probe.reading
        return None


def _thermostat_state(normalized: object | None) -> NormalizedThermostatState | None:
    """Return thermostat-normalized state."""
    return cast(NormalizedThermostatState | None, normalized)


def _thermostat_temperature_unit(
    zone: NormalizedThermostatZoneState | NormalizedThermostatState | None,
) -> str | None:
    """Return only a confirmed native protocol unit."""
    if zone is not None and zone.temperature_unit == "C":
        return UnitOfTemperature.CELSIUS
    if zone is not None and zone.temperature_unit == "F":
        return UnitOfTemperature.FAHRENHEIT
    return None


class AprilaireThermostatZoneSensor(AprilaireCloudEntity, SensorEntity):
    """A thermostat-owned zone sensor."""

    def __init__(
        self,
        coordinator: AprilaireCloudDataUpdateCoordinator,
        device_id: str,
        zone_key: str,
        metric: str,
        key: str,
    ) -> None:
        """Initialize the sensor."""
        self._zone_key = zone_key
        self._metric = metric
        super().__init__(coordinator, device_id, key)
        self._attr_translation_key = f"thermostat_{metric}"
        self._attr_translation_placeholders = {"zone": zone_key}
        if metric in {"indoor_humidity", "outdoor_humidity"}:
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_device_class = SensorDeviceClass.HUMIDITY
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif metric in THERMOSTAT_TEMPERATURE_METRICS:
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif metric == "hvac_service_remaining":
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_entity_registry_enabled_default = coordinator.extra_diagnostics_enabled
        else:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_entity_registry_enabled_default = coordinator.extra_diagnostics_enabled

    @property
    def _zone(self) -> NormalizedThermostatZoneState | None:
        """Return normalized thermostat zone state."""
        normalized = _thermostat_state(self.normalized_state)
        if normalized is None:
            return None
        return normalized.zones.get(self._zone_key)

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit for thermostat temperature sensors."""
        if self._metric in THERMOSTAT_TEMPERATURE_METRICS:
            return _thermostat_temperature_unit(self._zone)
        return getattr(self, "_attr_native_unit_of_measurement", None)

    @property
    def native_value(self) -> str | float | int | None:
        """Return the current sensor reading."""
        zone = self._zone
        value_fn = THERMOSTAT_ZONE_SENSOR_VALUES.get(self._metric)
        if zone is None or value_fn is None:
            return None
        if self._metric in THERMOSTAT_TEMPERATURE_METRICS and zone.temperature_unit is None:
            return None
        return value_fn(zone)


class AprilaireThermostatAirTemperatureSensor(AprilaireCloudEntity, SensorEntity):
    """One outdoor, return-air, or leaving-air sensor shared by every zone."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: AprilaireCloudDataUpdateCoordinator,
        device_id: str,
        key: str,
    ) -> None:
        """Initialize the sensor."""
        self._key = key
        super().__init__(coordinator, device_id, key)
        self._attr_translation_key = key

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return only a confirmed native protocol unit."""
        return _thermostat_temperature_unit(_thermostat_state(self.normalized_state))

    @property
    def native_value(self) -> float | None:
        """Return the reading while its unit is known."""
        normalized = _thermostat_state(self.normalized_state)
        if normalized is None or normalized.temperature_unit is None:
            return None
        return normalized.air_temperatures.get(self._key)


class AprilaireThermostatIAQSensor(AprilaireCloudEntity, SensorEntity):
    """A read-only thermostat-owned IAQ status sensor."""

    def __init__(
        self,
        coordinator: AprilaireCloudDataUpdateCoordinator,
        device_id: str,
        kind: str,
        metric: str,
        key: str,
    ) -> None:
        """Initialize the sensor."""
        self._kind = kind
        self._metric = metric
        super().__init__(coordinator, device_id, key)
        self._attr_translation_key = f"iaq_{kind}_{metric}"
        if metric == "service_remaining":
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self):
        """Return the IAQ sensor value."""
        normalized = _thermostat_state(self.normalized_state)
        if normalized is None or self._kind not in normalized.iaq:
            return None
        iaq_state = normalized.iaq[self._kind]
        if self._metric == "status":
            return iaq_state.status
        if self._metric == "service_remaining":
            return iaq_state.service_remaining
        return None


class AprilaireAttachedHumidifierSensor(AprilaireCloudEntity, SensorEntity):
    """A reported water-panel measurement for the attached humidifier."""

    _attr_translation_key = "attached_humidifier_water_panel_remaining"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: AprilaireCloudDataUpdateCoordinator,
        device_id: str,
        key: str,
    ) -> None:
        """Initialize the water-panel sensor."""
        super().__init__(coordinator, device_id, key)

    @property
    def _attached(self) -> NormalizedAttachedHumidifierState | None:
        """Return normalized attached-humidifier state."""
        normalized = _thermostat_state(self.normalized_state)
        return None if normalized is None else normalized.attached_humidifier

    @property
    def native_value(self) -> int | None:
        """Return only the reported remaining value."""
        attached = self._attached
        return None if attached is None else attached.water_panel_remaining
