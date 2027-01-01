"""Collect NPM observations without inventing inventory or availability."""

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import tzinfo
from types import MappingProxyType

from aiohttp import ClientSession, DummyCookieJar
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AuthenticationFailed, NpmApi, NpmError, PasswordLoginDisabled
from .certificate_renewal import CertificateRenewal
from .const import (
    CONF_ALLOW_HTTP,
    CONF_AUTO_CLEANUP,
    CONF_CERTIFICATES,
    CONF_SERVER_PRODUCT,
    CONF_TLS_FINGERPRINT,
    DOMAIN,
    UPDATE_INTERVAL,
)
from .dead_host_coordinator import DeadHostCoordinator
from .health_store import HealthTracker
from .maintenance import MaintenanceController
from .models import (
    AccountScope,
    Certificate,
    DeadHost,
    Health,
    InvalidResponse,
    ProxyHost,
    RedirectionHost,
    Stream,
)
from .monitoring import (
    CONF_DEAD_HOST_SETTINGS,
    CONF_MAINTENANCE,
    CONF_STREAM_SETTINGS,
    MonitoringSettings,
    RedirectionPolicy,
    monitoring_signal,
    with_host_options,
    with_redirection_options,
)
from .probe_coordinator import ProbeCoordinator
from .redirection_coordinator import RedirectionCoordinator
from .stream_coordinator import StreamCoordinator

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Snapshot:
    """One validated observation; None certificates denotes no current inventory."""

    health: Health
    hosts: Mapping[int, ProxyHost]
    certificates: Mapping[int, Certificate] | None
    scope: AccountScope | None = None
    redirections: Mapping[int, RedirectionHost] | None = None
    streams: Mapping[int, Stream] | None = None
    dead_hosts: Mapping[int, DeadHost] | None = None


def make_api(
    hass: HomeAssistant,
    data: Mapping,
    *,
    session: ClientSession | None = None,
    certificate_timezone: tzinfo | None = None,
) -> NpmApi:
    """Use HA's connector with an isolated, automatically detached API session."""
    if session is None:
        session = async_create_clientsession(hass, cookie_jar=DummyCookieJar())
    return NpmApi(
        session,
        data[CONF_URL],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        allow_http=data.get(CONF_ALLOW_HTTP, False),
        expected_product=data.get(CONF_SERVER_PRODUCT),
        tls_fingerprint=data.get(CONF_TLS_FINGERPRINT),
        certificate_timezone=certificate_timezone,
    )


@contextmanager
def temporary_api(hass: HomeAssistant, data: Mapping) -> Iterator[NpmApi]:
    """Detach short-lived validation sessions without closing HA's connector."""
    session = async_create_clientsession(
        hass, auto_cleanup=False, cookie_jar=DummyCookieJar()
    )
    try:
        yield make_api(hass, data, session=session)
    finally:
        session.detach()


async def validate_access(api: NpmApi, *, certificates: bool) -> Health:
    """Validate all requested permissions before accepting configuration."""
    health = await api.health()
    if health.status != "OK" or health.setup is False:
        raise InvalidResponse("NPM is not ready")
    if health.password_login is False:
        raise PasswordLoginDisabled("Password authentication is disabled")
    await api.proxy_hosts()
    if certificates:
        await api.certificates()
    return health


