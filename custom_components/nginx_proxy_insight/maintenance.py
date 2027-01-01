"""Explicit, journaled maintenance controls; never write NPM during polling."""

import asyncio
import logging
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from yarl import URL

from .api import NpmError
from .const import DOMAIN
from .models import (
    DeadHostControl,
    InvalidResponse,
    ProxyHostControl,
    RedirectionHostControl,
    Stream,
    StreamControl,
)
from .monitoring import (
    CONF_DEAD_HOST_SETTINGS,
    CONF_STREAM_SETTINGS,
    MonitoringSettings,
    RedirectionPolicy,
)

if TYPE_CHECKING:
    from .coordinator import NpmCoordinator

_LOGGER = logging.getLogger(__name__)
_PHASES = {
    "disable_pending",
    "disabled_by_maintenance",
    "preexisting_disabled",
    "restore_pending",
}


def maintenance_store(hass, entry_id):
    """Persist restoration ownership separately from the monitoring settings."""
    return Store(hass, 1, f"{DOMAIN}.maintenance.{entry_id}", atomic_writes=True)


def redirection_maintenance_store(hass, entry_id):
    """Separate transaction journal; existing proxy journal is unchanged."""
    return Store(
        hass, 1, f"{DOMAIN}.redirection_maintenance.{entry_id}", atomic_writes=True
    )


def stream_maintenance_store(hass, entry_id):
    """Independent transaction ownership for stream IDs."""
    return Store(hass, 1, f"{DOMAIN}.stream_maintenance.{entry_id}", atomic_writes=True)


def dead_host_maintenance_store(hass, entry_id):
    """Independent transaction ownership for NPM 404 host IDs."""
    return Store(
        hass, 1, f"{DOMAIN}.dead_host_maintenance.{entry_id}", atomic_writes=True
    )


def _error(key):
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


@dataclass(frozen=True, slots=True)
class MaintenanceRecord:
    """Evidence recorded before and after the single explicit NPM action."""

    phase: str
    identity: str
    revision: str


