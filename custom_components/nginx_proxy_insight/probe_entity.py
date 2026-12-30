"""Active probe entities listen to both inventory and reachability observations."""

from .entity import NpmEntity
from .models import ProxyHost
from .probe import HostObservation, current_observation


class NpmProbeEntity(NpmEntity):
    """Use the existing device IDs, while keeping the two schedules independent."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.probes.async_add_listener(self._handle_coordinator_update)
        )

    @property
    def available(self) -> bool:
        probes = self.coordinator.probes
        return super().available and probes is not None and probes.last_update_success

    @property
    def observation(self) -> HostObservation | None:
        resource = self.resource
        data = self.coordinator.probes.data
        if not isinstance(resource, ProxyHost) or data is None:
            return None
        return current_observation(resource, data)
