"""Collect NPM observations without inventing inventory or availability."""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AuthenticationFailed, NpmApi, NpmError
from .const import (
    CONF_ALLOW_HTTP,
    CONF_AUTO_CLEANUP,
    CONF_CERTIFICATES,
    DOMAIN,
    UPDATE_INTERVAL,
)
from .health_store import HealthTracker
from .models import AccountScope, Certificate, Health, InvalidResponse, ProxyHost
from .monitoring import (
    CONF_MAINTENANCE,
    MonitoringSettings,
    monitoring_signal,
    with_host_options,
)
from .probe_coordinator import ProbeCoordinator

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Snapshot:
    """One validated observation; None certificates denotes no current inventory."""

    health: Health
    hosts: Mapping[int, ProxyHost]
    certificates: Mapping[int, Certificate] | None
    scope: AccountScope | None = None


def make_api(hass: HomeAssistant, data: Mapping) -> NpmApi:
    """Use Home Assistant's verified, centrally managed HTTP session."""
    return NpmApi(
        async_get_clientsession(hass),
        data[CONF_URL],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        allow_http=data.get(CONF_ALLOW_HTTP, False),
    )


async def validate_access(api: NpmApi, *, certificates: bool) -> None:
    """Validate all requested permissions before accepting configuration."""
    health = await api.health()
    if health.status != "OK" or health.setup is False:
        raise InvalidResponse("NPM is not ready")
    await api.proxy_hosts()
    if certificates:
        await api.certificates()


class NpmCoordinator(DataUpdateCoordinator[Snapshot]):
    """Read NPM inventory on a bounded schedule; no controls or writes."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: NpmApi) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
            always_update=True,
        )
        self.api = api
        self.auto_cleanup = entry.data.get(CONF_AUTO_CLEANUP, False)
        self.monitor_certificates = entry.data.get(CONF_CERTIFICATES, True)
        self._certificate_failed = False
        self.monitoring = MonitoringSettings.from_options(entry.options)
        self.probes: ProbeCoordinator | None = None
        self.health_tracker: HealthTracker | None = None

    @callback
    def async_set_maintenance(
        self, entry: ConfigEntry, host_id: int, enabled: bool
    ) -> None:
        """Persist a local policy change without an API write or entry reload."""
        if not self.last_update_success or host_id not in self.data.hosts:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="host_unavailable"
            )
        settings = MonitoringSettings.from_options(entry.options)
        override = settings.host_form(host_id)
        if override[CONF_MAINTENANCE] is enabled:
            return

        override[CONF_MAINTENANCE] = enabled
        options = with_host_options(entry.options, host_id, override)
        self.hass.config_entries.async_update_entry(entry, options=options)
        self.monitoring = MonitoringSettings.from_options(entry.options)

        # Invalidate only this host, even if a probe round is in progress.
        # This is not a new inventory observation or a fresh probe sample.
        if self.probes is not None:
            self.probes.async_invalidate_host(host_id)
        self.health_tracker.async_monitoring_changed()
        async_dispatcher_send(self.hass, monitoring_signal(entry.entry_id))

    async def _read_scope(self) -> AccountScope | None:
        try:
            return await self.api.account_scope()
        except (NpmError, InvalidResponse):
            # A permission lookup failure is not proof of inventory completeness.
            return None

    async def _async_update_data(self) -> Snapshot:
        try:
            health = await self.api.health()
            if health.status != "OK" or health.setup is False:
                raise InvalidResponse("NPM is not ready")
            before = (
                await self._read_scope()
                if self.auto_cleanup and health.version == "2.17.1"
                else None
            )
            hosts = await self.api.proxy_hosts()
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
        )


type NpmConfigEntry = ConfigEntry[NpmCoordinator]