class MaintenanceController:
    """Coordinate local pause and optional NPM activation safely across reloads."""

    def __init__(
        self,
        coordinator: "NpmCoordinator",
        entry,
        *,
        redirection=False,
        stream=False,
        dead_host=False,
    ):
        self.coordinator = coordinator
        self.entry = entry
        self.redirection = redirection
        self.stream = stream
        self.dead_host = dead_host
        store = (
            dead_host_maintenance_store
            if dead_host
            else (
                stream_maintenance_store
                if stream
                else redirection_maintenance_store if redirection else maintenance_store
            )
        )
        self.store = store(coordinator.hass, entry.entry_id)
        self.records: dict[int, MaintenanceRecord] = {}
        self.lock = (
            coordinator.maintenance.lock
            if redirection or stream or dead_host
            else asyncio.Lock()
        )
        self.pending = 0
        self.storage_ok = True
        self.closing = False

    @property
    def hosts(self):
        if self.dead_host:
            return self.coordinator.data.dead_hosts or {}
        if self.stream:
            return self.coordinator.data.streams or {}
        if self.redirection:
            return self.coordinator.data.redirections or {}
        return self.coordinator.data.hosts

    def policy(self, host_id):
        if self.dead_host:
            return RedirectionPolicy.from_options(
                self.entry.options, host_id, CONF_DEAD_HOST_SETTINGS
            )
        if self.stream:
            return RedirectionPolicy.from_options(
                self.entry.options, host_id, CONF_STREAM_SETTINGS
            )
        if self.redirection:
            return RedirectionPolicy.from_options(self.entry.options, host_id)
        return MonitoringSettings.from_options(self.entry.options).host(host_id)

    def persist(self, host_id, enabled):
        if self.dead_host:
            self.coordinator.persist_dead_host_maintenance(host_id, enabled)
        elif self.stream:
            self.coordinator.persist_stream_maintenance(host_id, enabled)
        elif self.redirection:
            self.coordinator.persist_redirection_maintenance(host_id, enabled)
        else:
            self.coordinator.persist_local_maintenance(host_id, enabled)

    def publish(self, host_id, observed):
        if self.dead_host:
            self.coordinator.publish_dead_host_maintenance(host_id, observed)
        elif self.stream:
            self.coordinator.publish_stream_maintenance(host_id, observed)
        elif self.redirection:
            self.coordinator.publish_redirection_maintenance(host_id, observed)
        else:
            self.coordinator.publish_maintenance(host_id, observed)

    @property
    def busy(self) -> bool:
        return bool(self.pending)

    async def async_load(self) -> None:
        """Restore pauses without performing any NPM control on startup."""
        try:
            data = await self.store.async_load()
            if data is not None:
                records = {}
                for key, raw in data["hosts"].items():
                    host_id = int(key)
                    record = MaintenanceRecord(**raw)
                    if (
                        host_id < 1
                        or str(host_id) != key
                        or record.phase not in _PHASES
                        or not isinstance(record.identity, str)
                        or len(record.identity) != 64
                        or not all(c in "0123456789abcdef" for c in record.identity)
                        or not isinstance(record.revision, str)
                        or not record.revision
                    ):
                        raise ValueError("Invalid maintenance journal")
                    records[host_id] = record
                self.records = records
        except (
            HomeAssistantError,
            OSError,
            TypeError,
            ValueError,
            KeyError,
            AttributeError,
        ):
            self.storage_ok = False
            _LOGGER.error(
                "Cannot load NPM maintenance journal; coupled controls blocked"
            )
        # Never resume monitoring a transaction whose ownership is uncertain.
        for host_id in self.records:
            self.persist(host_id, True)
        if not self.storage_ok:
            for host_id in self.hosts:
                if self.policy(host_id).maintenance_npm:
                    self.persist(host_id, True)

    async def _save(self, host_id, record: MaintenanceRecord | None):
        records = dict(self.records)
        if record is None:
            records.pop(host_id, None)
        else:
            records[host_id] = record
        try:
            await self.store.async_save(
                {"hosts": {str(key): asdict(value) for key, value in records.items()}}
            )
        except (HomeAssistantError, OSError) as err:
            self.storage_ok = False
            raise _error("maintenance_storage") from err
        self.records = records

    async def _read(
        self, host_id
    ) -> ProxyHostControl | RedirectionHostControl | StreamControl | DeadHostControl:
        """Publish only actual API state, including unknown on failed readback."""
        coordinator = self.coordinator
        try:
            read = (
                coordinator.api.dead_host_control
                if self.dead_host
                else (
                    coordinator.api.stream_control
                    if self.stream
                    else (
                        coordinator.api.redirection_host_control
                        if self.redirection
                        else coordinator.api.proxy_host_control
                    )
                )
            )
            state = await read(host_id)
        except (NpmError, InvalidResponse) as err:
            previous = self.hosts.get(host_id)
            if previous is not None:
                self.publish(
                    host_id, replace(previous, enabled=None, nginx_online=None)
                )
            raise _error("maintenance_api") from err
        self.publish(host_id, state.host)
        return state

    async def _write(
        self, host_id, enabled, identity
    ) -> ProxyHostControl | RedirectionHostControl | StreamControl | DeadHostControl:
        """Do not retry failed writes, even when the API outcome is ambiguous."""
        error = None
        try:
            api = self.coordinator.api
            write = (
                api.set_dead_host_enabled
                if self.dead_host
                else (
                    api.set_stream_enabled
                    if self.stream
                    else (
                        api.set_redirection_enabled
                        if self.redirection
                        else api.set_proxy_enabled
                    )
                )
            )
            await write(host_id, enabled)
        except (NpmError, InvalidResponse) as err:
            error = err
        state = await self._read(host_id)
        if error is not None or state.host.enabled is not enabled:
            raise _error("maintenance_api") from error
        if state.identity != identity:
            raise _error("maintenance_conflict")
        return state

    async def async_set(self, host_id: int, enabled: bool) -> None:
        """Serialize inventory reads and user actions; preserve local-only default."""
        if self.closing:
            raise _error("host_unavailable")
        self.pending += 1
        try:
            async with self.lock:
                if self.closing:
                    raise _error("host_unavailable")
                await self._set(host_id, enabled)
        finally:
            self.pending -= 1

    async def _set(self, host_id, enabled):
        coordinator = self.coordinator
        if not coordinator.last_update_success or host_id not in self.hosts:
            raise _error("host_unavailable")
        policy = self.policy(host_id)
        record = self.records.get(host_id)
        if not policy.maintenance_npm and record is None:
            self.persist(host_id, enabled)
            return
        if not self.storage_ok:
            raise _error("maintenance_storage")
        if enabled and record is not None:
            if record.phase in ("disable_pending", "restore_pending"):
                raise _error("maintenance_conflict")
            return
        if not enabled and record is None:
            # Local maintenance from earlier versions never confers ownership.
            self.persist(host_id, False)
            return
        if coordinator.certificate_renewal.busy:
            raise _error("renewal_busy")
        try:
            health = await coordinator.api.health()
        except (NpmError, InvalidResponse) as err:
            raise _error("maintenance_api") from err
        if (
            not health.supports_coupled_controls
            or health.status != "OK"
            or health.setup is False
        ):
            raise _error("maintenance_unsupported")
        state = await self._read(host_id)
        if enabled:
            # Avoid cutting off the integration's own API route.
            api_url = URL(self.entry.data["url"])
            origin = api_url.host.rstrip(".").casefold()
            if isinstance(state.host, Stream):
                if (
                    state.host.tcp_forwarding
                    and state.host.incoming_port == api_url.port
                ):
                    raise _error("maintenance_self_proxy")
                domains = ()
            else:
                domains = state.host.domain_names or ()
            for domain in domains:
                name = domain.rstrip(".").casefold()
                if origin == name or (
                    name.startswith("*.") and origin.endswith(name[1:])
                ):
                    raise _error("maintenance_self_proxy")
            phase = "disable_pending" if state.host.enabled else "preexisting_disabled"
            record = MaintenanceRecord(phase, state.identity, state.revision)
            await self._save(host_id, record)
            self.persist(host_id, True)
            if state.host.enabled:
                observed = await self._write(host_id, False, state.identity)
                await self._save(
                    host_id,
                    MaintenanceRecord(
                        "disabled_by_maintenance", observed.identity, observed.revision
                    ),
                )
        else:
            if state.identity != record.identity:
                raise _error("maintenance_conflict")
            if not state.host.enabled and record.phase != "preexisting_disabled":
                if (
                    record.phase == "disable_pending"
                    or state.revision != record.revision
                ):
                    raise _error("maintenance_conflict")
                await self._save(host_id, replace(record, phase="restore_pending"))
                await self._write(host_id, True, record.identity)
            await self._save(host_id, None)
            self.persist(host_id, False)
