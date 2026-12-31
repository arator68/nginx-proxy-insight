"""Read-only native sensors for NPM and its observed resources."""

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType

from .coordinator import NpmConfigEntry, Snapshot
from .dead_host_entity import (
    DEAD_HOST_COUNTS,
    DEAD_HOST_PROBE_SENSORS,
    DEAD_HOST_SENSORS,
    DeadHostConfigSensor,
    DeadHostCountSensor,
    DeadHostProbeSensor,
)
from .dead_host_overview import PROBE_COUNT_KEYS as DEAD_HOST_PROBE_COUNT_KEYS
from .entity import NpmEntity, track_resources
from .health_sensor import NpmHealthSensor
from .history_sensor import HISTORY_SENSORS, NpmHistorySensor
from .host_health_entity import NpmHostHealthSensor
from .models import Certificate, DeadHost, ProxyHost, RedirectionHost
from .overview import enabled_count, nginx_count, probe_counts
from .overview_sensor import NpmOverviewSensor
from .probe_entity import NpmProbeEntity
from .redirection_entity import (
    REDIRECTION_COUNTS,
    REDIRECTION_PROBE_SENSORS,
    REDIRECTION_SENSORS,
    RedirectionConfigSensor,
    RedirectionCountSensor,
    RedirectionProbeSensor,
)
from .stream_entity import (
    STREAM_COUNTS,
    STREAM_SENSORS,
    StreamConfigSensor,
    StreamCountSensor,
    StreamTimeSensor,
)
from .stream_overview import PROBE_COUNT_KEYS as STREAM_PROBE_COUNT_KEYS


@dataclass(frozen=True, kw_only=True)
class InstanceDescription(SensorEntityDescription):
    """Describe a central observed value."""

    value: Callable[[Snapshot], StateType]


@dataclass(frozen=True, kw_only=True)
class ResourceDescription(SensorEntityDescription):
    """Describe a value on one resource."""

    value: Callable[[ProxyHost | Certificate | RedirectionHost | DeadHost], StateType]


