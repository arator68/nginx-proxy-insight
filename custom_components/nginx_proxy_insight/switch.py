"""Native maintenance controls for proxy and redirection host devices."""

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
        lambda kind, resource_id: [NpmMaintenanceSwitch(entry, resource_id, kind)],
        include_certificates=False,
        include_redirections=True,
        include_streams=True,
        include_dead_hosts=True,
        platform="switch",
        representative_key="maintenance",
    )


class NpmMaintenanceSwitch(NpmEntity, SwitchEntity):
    """Pause checks and optionally control NPM activation."""

    _attr_icon = "mdi:wrench"

    def __init__(
        self, entry: NpmConfigEntry, resource_id: int, kind: str = "proxy_host"
    ) -> None:
        super().__init__(entry, "maintenance", kind, resource_id)

    @property
    def controller(self):
        if self.kind == "dead_host":
            return self.coordinator.dead_host_maintenance
        if self.kind == "stream":
            return self.coordinator.stream_maintenance
        return (
            self.coordinator.redirection_maintenance
            if self.kind == "redirection_host"
            else self.coordinator.maintenance
        )

    @property
    def is_on(self) -> bool:
        return self.controller.policy(self.resource_id).maintenance

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.controller.async_set(self.resource_id, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.controller.async_set(self.resource_id, False)
