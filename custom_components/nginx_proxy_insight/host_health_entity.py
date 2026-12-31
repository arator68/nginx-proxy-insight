"""Per-host confirmed alarm entities backed by the health monitor."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)

from .coordinator import NpmConfigEntry
from .entity import NpmEntity
from .health import HOST_HEALTH_STATES

HOST_HEALTH_DESCRIPTION = SensorEntityDescription(
    key="host_health",
    device_class=SensorDeviceClass.ENUM,
    options=list(HOST_HEALTH_STATES),
    icon="mdi:heart-pulse",
)


class HostHealthEntity(NpmEntity):
    """Read confirmed states after inventory or probe updates."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        probes = self.coordinator.health_tracker.probe_coordinators[self.kind]
        if probes is not None:
            self.async_on_remove(
                probes.async_add_listener(self._handle_coordinator_update)
            )

    @property
    def health(self) -> dict:
        return self.coordinator.health_tracker.monitor.view["groups"][self.kind][
            "hosts"
        ].get(str(self.resource_id), {})


class NpmHostHealthSensor(HostHealthEntity, SensorEntity):
    """Explicit local health state, including maintenance and unchecked hosts."""

    entity_description = HOST_HEALTH_DESCRIPTION

    def __init__(
        self, entry: NpmConfigEntry, resource_id: int, resource_type: str = "proxy_host"
    ) -> None:
        super().__init__(entry, HOST_HEALTH_DESCRIPTION.key, resource_type, resource_id)

    @property
    def native_value(self) -> str | None:
        return self.health.get("state")

    @property
    def extra_state_attributes(self) -> dict:
        return {
            key: self.health[key]
            for key in ("threshold_ms", "failure_count")
            if key in self.health
        }


class NpmHostAlarm(HostHealthEntity, BinarySensorEntity):
    """A confirmed problem or warning; unknown is never a measured recovery."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(
        self,
        entry: NpmConfigEntry,
        resource_id: int,
        kind: str,
        resource_type: str = "proxy_host",
    ) -> None:
        self.alarm_kind = kind
        super().__init__(entry, f"host_{kind}", resource_type, resource_id)

    @property
    def is_on(self) -> bool | None:
        return self.health.get(self.alarm_kind)
