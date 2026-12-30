"""Native local maintenance control for each proxy host."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import NpmConfigEntry
from .entity import NpmEntity, track_resources


async def async_setup_entry(
    hass: HomeAssistant, entry: NpmConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Discover switches alongside the existing proxy host devices."""
    track_resources(
        entry,
        async_add_entities,
        lambda kind, resource_id: [NpmMaintenanceSwitch(entry, resource_id)],
        include_certificates=False,
        platform="switch",
        representative_key="maintenance",
    )


class NpmMaintenanceSwitch(NpmEntity, SwitchEntity):
    """Persist only HA monitoring settings, never alter NPM configuration."""

    _attr_icon = "mdi:wrench"

    def __init__(self, entry: NpmConfigEntry, resource_id: int) -> None:
        super().__init__(entry, "maintenance", "proxy_host", resource_id)

    @property
    def is_on(self) -> bool:
        return self.coordinator.monitoring.host(self.resource_id).maintenance

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.coordinator.async_set_maintenance(self._entry, self.resource_id, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.coordinator.async_set_maintenance(self._entry, self.resource_id, False)
