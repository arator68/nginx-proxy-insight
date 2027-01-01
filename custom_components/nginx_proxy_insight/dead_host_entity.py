"""Separate native 404-host sensors sharing stable resource identities."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime

from .coordinator import NpmConfigEntry
from .dead_host_overview import COUNT_KEYS, dead_host_counts
from .dead_host_probe import EXPECTED_STATUS, DeadHostObservation, current_dead_host
from .entity import NpmEntity
from .models import DeadHost

DEAD_HOST_COUNTS = tuple(
    SensorEntityDescription(key=key, state_class=SensorStateClass.MEASUREMENT)
    for key in COUNT_KEYS
)
DEAD_HOST_SENSORS = (
    SensorEntityDescription(key="dead_host_expected_status"),
    SensorEntityDescription(key="certificate_id"),
)
DEAD_HOST_BINARY_SENSORS = ("enabled", "nginx_online", "dead_host_ssl_forced")
DEAD_HOST_PROBE_SENSORS = (
    SensorEntityDescription(key="dead_host_http_status"),
    SensorEntityDescription(
        key="dead_host_response_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
)


class DeadHostEntity(NpmEntity):
    """Inventory and probe availability remain independent of proxy probes."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        probes = self.coordinator.dead_host_probes
        if probes is not None:
            self.async_on_remove(
                probes.async_add_listener(self._handle_coordinator_update)
            )

    @property
    def observations(self) -> dict[int, DeadHostObservation] | None:
        probes = self.coordinator.dead_host_probes
        if (
            probes is None
            or not probes.last_update_success
            or not self.coordinator.last_update_success
            or self.coordinator.data.dead_hosts is None
        ):
            return None
        return probes.data

    @property
    def observation(self) -> DeadHostObservation | None:
        record = self.resource
        if (
            not isinstance(record, DeadHost)
            or record.id in self.coordinator.dead_host_maintenance_ids
        ):
            return None
        return current_dead_host(record, self.observations or {})


class DeadHostCountSensor(DeadHostEntity, SensorEntity):
    """Native counts use the same semantics as the separate card section."""

    def __init__(
        self, entry: NpmConfigEntry, description: SensorEntityDescription
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.dead_hosts is not None

    @property
    def native_value(self) -> int | None:
        return dead_host_counts(
            self.coordinator.data.dead_hosts,
            self.observations,
            self.coordinator.dead_host_maintenance_ids,
        )[self.entity_description.key]


class DeadHostConfigSensor(NpmEntity, SensorEntity):
    """One read-only configured value from a 404 host device."""

    def __init__(
        self,
        entry: NpmConfigEntry,
        resource_id: int,
        description: SensorEntityDescription,
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key, "dead_host", resource_id)

    @property
    def native_value(self) -> str | int | None:
        record = self.resource
        if not isinstance(record, DeadHost):
            return None
        key = self.entity_description.key
        return (
            EXPECTED_STATUS
            if key == "dead_host_expected_status"
            else record.certificate_id
        )


class DeadHostFlag(NpmEntity, BinarySensorEntity):
    """Actual API configuration flags, not observed reachability."""

    def __init__(self, entry: NpmConfigEntry, resource_id: int, key: str) -> None:
        self.key = key
        super().__init__(entry, key, "dead_host", resource_id)

    @property
    def is_on(self) -> bool | None:
        record = self.resource
        return (
            getattr(
                record, "ssl_forced" if self.key == "dead_host_ssl_forced" else self.key
            )
            if isinstance(record, DeadHost)
            else None
        )


class DeadHostProbeSensor(DeadHostEntity, SensorEntity):
    """Observed HTTP code or response time, never an inferred measurement."""

    def __init__(
        self,
        entry: NpmConfigEntry,
        resource_id: int,
        description: SensorEntityDescription,
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key, "dead_host", resource_id)

    @property
    def native_value(self) -> int | float | None:
        result = self.observation
        if result is None:
            return None
        if self.entity_description.key == "dead_host_http_status":
            return result.status
        return result.response_ms


class DeadHostMatch(DeadHostEntity, BinarySensorEntity):
    """True only when the observed response is HTTP 404."""

    def __init__(self, entry: NpmConfigEntry, resource_id: int) -> None:
        super().__init__(entry, "dead_host_matches", "dead_host", resource_id)

    @property
    def is_on(self) -> bool | None:
        result = self.observation
        return result.matches if result is not None else None
