"""Shared instance and resource identity for native HA entities."""

from collections.abc import Callable, Mapping

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NpmConfigEntry, NpmCoordinator
from .models import (
    Certificate,
    DeadHost,
    ProxyHost,
    RedirectionHost,
    Stream,
    resource_identity,
)
from .monitoring import monitoring_signal


def instance_identity(entry: NpmConfigEntry) -> str:
    """Permanent identity independent of host or account names."""
    return f"{entry.entry_id}:instance"


def proxy_name(host: ProxyHost) -> str:
    """Prefer a reported domain while retaining an ID-based fallback."""
    return host.domain_names[0] if host.domain_names else f"Proxy host {host.id}"


def redirection_name(host: RedirectionHost) -> str:
    """Use a reported domain while keeping the resource ID stable."""
    return host.domain_names[0] if host.domain_names else f"Redirection host {host.id}"


def dead_host_name(host: DeadHost) -> str:
    """Use the primary reported domain or a stable ID fallback."""
    return host.domain_names[0] if host.domain_names else f"404 host {host.id}"


def stream_name(host: Stream) -> str:
    """Streams have no domain name; use the configured listener port."""
    return (
        f"Stream {host.incoming_port}"
        if host.incoming_port is not None
        else f"Stream #{host.id}"
    )


def certificate_name(cert: Certificate) -> str:
    """Use certificate display name, known domain, or a stable ID label."""
    if cert.nice_name:
        return cert.nice_name
    return cert.domain_names[0] if cert.domain_names else f"Certificate {cert.id}"


class NpmEntity(CoordinatorEntity[NpmCoordinator]):
    """Native name, stable IDs and coordinator-managed availability."""

    _attr_has_entity_name = True

    def __init__(
        self,
        entry: NpmConfigEntry,
        key: str,
        kind: str | None = None,
        resource_id: int | None = None,
    ) -> None:
        super().__init__(entry.runtime_data, context=(kind, resource_id, key))
        self._entry = entry
        self.kind = kind
        self.resource_id = resource_id
        device_id = (
            instance_identity(entry)
            if kind is None
            else resource_identity(entry.entry_id, kind, resource_id)
        )
        self._attr_unique_id = f"{device_id}:{key}"
        self._attr_translation_key = key
        self._attr_device_info = self._device_info(device_id)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.kind != "certificate":
            self.async_on_remove(
                async_dispatcher_connect(
                    self.hass,
                    monitoring_signal(self._entry.entry_id),
                    self._handle_coordinator_update,
                )
            )

    @property
    def resource(
        self,
    ) -> ProxyHost | Certificate | RedirectionHost | Stream | DeadHost | None:
        """Resolve the current observed record; never expose stale values."""
        if self.kind == "proxy_host":
            return self.coordinator.data.hosts.get(self.resource_id)
        if self.kind == "redirection_host":
            redirects = self.coordinator.data.redirections
            return redirects.get(self.resource_id) if redirects is not None else None
        if self.kind == "dead_host":
            hosts = self.coordinator.data.dead_hosts
            return hosts.get(self.resource_id) if hosts is not None else None
        if self.kind == "stream":
            streams = self.coordinator.data.streams
            return streams.get(self.resource_id) if streams is not None else None
        if self.kind == "certificate":
            certs = self.coordinator.data.certificates
            return certs.get(self.resource_id) if certs is not None else None
        return None

    def _device_info(self, device_id: str) -> DeviceInfo:
        if self.kind is None:
            return DeviceInfo(
                identifiers={(DOMAIN, device_id)},
                name=self._entry.title,
                model=self.coordinator.data.health.product_name,
                sw_version=self.coordinator.data.health.version,
                configuration_url=self._entry.data["url"],
            )

        resource = self.resource
        if isinstance(resource, ProxyHost):
            name, model = proxy_name(resource), "Proxy host"
        elif isinstance(resource, RedirectionHost):
            name, model = redirection_name(resource), "Redirection host"
        elif isinstance(resource, DeadHost):
            name, model = dead_host_name(resource), "404 host"
        elif isinstance(resource, Stream):
            name, model = stream_name(resource), "Stream"
        else:
            name, model = certificate_name(resource), "SSL certificate"
        parent = dr.async_get(self.coordinator.hass).async_get_device_by_identifier(
            (DOMAIN, instance_identity(self._entry)), self._entry.entry_id
        )
        return DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=name,
            via_device_id=parent.id,
            model=model,
        )

    @property
    def available(self) -> bool:
        """A missing record is unavailable, not off or zero."""
        return super().available and (self.kind is None or self.resource is not None)


