"""Read-only native sensors for NPM and its observed resources."""

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType

from .coordinator import NpmConfigEntry, Snapshot
from .entity import NpmEntity, track_resources
from .models import Certificate, ProxyHost


@dataclass(frozen=True, kw_only=True)
class InstanceDescription(SensorEntityDescription):
    """Describe a central observed value."""

    value: Callable[[Snapshot], StateType]


@dataclass(frozen=True, kw_only=True)
class ResourceDescription(SensorEntityDescription):
    """Describe a value on one resource."""

    value: Callable[[ProxyHost | Certificate], StateType]


def _enabled_count(snapshot: Snapshot, enabled: bool) -> int | None:
    if any(host.enabled is None for host in snapshot.hosts.values()):
        return None
    return sum(host.enabled is enabled for host in snapshot.hosts.values())


def _nginx_count(snapshot: Snapshot) -> int | None:
    hosts = snapshot.hosts.values()
    if any(host.nginx_online is None for host in hosts):
        return None
    return sum(host.nginx_online is True for host in hosts)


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
        value=lambda s: _enabled_count(s, True),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    InstanceDescription(
        key="disabled_host_count",
        value=lambda s: _enabled_count(s, False),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    InstanceDescription(
        key="nginx_online_count",
        value=_nginx_count,
        state_class=SensorStateClass.MEASUREMENT,
    ),
)
CERTIFICATE_COUNT = InstanceDescription(
    key="certificate_count",
    value=lambda s: len(s.certificates) if s.certificates is not None else None,
    state_class=SensorStateClass.MEASUREMENT,
)


def _primary_domain(record: ProxyHost | Certificate) -> str | None:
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
        options=["http", "https"],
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


async def async_setup_entry(
    hass: HomeAssistant, entry: NpmConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up current and subsequently discovered sensors."""
    descriptions = INSTANCE_SENSORS
    if entry.runtime_data.monitor_certificates:
        descriptions = (*descriptions, CERTIFICATE_COUNT)
    async_add_entities(
        NpmInstanceSensor(entry, description) for description in descriptions
    )

    def factory(kind: str, resource_id: int) -> list[NpmEntity]:
        resource_descriptions = (
            PROXY_SENSORS if kind == "proxy_host" else CERTIFICATE_SENSORS
        )
        return [
            NpmResourceSensor(entry, kind, resource_id, description)
            for description in resource_descriptions
        ]

    track_resources(
        entry,
        async_add_entities,
        factory,
        include_certificates=entry.runtime_data.monitor_certificates,
        platform="sensor",
        representative_key="primary_domain",
    )
