"""Independent 404-host checks and observed-time history."""

import logging
from datetime import timedelta

from aiohttp import DummyCookieJar
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import CONF_PROBE_INTERVAL, DEFAULT_PROBE_INTERVAL, DOMAIN
from .dead_host_probe import (
    DeadHostObservation,
    DeadHostRunner,
    DeadHostTarget,
)
from .history_store import DeadHostHistory
from .probe import ROUND_TIMEOUT
from .tls import ProbeSSL

_LOGGER = logging.getLogger(__name__)


class DeadHostCoordinator(DataUpdateCoordinator[dict[int, DeadHostObservation]]):
    """Check current 404-host configuration with its own observations."""

    def __init__(self, inventory, entry, *, ssl_context: ProbeSSL = True) -> None:
        super().__init__(
            inventory.hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_dead_hosts",
            update_interval=timedelta(
                seconds=entry.options.get(CONF_PROBE_INTERVAL, DEFAULT_PROBE_INTERVAL)
            ),
            always_update=True,
        )
        self.inventory = inventory
        self.history = DeadHostHistory(inventory.hass, entry.entry_id)
        self.max_history_gap = (
            entry.options.get(CONF_PROBE_INTERVAL, DEFAULT_PROBE_INTERVAL)
            + ROUND_TIMEOUT
            + 10
        )
        self._generations: dict[int, int] = {}
        self.sample_generation = 0
        self._targets = self._current_targets()
        self.runner = DeadHostRunner(
            async_create_clientsession(
                inventory.hass, cookie_jar=DummyCookieJar(), trust_env=False
            ),
            can_probe=lambda key, target: self._targets.get(key) == target,
            ssl_context=ssl_context,
        )
        entry.async_on_unload(
            inventory.async_add_listener(self.async_inventory_changed)
        )

    def _current_targets(self) -> dict[int, DeadHostTarget]:
        if not self.inventory.last_update_success:
            return {}
        hosts = self.inventory.data.dead_hosts or {}
        paused = self.inventory.dead_host_maintenance_ids
        return {
            key: target
            for key, host in hosts.items()
            if key not in paused
            and (target := DeadHostTarget.from_host(host)) is not None
        }

    @callback
    def async_inventory_changed(self) -> None:
        hosts = (
            self.inventory.data.dead_hosts
            if self.inventory.last_update_success
            else None
        )
        if hosts is None:
            self.history.interrupt()
        else:
            self.history.inventory_changed(hosts)
        targets = self._current_targets()
        if targets != self._targets:
            for key in targets.keys() | self._targets.keys():
                if targets.get(key) != self._targets.get(key):
                    self._generations[key] = self._generations.get(key, 0) + 1
                    self.history.interrupt_host(key)
            self._targets = targets
            if self.data:
                self.async_set_updated_data(
                    {
                        key: result
                        for key, result in self.data.items()
                        if self.last_update_success
                        and targets.get(key) == result.target
                    }
                )

    async def _async_update_data(self) -> dict[int, DeadHostObservation]:
        targets = self._current_targets()
        generations = dict(self._generations)
        try:
            results = await self.runner.scan(targets)
        except Exception:
            self.history.interrupt()
            raise
        hosts = (
            self.inventory.data.dead_hosts
            if self.inventory.last_update_success
            else None
        )
        if hosts is None:
            self.history.interrupt()
            return {}
        current = self._current_targets()
        observations = {
            key: result
            for key, result in results.items()
            if key in targets
            and result.target == targets[key] == current.get(key)
            and generations.get(key, 0) == self._generations.get(key, 0)
        }
        self.history.record(hosts, observations, self.max_history_gap)
        self.sample_generation += 1
        return observations