@callback
def track_resources(
    entry: NpmConfigEntry,
    async_add_entities: AddEntitiesCallback,
    factory: Callable[[str, int], list[NpmEntity]],
    *,
    include_certificates: bool,
    platform: str,
    representative_key: str,
    include_redirections: bool = False,
    include_streams: bool = False,
    include_dead_hosts: bool = False,
) -> None:
    """Add newly observed resources; keep absent ones unavailable until verified."""
    known: set[tuple[str, int]] = set()
    coordinator = entry.runtime_data

    @callback
    def add_new_entities() -> None:
        if not coordinator.last_update_success:
            return
        groups: list[tuple[str, Mapping]] = [("proxy_host", coordinator.data.hosts)]
        if include_certificates and coordinator.data.certificates is not None:
            groups.append(("certificate", coordinator.data.certificates))

        if include_redirections and coordinator.data.redirections is not None:
            groups.append(("redirection_host", coordinator.data.redirections))

        if include_streams and coordinator.data.streams is not None:
            groups.append(("stream", coordinator.data.streams))

        if include_dead_hosts and coordinator.data.dead_hosts is not None:
            groups.append(("dead_host", coordinator.data.dead_hosts))

        new: list[NpmEntity] = []
        for kind, records in groups:
            for resource_id in records:
                identity = (kind, resource_id)
                key = (
                    "stream_incoming_port"
                    if kind == "stream" and representative_key == "primary_domain"
                    else representative_key
                )
                unique_id = (
                    f"{resource_identity(entry.entry_id, kind, resource_id)}" f":{key}"
                )
                registered = er.async_get(coordinator.hass).async_get_entity_id(
                    platform, DOMAIN, unique_id
                )
                if identity not in known or registered is None:
                    new.extend(factory(kind, resource_id))
                    known.add(identity)
        if new:
            async_add_entities(new)

    add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(add_new_entities))


@callback
def track_device_metadata(entry: NpmConfigEntry) -> None:
    """Refresh reported device labels and version without overwriting user names."""
    coordinator = entry.runtime_data

    @callback
    def update_metadata() -> None:
        if not coordinator.last_update_success:
            return
        registry = dr.async_get(coordinator.hass)
        instance = registry.async_get_device_by_identifier(
            (DOMAIN, instance_identity(entry)), entry.entry_id
        )
        if instance and instance.sw_version != coordinator.data.health.version:
            registry.async_update_device(
                instance.id, sw_version=coordinator.data.health.version
            )
        groups = [("proxy_host", coordinator.data.hosts, proxy_name)]
        if coordinator.data.certificates is not None:
            groups.append(
                ("certificate", coordinator.data.certificates, certificate_name)
            )
        if coordinator.data.redirections is not None:
            groups.append(
                ("redirection_host", coordinator.data.redirections, redirection_name)
            )
        if coordinator.data.streams is not None:
            groups.append(("stream", coordinator.data.streams, stream_name))
        if coordinator.data.dead_hosts is not None:
            groups.append(("dead_host", coordinator.data.dead_hosts, dead_host_name))
        for kind, records, name_func in groups:
            for resource_id, record in records.items():
                device = registry.async_get_device_by_identifier(
                    (DOMAIN, resource_identity(entry.entry_id, kind, resource_id)),
                    entry.entry_id,
                )
                name = name_func(record)
                if device and device.name != name:
                    registry.async_update_device(device.id, name=name)

    entry.async_on_unload(coordinator.async_add_listener(update_metadata))
