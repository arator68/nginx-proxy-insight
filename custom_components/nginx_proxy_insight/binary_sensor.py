"""Read-only boolean configuration and reported nginx status."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import NpmConfigEntry
from .entity import NpmEntity, track_resources
from .models import ProxyHost


class NpmHostBinarySensor(NpmEntity, BinarySensorEntity):
    """The reported flag is not an upstream connectivity probe."""

    def __init__(self, entry: NpmConfigEntry, resource_id: int, key: str) -> None:
        self.key = key
        super().__init__(entry, key, "proxy_host", resource_id)

    @property
    def is_on(self) -> bool | None:
        resource = self.resource
        if not isinstance(resource, ProxyHost):
            return None
        if self.key == "enabled":
            return resource.enabled
        return resource.nginx_online


async def async_setup_entry(
    hass: HomeAssistant, entry: NpmConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the reported configuration flags for all discovered proxy hosts."""

    def factory(kind: str, resource_id: int) -> list[NpmEntity]:
        return [
            NpmHostBinarySensor(entry, resource_id, key)
            for key in ("enabled", "nginx_online")
        ]

    track_resources(
        entry,
        async_add_entities,
        factory,
        include_certificates=False,
        platform="binary_sensor",
        representative_key="enabled",
    )
