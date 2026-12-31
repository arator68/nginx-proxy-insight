"""Read-only boolean configuration and reported nginx status."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import NpmConfigEntry
from .dead_host_entity import DEAD_HOST_BINARY_SENSORS, DeadHostFlag, DeadHostMatch
from .entity import NpmEntity, track_resources
from .host_health_entity import NpmHostAlarm
from .models import ProxyHost
from .probe_entity import NpmProbeEntity
from .redirection_entity import (
    REDIRECTION_BINARY_SENSORS,
    RedirectionFlag,
    RedirectionMatch,
)
from .stream_entity import STREAM_FLAGS, STREAM_PROBE_FLAGS, StreamFlag, StreamProbeFlag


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


class NpmProbeBinarySensor(NpmProbeEntity, BinarySensorEntity):
    """Report observed HTTP/TCP connectivity, not the configured flags."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, entry: NpmConfigEntry, resource_id: int, key: str) -> None:
        self.key = key
        super().__init__(entry, key, "proxy_host", resource_id)

    @property
    def is_on(self) -> bool | None:
        observation = self.observation
        if observation is None:
            return None
        if self.key == "proxy_http_reachable":
            return observation.http.reachable
        return observation.tcp_reachable


async def async_setup_entry(
    hass: HomeAssistant, entry: NpmConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the reported configuration flags for all discovered proxy hosts."""

    def factory(kind: str, resource_id: int) -> list[NpmEntity]:
        if kind == "dead_host":
            dead_hosts: list[NpmEntity] = [
                DeadHostFlag(entry, resource_id, key)
                for key in DEAD_HOST_BINARY_SENSORS
            ]
            if entry.runtime_data.dead_host_probes is not None:
                dead_hosts.append(DeadHostMatch(entry, resource_id))
            dead_hosts.extend(
                NpmHostAlarm(entry, resource_id, alarm, kind)
                for alarm in ("warning", "problem")
            )
            return dead_hosts
        if kind == "stream":
            streams: list[NpmEntity] = [
                StreamFlag(entry, resource_id, key) for key in STREAM_FLAGS
            ]
            if entry.runtime_data.stream_probes is not None:
                streams.extend(
                    StreamProbeFlag(entry, resource_id, key)
                    for key in STREAM_PROBE_FLAGS
                )
            streams.extend(
                NpmHostAlarm(entry, resource_id, alarm, kind)
                for alarm in ("warning", "problem")
            )
            return streams
        if kind == "redirection_host":
            redirects: list[NpmEntity] = [
                RedirectionFlag(entry, resource_id, key)
                for key in REDIRECTION_BINARY_SENSORS
            ]
            if entry.runtime_data.redirection_probes is not None:
                redirects.append(RedirectionMatch(entry, resource_id))
            redirects.extend(
                NpmHostAlarm(entry, resource_id, alarm, kind)
                for alarm in ("warning", "problem")
            )
            return redirects
        entities: list[NpmEntity] = [
            NpmHostBinarySensor(entry, resource_id, key)
            for key in ("enabled", "nginx_online")
        ]
        entities.extend(
            NpmHostAlarm(entry, resource_id, alarm) for alarm in ("warning", "problem")
        )
        if entry.runtime_data.probes is not None:
            entities.extend(
                NpmProbeBinarySensor(entry, resource_id, key)
                for key in ("proxy_http_reachable", "target_tcp_reachable")
            )
        return entities

    track_resources(
        entry,
        async_add_entities,
        factory,
        include_certificates=False,
        platform="binary_sensor",
        representative_key="enabled",
        include_redirections=True,
        include_streams=True,
        include_dead_hosts=True,
    )
