"""Separate native redirection sensors sharing stable resource identities."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime

from .coordinator import NpmConfigEntry
from .entity import NpmEntity
from .models import RedirectionHost
from .redirection_overview import COUNT_KEYS, redirection_counts
from .redirection_probe import RedirectionObservation, current_redirection

REDIRECTION_COUNTS = tuple(
    SensorEntityDescription(key=key, state_class=SensorStateClass.MEASUREMENT)
    for key in COUNT_KEYS
)
REDIRECTION_SENSORS = (
    SensorEntityDescription(key="forward_domain_name"),
    SensorEntityDescription(key="redirection_forward_scheme"),
    SensorEntityDescription(key="forward_http_code"),
    SensorEntityDescription(key="certificate_id"),
)
REDIRECTION_BINARY_SENSORS = ("enabled", "nginx_online", "preserve_path")
REDIRECTION_PROBE_SENSORS = (
    SensorEntityDescription(key="redirection_http_status"),
    SensorEntityDescription(
        key="redirection_response_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
)


class RedirectionEntity(NpmEntity):
    """Inventory and probe availability remain independent of proxy probes."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        probes = self.coordinator.redirection_probes
        if probes is not None:
            self.async_on_remove(
                probes.async_add_listener(self._handle_coordinator_update)
            )

    @property
    def observations(self) -> dict[int, RedirectionObservation] | None:
        probes = self.coordinator.redirection_probes
        if (
            probes is None
            or not probes.last_update_success
            or not self.coordinator.last_update_success
            or self.coordinator.data.redirections is None
        ):
            return None
        return probes.data

    @property
    def observation(self) -> RedirectionObservation | None:
        record = self.resource
        if (
            not isinstance(record, RedirectionHost)
            or record.id in self.coordinator.redirection_maintenance_ids
        ):
            return None
        return current_redirection(record, self.observations or {})


class RedirectionCountSensor(RedirectionEntity, SensorEntity):
    """Native counts use the same semantics as the separate card section."""

    def __init__(
        self, entry: NpmConfigEntry, description: SensorEntityDescription
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.redirections is not None

    @property
    def native_value(self) -> int | None:
        return redirection_counts(
            self.coordinator.data.redirections,
            self.observations,
            self.coordinator.redirection_maintenance_ids,
        )[self.entity_description.key]


class RedirectionConfigSensor(NpmEntity, SensorEntity):
    """One read-only configured value from a redirection device."""

    def __init__(
        self,
        entry: NpmConfigEntry,
        resource_id: int,
        description: SensorEntityDescription,
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key, "redirection_host", resource_id)

    @property
    def native_value(self) -> str | int | None:
        record = self.resource
        if not isinstance(record, RedirectionHost):
            return None
        key = self.entity_description.key
        value = getattr(
            record, "forward_scheme" if key == "redirection_forward_scheme" else key
        )
        return None if isinstance(value, str) and len(value) > 255 else value


class RedirectionFlag(NpmEntity, BinarySensorEntity):
    """Actual API configuration flags, not observed reachability."""

    def __init__(self, entry: NpmConfigEntry, resource_id: int, key: str) -> None:
        self.key = key
        super().__init__(entry, key, "redirection_host", resource_id)

    @property
    def is_on(self) -> bool | None:
        record = self.resource
        return (
            getattr(record, self.key) if isinstance(record, RedirectionHost) else None
        )


class RedirectionProbeSensor(RedirectionEntity, SensorEntity):
    """Observed HTTP code or response time, never an inferred measurement."""

    def __init__(
        self,
        entry: NpmConfigEntry,
        resource_id: int,
        description: SensorEntityDescription,
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key, "redirection_host", resource_id)

    @property
    def native_value(self) -> int | float | None:
        result = self.observation
        if result is None:
            return None
        if self.entity_description.key == "redirection_http_status":
            return result.status
        return result.response_ms


class RedirectionMatch(RedirectionEntity, BinarySensorEntity):
    """True only for a matching HTTP status and destination."""

    def __init__(self, entry: NpmConfigEntry, resource_id: int) -> None:
        super().__init__(entry, "redirection_matches", "redirection_host", resource_id)

    @property
    def is_on(self) -> bool | None:
        result = self.observation
        return result.matches if result is not None else None
