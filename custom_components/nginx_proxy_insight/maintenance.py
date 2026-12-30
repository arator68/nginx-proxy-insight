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
from .models import InvalidResponse, ProxyHostControl
from .monitoring import MonitoringSettings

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

    def __init__(self, coordinator: "NpmCoordinator", entry):
        self.coordinator = coordinator
        self.entry = entry
        self.store = maintenance_store(coordinator.hass, entry.entry_id)
        self.records: dict[int, MaintenanceRecord] = {}
        self.lock = asyncio.Lock()
        self.pending = 0
        self.storage_ok = True
        self.closing = False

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
            self.coordinator.persist_local_maintenance(host_id, True)
        if not self.storage_ok:
            for host_id in self.coordinator.data.hosts:
                if self.coordinator.monitoring.host(host_id).maintenance_npm:
                    self.coordinator.persist_local_maintenance(host_id, True)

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

    async def _read(self, host_id) -> ProxyHostControl:
        """Publish only actual API state, including unknown on failed readback."""
        coordinator = self.coordinator
        try:
            state = await coordinator.api.proxy_host_control(host_id)
        except (NpmError, InvalidResponse) as err:
            previous = coordinator.data.hosts.get(host_id)
            if previous is not None:
                coordinator.publish_maintenance(
                    host_id, replace(previous, enabled=None, nginx_online=None)
                )
            raise _error("maintenance_api") from err
        coordinator.publish_maintenance(host_id, state.host)
        return state

    async def _write(self, host_id, enabled, identity) -> ProxyHostControl:
        """Do not retry failed writes, even when the API outcome is ambiguous."""
        error = None
        try:
            await self.coordinator.api.set_proxy_enabled(host_id, enabled)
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
                await self._set(host_id, enabled)
        finally:
            self.pending -= 1

    async def _set(self, host_id, enabled):
        coordinator = self.coordinator
        if not coordinator.last_update_success or host_id not in coordinator.data.hosts:
            raise _error("host_unavailable")
        policy = MonitoringSettings.from_options(self.entry.options).host(host_id)
        record = self.records.get(host_id)
        if not policy.maintenance_npm and record is None:
            coordinator.persist_local_maintenance(host_id, enabled)
            return
        if not self.storage_ok:
            raise _error("maintenance_storage")
        if enabled and record is not None:
            if record.phase in ("disable_pending", "restore_pending"):
                raise _error("maintenance_conflict")
            return
        if not enabled and record is None:
            # Local maintenance from earlier versions never confers ownership.
            coordinator.persist_local_maintenance(host_id, False)
            return
        try:
            health = await coordinator.api.health()
        except (NpmError, InvalidResponse) as err:
            raise _error("maintenance_api") from err
        if health.version != "2.17.1" or health.status != "OK" or health.setup is False:
            raise _error("maintenance_unsupported")
        state = await self._read(host_id)
        if enabled:
            # Avoid cutting off the integration's own API route.
            origin = URL(self.entry.data["url"]).host.rstrip(".").casefold()
            for domain in state.host.domain_names or ():
                name = domain.rstrip(".").casefold()
                if origin == name or (
                    name.startswith("*.") and origin.endswith(name[1:])
                ):
                    raise _error("maintenance_self_proxy")
            phase = "disable_pending" if state.host.enabled else "preexisting_disabled"
            record = MaintenanceRecord(phase, state.identity, state.revision)
            await self._save(host_id, record)
            coordinator.persist_local_maintenance(host_id, True)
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
            coordinator.persist_local_maintenance(host_id, False)
