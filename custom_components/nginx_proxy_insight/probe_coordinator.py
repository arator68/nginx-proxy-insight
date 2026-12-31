"""Own the active probe schedule independently of the NPM API inventory."""

import logging
from datetime import timedelta

from aiohttp import DummyCookieJar
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import CONF_PROBE_INTERVAL, DEFAULT_PROBE_INTERVAL, DOMAIN
from .history_store import ProbeHistory
from .probe import (
    ROUND_TIMEOUT,
    HostObservation,
    ProbeRunner,
    ProbeTarget,
    current_observation,
)
from .tls import ProbeSSL

_LOGGER = logging.getLogger(__name__)


class ProbeCoordinator(DataUpdateCoordinator[dict[int, HostObservation]]):
    """Observe the latest inventory without delaying or failing its API updates."""

    def __init__(self, inventory, entry, *, ssl_context: ProbeSSL = True) -> None:
        super().__init__(
            inventory.hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_reachability",
            update_interval=timedelta(
                seconds=entry.options.get(CONF_PROBE_INTERVAL, DEFAULT_PROBE_INTERVAL)
            ),
            always_update=True,
        )
        self.inventory = inventory
        self.history = ProbeHistory(inventory.hass, entry.entry_id)
        self._inventory_epoch = 0
        self._policy_epochs: dict[int, int] = {}
        self.sample_generation = 0
        self._targets = self._current_targets()
        self.max_history_gap = (
            entry.options.get(CONF_PROBE_INTERVAL, DEFAULT_PROBE_INTERVAL)
            + ROUND_TIMEOUT
            + 10
        )
        entry.async_on_unload(inventory.async_add_listener(self._inventory_changed))
        # Separate session: never forward NPM API credentials or cookies.
        # Home Assistant manages session shutdown on entry unload.
        self.runner = ProbeRunner(
            async_create_clientsession(
                inventory.hass, cookie_jar=DummyCookieJar(), trust_env=False
            ),
            ssl_context=ssl_context,
        )

    def _current_targets(self) -> dict[int, ProbeTarget]:
        hosts = self.inventory.monitoring.monitored_hosts(self.inventory.data.hosts)
        return {
            host.id: target
            for host in hosts.values()
            if (target := ProbeTarget.from_host(host)) is not None
        }

    @callback
    def async_invalidate_host(self, host_id: int) -> None:
        """Drop only the changed host's result, even during an in-flight scan."""
        self._policy_epochs[host_id] = self._policy_epochs.get(host_id, 0) + 1
        self._targets = self._current_targets()
        self.history.interrupt_host(host_id)
        if self.data and host_id in self.data:
            self.data = {
                key: value for key, value in self.data.items() if key != host_id
            }

    @callback
    def _inventory_changed(self) -> None:
        if not self.inventory.last_update_success:
            self._inventory_epoch += 1
            self.history.interrupt()
            if self.data:
                self.async_set_updated_data({})
        else:
            hosts = self.inventory.data.hosts
            self.history.inventory_changed(hosts)
            targets = self._current_targets()
            if targets != self._targets:
                self._inventory_epoch += 1
                self._targets = targets
                # Discard invalidated results permanently. A later re-enable
                # or reverted destination must get a fresh probe.
                if self.data and self.last_update_success:
                    valid = {
                        key: observation
                        for key, observation in self.data.items()
                        if key in targets
                        and current_observation(hosts.get(key), self.data) is not None
                    }
                    if valid != self.data:
                        self.async_set_updated_data(valid)

    async def _async_update_data(self) -> dict[int, HostObservation]:
        if not self.inventory.last_update_success:
            self.history.interrupt()
            return {}
        epoch = self._inventory_epoch
        try:
            eligible = self.inventory.monitoring.monitored_hosts(
                self.inventory.data.hosts
            )
            policy_epochs = {key: self._policy_epochs.get(key, 0) for key in eligible}
            observations = await self.runner.scan(eligible)
        except Exception:
            self.history.interrupt()
            raise
        if not self.inventory.last_update_success or epoch != self._inventory_epoch:
            self.history.interrupt()
            return {}
        observations = {
            key: observation
            for key, observation in observations.items()
            if key in eligible
            and policy_epochs[key] == self._policy_epochs.get(key, 0)
            and current_observation(eligible[key], observations) is not None
        }
        self.history.record(
            self.inventory.data.hosts, observations, self.max_history_gap
        )
        self.sample_generation += 1
        return observations
