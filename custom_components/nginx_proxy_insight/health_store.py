"""Connect the health monitor to HA updates and private per-entry storage."""

import logging
from functools import partial
from time import time

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .health import HealthMonitor, build_group

_LOGGER = logging.getLogger(__name__)

PROBE_GROUPS = {
    "proxy_host": "probes",
    "redirection_host": "redirection_probes",
    "stream": "stream_probes",
    "dead_host": "dead_host_probes",
}
EXTRA_GROUPS = {
    "redirection_host": ("redirections", "redirection_maintenance_ids"),
    "stream": ("streams", "stream_maintenance_ids"),
    "dead_host": ("dead_hosts", "dead_host_maintenance_ids"),
}


def health_store(hass: HomeAssistant, entry_id: str) -> Store:
    """Store only the local instance's bounded incident history."""
    return Store(hass, 1, f"{DOMAIN}.health.{entry_id}", atomic_writes=True)


class HealthTracker:
    """Subscribe before platforms so sensors always see one backend snapshot."""

    def __init__(self, coordinator, entry) -> None:
        self.coordinator = coordinator
        self.entry = entry
        self.monitor = HealthMonitor()
        self.store = health_store(coordinator.hass, entry.entry_id)
        self._closed = False
        self._pending = False
        self.probe_coordinators = {
            kind: getattr(coordinator, attr) for kind, attr in PROBE_GROUPS.items()
        }
        self._generations = {}

    async def async_start(self) -> None:
        try:
            self.monitor.load(await self.store.async_load(), int(time()))
        except (HomeAssistantError, OSError):
            _LOGGER.warning("Unable to load health history")
        self._update(inventory_sample=True, fresh=set(self.probe_coordinators))
        self.entry.async_on_unload(
            self.coordinator.async_add_listener(self._inventory_changed)
        )
        for kind, probes in self.probe_coordinators.items():
            if probes is not None:
                self._generations[kind] = probes.sample_generation
                self.entry.async_on_unload(
                    probes.async_add_listener(partial(self._probes_changed, kind))
                )

    @callback
    def _inventory_changed(self) -> None:
        self._update(inventory_sample=True)

    @callback
    def _probes_changed(self, kind: str) -> None:
        probes = self.probe_coordinators[kind]
        fresh = probes.sample_generation != self._generations[kind]
        self._generations[kind] = probes.sample_generation
        self._update(inventory_sample=False, fresh={kind} if fresh else frozenset())

    @callback
    def async_monitoring_changed(self) -> None:
        """Recompute local health without counting another observation."""
        self._update(inventory_sample=False)

    @callback
    def _snapshot(self) -> dict:
        self._pending = False
        return self.monitor.dump()

    @callback
    def _update(self, *, inventory_sample: bool, fresh=frozenset()) -> None:
        if self._closed:
            return
        inventory = self.coordinator
        snapshot = inventory.data if inventory.last_update_success else None
        settings = inventory.monitoring
        extra = {}
        for kind, (records, maintenance) in EXTRA_GROUPS.items():
            probes = self.probe_coordinators[kind]
            extra[kind] = build_group(
                kind,
                getattr(snapshot, records) if snapshot is not None else None,
                (probes.data or {}) if probes and probes.last_update_success else {},
                settings=settings,
                probes_enabled=probes is not None,
                probe_sample=kind in fresh,
                max_gap=probes.max_history_gap if probes is not None else 90,
                maintenance=getattr(inventory, maintenance),
                listener_host=getattr(probes, "listener_host", None),
            )
        probes = self.probe_coordinators["proxy_host"]
        self.monitor.update(
            snapshot.hosts if snapshot is not None else None,
            (probes.data or {}) if probes and probes.last_update_success else {},
            probes_enabled=probes is not None,
            settings=settings,
            now=int(time()),
            max_gap=probes.max_history_gap if probes is not None else 90,
            inventory_sample=inventory_sample,
            probe_sample="proxy_host" in fresh,
            extra_groups=extra,
        )
        if not self._pending:
            self._pending = True
            self.store.async_delay_save(self._snapshot, 300)

    async def async_flush(self) -> None:
        self._closed = True
        self.monitor.interrupt()
        try:
            await self.store.async_save(self._snapshot())
        except (HomeAssistantError, OSError):
            _LOGGER.warning("Unable to save health history")