class NpmCoordinator(DataUpdateCoordinator[Snapshot]):
    """Read NPM inventory and serialize explicit maintenance actions."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: NpmApi,
        *,
        certificate_timezone: tzinfo | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
            always_update=True,
        )
        self.api = api
        self.certificate_timezone = certificate_timezone
        self.auto_cleanup = entry.data.get(CONF_AUTO_CLEANUP, False)
        self.monitor_certificates = entry.data.get(CONF_CERTIFICATES, True)
        self._certificate_failed = False
        self._redirection_failed = False
        self._stream_failed = False
        self._dead_host_failed = False
        self.dead_host_probes: DeadHostCoordinator | None = None
        self.stream_probes: StreamCoordinator | None = None
        self.redirection_probes: RedirectionCoordinator | None = None
        self.monitoring = MonitoringSettings.from_options(entry.options)
        self.probes: ProbeCoordinator | None = None
        self.health_tracker: HealthTracker | None = None
        self.certificate_renewal = CertificateRenewal(self, entry)
        self.maintenance = MaintenanceController(self, entry)
        self.redirection_maintenance = MaintenanceController(
            self, entry, redirection=True
        )
        self.stream_maintenance = MaintenanceController(self, entry, stream=True)
        self.dead_host_maintenance = MaintenanceController(self, entry, dead_host=True)

    @callback
    def persist_local_maintenance(self, host_id: int, enabled: bool) -> None:
        """Persist a pause independently from the NPM activation sensor."""
        entry = self.maintenance.entry
        settings = MonitoringSettings.from_options(entry.options)
        override = settings.host_form(host_id)
        if override[CONF_MAINTENANCE] is enabled:
            return
        override[CONF_MAINTENANCE] = enabled
        self.hass.config_entries.async_update_entry(
            entry, options=with_host_options(entry.options, host_id, override)
        )
        self.monitoring = MonitoringSettings.from_options(entry.options)
        self.publish_maintenance(host_id)

    @callback
    def publish_maintenance(
        self, host_id: int, observed: ProxyHost | None = None
    ) -> None:
        """Publish confirmed readback without fabricating a new inventory sample."""
        if observed is not None:
            self.data = replace(
                self.data,
                hosts=MappingProxyType({**self.data.hosts, host_id: observed}),
            )
        if self.probes is not None:
            self.probes.async_invalidate_host(host_id)
        if self.health_tracker is not None:
            self.health_tracker.async_monitoring_changed()
        async_dispatcher_send(
            self.hass, monitoring_signal(self.maintenance.entry.entry_id)
        )

    @property
    def maintenance_busy(self) -> bool:
        return (
            self.certificate_renewal.busy
            or self.maintenance.busy
            or self.redirection_maintenance.busy
            or self.stream_maintenance.busy
            or self.dead_host_maintenance.busy
        )

    @property
    def redirection_maintenance_ids(self) -> frozenset[int]:
        """Current paused redirections, independent of proxy-host policies."""
        return frozenset(
            host_id
            for host_id in (self.data.redirections or {})
            if self.redirection_maintenance.policy(host_id).maintenance
        )

    @callback
    def persist_redirection_maintenance(self, host_id: int, enabled: bool) -> None:
        entry = self.redirection_maintenance.entry
        policy = RedirectionPolicy.from_options(entry.options, host_id)
        if policy.maintenance is enabled:
            return
        self.hass.config_entries.async_update_entry(
            entry,
            options=with_redirection_options(
                entry.options, host_id, replace(policy, maintenance=enabled)
            ),
        )
        self.publish_redirection_maintenance(host_id)

    @callback
    def publish_redirection_maintenance(
        self, host_id: int, observed: RedirectionHost | None = None
    ) -> None:
        """Publish readback and invalidate changed targets, not proxy observations."""
        if observed is not None and self.data.redirections is not None:
            self.data = replace(
                self.data,
                redirections=MappingProxyType(
                    {**self.data.redirections, host_id: observed}
                ),
            )
        if self.redirection_probes is not None:
            self.redirection_probes.async_inventory_changed()
        if self.health_tracker is not None:
            self.health_tracker.async_monitoring_changed()
        async_dispatcher_send(
            self.hass, monitoring_signal(self.redirection_maintenance.entry.entry_id)
        )

    @property
    def stream_maintenance_ids(self) -> frozenset[int]:
        return frozenset(
            key
            for key in (self.data.streams or {})
            if self.stream_maintenance.policy(key).maintenance
        )

    @callback
    def persist_stream_maintenance(self, host_id: int, enabled: bool) -> None:
        entry = self.stream_maintenance.entry
        policy = self.stream_maintenance.policy(host_id)
        if policy.maintenance is enabled:
            return
        self.hass.config_entries.async_update_entry(
            entry,
            options=with_redirection_options(
                entry.options,
                host_id,
                replace(policy, maintenance=enabled),
                CONF_STREAM_SETTINGS,
            ),
        )
        self.publish_stream_maintenance(host_id)

    @callback
    def publish_stream_maintenance(
        self, host_id: int, observed: Stream | None = None
    ) -> None:
        if observed is not None and self.data.streams is not None:
            self.data = replace(
                self.data,
                streams=MappingProxyType({**self.data.streams, host_id: observed}),
            )
        if self.stream_probes is not None:
            self.stream_probes.async_inventory_changed()
        if self.health_tracker is not None:
            self.health_tracker.async_monitoring_changed()
        async_dispatcher_send(
            self.hass, monitoring_signal(self.stream_maintenance.entry.entry_id)
        )

    @property
    def dead_host_maintenance_ids(self) -> frozenset[int]:
        return frozenset(
            key
            for key in (self.data.dead_hosts or {})
            if self.dead_host_maintenance.policy(key).maintenance
        )

    @callback
    def persist_dead_host_maintenance(self, host_id: int, enabled: bool) -> None:
        entry = self.dead_host_maintenance.entry
        policy = self.dead_host_maintenance.policy(host_id)
        if policy.maintenance is enabled:
            return
        self.hass.config_entries.async_update_entry(
            entry,
            options=with_redirection_options(
                entry.options,
                host_id,
                replace(policy, maintenance=enabled),
                CONF_DEAD_HOST_SETTINGS,
            ),
        )
        self.publish_dead_host_maintenance(host_id)

    @callback
    def publish_dead_host_maintenance(
        self, host_id: int, observed: DeadHost | None = None
    ) -> None:
        if observed is not None and self.data.dead_hosts is not None:
            self.data = replace(
                self.data,
                dead_hosts=MappingProxyType(
                    {**self.data.dead_hosts, host_id: observed}
                ),
            )
        if self.dead_host_probes is not None:
            self.dead_host_probes.async_inventory_changed()
        if self.health_tracker is not None:
            self.health_tracker.async_monitoring_changed()
        async_dispatcher_send(
            self.hass, monitoring_signal(self.dead_host_maintenance.entry.entry_id)
        )

    async def _read_scope(self) -> AccountScope | None:
        try:
            return await self.api.account_scope()
        except (NpmError, InvalidResponse):
            # A permission lookup failure is not proof of inventory completeness.
            return None

    async def _async_update_data(self) -> Snapshot:
        async with self.maintenance.lock:
            return await self._read_inventory()

    async def _read_inventory(self) -> Snapshot:
        try:
            health = await self.api.health()
            if health.status != "OK" or health.setup is False:
                raise InvalidResponse("NPM is not ready")
            before = (
                await self._read_scope()
                if self.auto_cleanup and health.supports_coupled_controls
                else None
            )
            hosts = await self.api.proxy_hosts()
            redirections = None
            try:
                observed_redirects = await self.api.redirection_hosts()
                redirections = MappingProxyType(
                    {item.id: item for item in observed_redirects}
                )
            except AuthenticationFailed:
                raise
            except (NpmError, InvalidResponse):
                if not self._redirection_failed:
                    _LOGGER.warning("NPM redirection host inventory is unavailable")
                self._redirection_failed = True
            else:
                if self._redirection_failed:
                    _LOGGER.info("NPM redirection host inventory is available again")
                self._redirection_failed = False
            streams = None
            try:
                observed_streams = await self.api.streams()
                streams = MappingProxyType({item.id: item for item in observed_streams})
            except AuthenticationFailed:
                raise
            except (NpmError, InvalidResponse):
                if not self._stream_failed:
                    _LOGGER.warning("NPM stream inventory is unavailable")
                self._stream_failed = True
            else:
                if self._stream_failed:
                    _LOGGER.info("NPM stream inventory is available again")
                self._stream_failed = False
            dead_hosts = None
            try:
                observed_dead_hosts = await self.api.dead_hosts()
                dead_hosts = MappingProxyType(
                    {item.id: item for item in observed_dead_hosts}
                )
            except AuthenticationFailed:
                raise
            except (NpmError, InvalidResponse):
                if not self._dead_host_failed:
                    _LOGGER.warning("NPM 404 host inventory is unavailable")
                self._dead_host_failed = True
            else:
                if self._dead_host_failed:
                    _LOGGER.info("NPM 404 host inventory is available again")
                self._dead_host_failed = False
            certs = None
            if self.monitor_certificates:
                try:
                    observed = await self.api.certificates()
                    certs = MappingProxyType({item.id: item for item in observed})
                except AuthenticationFailed:
                    raise
                except (NpmError, InvalidResponse):
                    # An optional section can be unavailable independently. Never
                    # treat it as an empty inventory or discard existing devices.
                    if not self._certificate_failed:
                        _LOGGER.warning("NPM certificate inventory is unavailable")
                    self._certificate_failed = True
                else:
                    if self._certificate_failed:
                        _LOGGER.info("NPM certificate inventory is available again")
                    self._certificate_failed = False
        except AuthenticationFailed as err:
            raise ConfigEntryAuthFailed("NPM authentication required") from err
        except (NpmError, InvalidResponse) as err:
            raise UpdateFailed("NPM inventory update failed") from err

        after = await self._read_scope() if before is not None else None
        scope = None
        if before is not None and before == after:
            # Missing resource fields can be displayed as unknown, but an
            # incomplete record must never establish deletion authority.
            scope = AccountScope(
                user_id=before.user_id,
                all_proxy_hosts=before.all_proxy_hosts
                and all(
                    host.domain_names is not None
                    and host.forward_host is not None
                    and host.forward_port is not None
                    and host.forward_scheme is not None
                    and host.enabled is not None
                    and host.certificate_id is not None
                    for host in hosts
                ),
                all_certificates=before.all_certificates
                and certs is not None
                and all(
                    cert.domain_names is not None
                    and cert.provider is not None
                    and cert.nice_name is not None
                    and cert.expires_on is not None
                    for cert in certs.values()
                ),
            )
        return Snapshot(
            health=health,
            hosts=MappingProxyType({item.id: item for item in hosts}),
            certificates=certs,
            scope=scope,
            redirections=redirections,
            streams=streams,
            dead_hosts=dead_hosts,
        )


type NpmConfigEntry = ConfigEntry[NpmCoordinator]
