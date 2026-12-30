"""Connect the health monitor to HA updates and private per-entry storage."""

import logging
from time import time

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .health import HealthMonitor

_LOGGER = logging.getLogger(__name__)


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
        self._generation = None

    async def async_start(self) -> None:
        try:
            self.monitor.load(await self.store.async_load(), int(time()))
        except (HomeAssistantError, OSError):
            _LOGGER.warning("Unable to load proxy health history")
        self._update(inventory_sample=True, probe_sample=True)
        if self.coordinator.probes is not None:
            self._generation = self.coordinator.probes.sample_generation
        self.entry.async_on_unload(
            self.coordinator.async_add_listener(self._inventory_changed)
        )
        if self.coordinator.probes is not None:
            self.entry.async_on_unload(
                self.coordinator.probes.async_add_listener(self._probes_changed)
            )

    @callback
    def _inventory_changed(self) -> None:
        self._update(inventory_sample=True, probe_sample=False)

    @callback
    def _probes_changed(self) -> None:
        probes = self.coordinator.probes
        fresh = probes.sample_generation != self._generation
        self._generation = probes.sample_generation
        self._update(inventory_sample=False, probe_sample=fresh)

    @callback
    def async_monitoring_changed(self) -> None:
        """Recompute local health without counting another observation."""
        self._update(inventory_sample=False, probe_sample=False)

    @callback
    def _snapshot(self) -> dict:
        self._pending = False
        return self.monitor.dump()

    @callback
    def _update(self, *, inventory_sample: bool, probe_sample: bool) -> None:
        if self._closed:
            return
        probes = self.coordinator.probes
        self.monitor.update(
            (
                self.coordinator.data.hosts
                if self.coordinator.last_update_success
                else None
            ),
            (probes.data or {}) if probes and probes.last_update_success else {},
            probes_enabled=probes is not None,
            settings=self.coordinator.monitoring,
            now=int(time()),
            max_gap=probes.max_history_gap if probes is not None else 90,
            inventory_sample=inventory_sample,
            probe_sample=probe_sample,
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
            _LOGGER.warning("Unable to save proxy health history")
