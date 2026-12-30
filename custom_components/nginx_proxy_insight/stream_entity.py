"""Native stream configuration, TCP observations and independent inventory counts."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime

from .coordinator import NpmConfigEntry
from .entity import NpmEntity
from .models import Stream
from .stream_overview import COUNT_KEYS, stream_counts
from .stream_probe import current_stream

STREAM_COUNTS = tuple(
    SensorEntityDescription(key=key, state_class=SensorStateClass.MEASUREMENT)
    for key in COUNT_KEYS
)
STREAM_SENSORS = (
    SensorEntityDescription(key="stream_incoming_port"),
    SensorEntityDescription(key="stream_forwarding_host"),
    SensorEntityDescription(key="stream_forwarding_port"),
    SensorEntityDescription(key="certificate_id"),
)
STREAM_FLAGS = ("enabled", "nginx_online", "tcp_forwarding", "udp_forwarding")
STREAM_PROBE_FLAGS = ("stream_tcp_reachable", "stream_target_tcp_reachable")
STREAM_TIME = SensorEntityDescription(
    key="stream_connection_time",
    device_class=SensorDeviceClass.DURATION,
    native_unit_of_measurement=UnitOfTime.MILLISECONDS,
    state_class=SensorStateClass.MEASUREMENT,
    suggested_display_precision=1,
)


class StreamEntity(NpmEntity):
    """Subscribe to the independent stream probe schedule."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        probes = self.coordinator.stream_probes
        if probes is not None:
            self.async_on_remove(
                probes.async_add_listener(self._handle_coordinator_update)
            )

    @property
    def observations(self):
        probes = self.coordinator.stream_probes
        if (
            probes is None
            or not probes.last_update_success
            or not self.coordinator.last_update_success
            or self.coordinator.data.streams is None
        ):
            return None
        return probes.data

    @property
    def listener_host(self):
        probes = self.coordinator.stream_probes
        return probes.listener_host if probes is not None else None

    @property
    def observation(self):
        resource = self.resource
        if (
            not isinstance(resource, Stream)
            or resource.id in self.coordinator.stream_maintenance_ids
        ):
            return None
        return current_stream(resource, self.observations or {}, self.listener_host)


class StreamCountSensor(StreamEntity, SensorEntity):
    def __init__(
        self, entry: NpmConfigEntry, description: SensorEntityDescription
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.streams is not None

    @property
    def native_value(self) -> int | None:
        return stream_counts(
            self.coordinator.data.streams,
            self.observations,
            self.listener_host,
            self.coordinator.stream_maintenance_ids,
        )[self.entity_description.key]


class StreamConfigSensor(NpmEntity, SensorEntity):
    def __init__(
        self,
        entry: NpmConfigEntry,
        resource_id: int,
        description: SensorEntityDescription,
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key, "stream", resource_id)

    @property
    def native_value(self):
        record = self.resource
        if not isinstance(record, Stream):
            return None
        value = getattr(record, self.entity_description.key.removeprefix("stream_"))
        return None if isinstance(value, str) and len(value) > 255 else value


class StreamFlag(NpmEntity, BinarySensorEntity):
    def __init__(self, entry: NpmConfigEntry, resource_id: int, key: str) -> None:
        self.key = key
        super().__init__(entry, key, "stream", resource_id)

    @property
    def is_on(self) -> bool | None:
        record = self.resource
        return getattr(record, self.key) if isinstance(record, Stream) else None


class StreamProbeFlag(StreamEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, entry: NpmConfigEntry, resource_id: int, key: str) -> None:
        self.key = key
        super().__init__(entry, key, "stream", resource_id)

    @property
    def is_on(self) -> bool | None:
        result = self.observation
        if result is None:
            return None
        return (
            result.reachable
            if self.key == "stream_tcp_reachable"
            else result.target_reachable
        )


class StreamTimeSensor(StreamEntity, SensorEntity):
    entity_description = STREAM_TIME

    def __init__(self, entry: NpmConfigEntry, resource_id: int) -> None:
        super().__init__(entry, STREAM_TIME.key, "stream", resource_id)

    @property
    def native_value(self) -> float | None:
        result = self.observation
        return result.response_ms if result is not None else None
