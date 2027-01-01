"""A native health status for automations and the frontend, even on API loss."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)

from .coordinator import NpmConfigEntry
from .entity import NpmEntity
from .health import HEALTH_STATES

HEALTH_DESCRIPTION = SensorEntityDescription(
    key="network_health",
    device_class=SensorDeviceClass.ENUM,
    options=list(HEALTH_STATES),
    icon="mdi:heart-pulse",
)


class NpmHealthSensor(NpmEntity, SensorEntity):
    """Report confirmed health, not the availability of the inventory entity."""

    _unrecorded_attributes = frozenset({"health"})

    def __init__(self, entry: NpmConfigEntry) -> None:
        self.entity_description = HEALTH_DESCRIPTION
        super().__init__(entry, HEALTH_DESCRIPTION.key)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        for probes in self.coordinator.health_tracker.probe_coordinators.values():
            if probes is not None:
                self.async_on_remove(
                    probes.async_add_listener(self._handle_coordinator_update)
                )

    @property
    def available(self) -> bool:
        return self.coordinator.health_tracker is not None

    @property
    def native_value(self) -> str:
        return self.coordinator.health_tracker.monitor.view["state"]

    @property
    def extra_state_attributes(self) -> dict:
        view = self.coordinator.health_tracker.monitor.view
        return {
            "health": view,
            **{f"{key}_hosts": count for key, count in view["counts"].items()},
        }

    @property
    def capability_attributes(self) -> dict:
        return {
            **(super().capability_attributes or {}),
            "nginx_proxy_insight_health": self._entry.entry_id,
        }