INSTANCE_SENSORS = (
    InstanceDescription(
        key="api_status",
        device_class=SensorDeviceClass.ENUM,
        options=["ok", "other"],
        value=lambda s: "ok" if s.health.status == "OK" else "other",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    InstanceDescription(
        key="version",
        value=lambda s: s.health.version,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    InstanceDescription(
        key="proxy_host_count",
        value=lambda s: len(s.hosts),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    InstanceDescription(
        key="enabled_host_count",
        value=lambda s: enabled_count(s, True),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    InstanceDescription(
        key="disabled_host_count",
        value=lambda s: enabled_count(s, False),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    InstanceDescription(
        key="nginx_online_count",
        value=nginx_count,
        state_class=SensorStateClass.MEASUREMENT,
    ),
)
CERTIFICATE_COUNT = InstanceDescription(
    key="certificate_count",
    value=lambda s: len(s.certificates) if s.certificates is not None else None,
    state_class=SensorStateClass.MEASUREMENT,
)


def _primary_domain(
    record: ProxyHost | Certificate | RedirectionHost | DeadHost,
) -> str | None:
    if record.domain_names:
        # A HA state is limited to 255 characters. The complete reported list
        # remains accessible in attributes even for unusually long names.
        domain = record.domain_names[0]
        return domain if len(domain) <= 255 else None
    return None


PROXY_SENSORS = (
    ResourceDescription(key="primary_domain", value=_primary_domain),
    ResourceDescription(key="forward_host", value=lambda r: r.forward_host),
    ResourceDescription(key="forward_port", value=lambda r: r.forward_port),
    ResourceDescription(
        key="forward_scheme",
        device_class=SensorDeviceClass.ENUM,
        options=["http", "https", "path", "empty", "grpc", "grpcs"],
        value=lambda r: r.forward_scheme,
    ),
    ResourceDescription(key="certificate_id", value=lambda r: r.certificate_id),
)
CERTIFICATE_SENSORS = (
    ResourceDescription(key="primary_domain", value=_primary_domain),
    ResourceDescription(key="provider", value=lambda r: r.provider),
    ResourceDescription(
        key="expires_on",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda r: r.expires_on,
    ),
)


class NpmInstanceSensor(NpmEntity, SensorEntity):
    """Expose one central value calculated from the current snapshot."""

    entity_description: InstanceDescription

    def __init__(self, entry: NpmConfigEntry, description: InstanceDescription) -> None:
        self.entity_description = description
        super().__init__(entry, description.key)

    @property
    def native_value(self):
        return self.entity_description.value(self.coordinator.data)

    @property
    def available(self) -> bool:
        if self.entity_description.key == "certificate_count":
            return super().available and self.coordinator.data.certificates is not None
        return super().available


class NpmResourceSensor(NpmEntity, SensorEntity):
    """Expose one current value from an observed proxy host or certificate."""

    entity_description: ResourceDescription

    def __init__(
        self,
        entry: NpmConfigEntry,
        kind: str,
        resource_id: int,
        description: ResourceDescription,
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key, kind, resource_id)

    @property
    def native_value(self):
        record = self.resource
        if record is None:
            return None
        value = self.entity_description.value(record)
        if isinstance(value, str) and len(value) > 255:
            return None
        return value

    @property
    def extra_state_attributes(self):
        record = self.resource
        if record is not None and self.entity_description.key == "primary_domain":
            return {
                "resource_id": record.id,
                "domain_names": (
                    list(record.domain_names)
                    if record.domain_names is not None
                    else None
                ),
            }
        return None


PROBE_HOST_SENSORS = (
    SensorEntityDescription(key="proxy_http_status"),
    SensorEntityDescription(
        key="proxy_response_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
)

PROBE_COUNT_SENSORS = (
    SensorEntityDescription(
        key="proxy_reachable_count", state_class=SensorStateClass.MEASUREMENT
    ),
    SensorEntityDescription(
        key="proxy_unreachable_count", state_class=SensorStateClass.MEASUREMENT
    ),
    SensorEntityDescription(
        key="proxy_unverified_count", state_class=SensorStateClass.MEASUREMENT
    ),
)


class NpmProbeHostSensor(NpmProbeEntity, SensorEntity):
    """Expose the actual response code and time, unknown on connection failure."""

    def __init__(
        self,
        entry: NpmConfigEntry,
        resource_id: int,
        description: SensorEntityDescription,
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key, "proxy_host", resource_id)

    @property
    def native_value(self) -> int | float | None:
        observation = self.observation
        if observation is None:
            return None
        if self.entity_description.key == "proxy_http_status":
            return observation.http.status
        return observation.http.response_ms


class NpmProbeCountSensor(NpmProbeEntity, SensorEntity):
    """Count known HTTP results separately from unverified enabled hosts."""

    def __init__(
        self, entry: NpmConfigEntry, description: SensorEntityDescription
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key)

    @property
    def native_value(self) -> int | None:
        observations = self.coordinator.probes.data
        if observations is None:
            return None
        return probe_counts(self.coordinator.data.hosts, observations)[
            self.entity_description.key
        ]


async def async_setup_entry(
    hass: HomeAssistant, entry: NpmConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up current and subsequently discovered sensors."""
    async_add_entities([NpmOverviewSensor(entry), NpmHealthSensor(entry)])
    descriptions = INSTANCE_SENSORS
    if entry.runtime_data.monitor_certificates:
        descriptions = (*descriptions, CERTIFICATE_COUNT)
    async_add_entities(
        NpmInstanceSensor(entry, description) for description in descriptions
    )

    if entry.runtime_data.probes is not None:
        async_add_entities(
            NpmProbeCountSensor(entry, description)
            for description in PROBE_COUNT_SENSORS
        )

    async_add_entities(
        RedirectionCountSensor(entry, description)
        for description in REDIRECTION_COUNTS
        if entry.runtime_data.redirection_probes is not None
        or description.key
        in (
            "redirection_host_count",
            "redirection_enabled_count",
            "redirection_online_count",
            "redirection_maintenance_count",
        )
    )

    async_add_entities(
        StreamCountSensor(entry, description)
        for description in STREAM_COUNTS
        if entry.runtime_data.stream_probes is not None
        or description.key not in STREAM_PROBE_COUNT_KEYS
    )

    async_add_entities(
        DeadHostCountSensor(entry, description)
        for description in DEAD_HOST_COUNTS
        if entry.runtime_data.dead_host_probes is not None
        or description.key not in DEAD_HOST_PROBE_COUNT_KEYS
    )

    def factory(kind: str, resource_id: int) -> list[NpmEntity]:
        if kind == "dead_host":
            dead_hosts: list[NpmEntity] = [
                NpmResourceSensor(entry, kind, resource_id, PROXY_SENSORS[0]),
                *(
                    DeadHostConfigSensor(entry, resource_id, description)
                    for description in DEAD_HOST_SENSORS
                ),
            ]
            if entry.runtime_data.dead_host_probes is not None:
                dead_hosts.extend(
                    DeadHostProbeSensor(entry, resource_id, description)
                    for description in DEAD_HOST_PROBE_SENSORS
                )
                dead_hosts.extend(
                    NpmHistorySensor(entry, resource_id, description, kind)
                    for description in HISTORY_SENSORS
                )
            dead_hosts.append(NpmHostHealthSensor(entry, resource_id, kind))
            return dead_hosts
        if kind == "stream":
            streams: list[NpmEntity] = [
                StreamConfigSensor(entry, resource_id, description)
                for description in STREAM_SENSORS
            ]
            if entry.runtime_data.stream_probes is not None:
                streams.append(StreamTimeSensor(entry, resource_id))
                streams.extend(
                    NpmHistorySensor(entry, resource_id, description, kind)
                    for description in HISTORY_SENSORS
                )
            streams.append(NpmHostHealthSensor(entry, resource_id, kind))
            return streams
        if kind == "redirection_host":
            redirects: list[NpmEntity] = [
                NpmResourceSensor(entry, kind, resource_id, PROXY_SENSORS[0]),
                *(
                    RedirectionConfigSensor(entry, resource_id, description)
                    for description in REDIRECTION_SENSORS
                ),
            ]
            if entry.runtime_data.redirection_probes is not None:
                redirects.extend(
                    RedirectionProbeSensor(entry, resource_id, description)
                    for description in REDIRECTION_PROBE_SENSORS
                )
                redirects.extend(
                    NpmHistorySensor(entry, resource_id, description, kind)
                    for description in HISTORY_SENSORS
                )
            redirects.append(NpmHostHealthSensor(entry, resource_id, kind))
            return redirects
        resource_descriptions = (
            PROXY_SENSORS if kind == "proxy_host" else CERTIFICATE_SENSORS
        )
        entities: list[NpmEntity] = [
            NpmResourceSensor(entry, kind, resource_id, description)
            for description in resource_descriptions
        ]
        if kind == "proxy_host":
            entities.append(NpmHostHealthSensor(entry, resource_id))
        if kind == "proxy_host" and entry.runtime_data.probes is not None:
            entities.extend(
                NpmProbeHostSensor(entry, resource_id, description)
                for description in PROBE_HOST_SENSORS
            )
            entities.extend(
                NpmHistorySensor(entry, resource_id, description)
                for description in HISTORY_SENSORS
            )
        return entities

    track_resources(
        entry,
        async_add_entities,
        factory,
        include_certificates=entry.runtime_data.monitor_certificates,
        platform="sensor",
        representative_key="primary_domain",
        include_redirections=True,
        include_streams=True,
        include_dead_hosts=True,
    )
