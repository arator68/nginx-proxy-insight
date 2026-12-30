"""Own the active probe schedule independently of the NPM API inventory."""

import logging
from datetime import timedelta

from aiohttp import DummyCookieJar
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import CONF_PROBE_INTERVAL, DEFAULT_PROBE_INTERVAL, DOMAIN
from .history_store import ProbeHistory
from .probe import ROUND_TIMEOUT, HostObservation, ProbeRunner

_LOGGER = logging.getLogger(__name__)


class ProbeCoordinator(DataUpdateCoordinator[dict[int, HostObservation]]):
    """Observe the latest inventory without delaying or failing its API updates."""

    def __init__(self, inventory, entry) -> None:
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
            )
        )

    @callback
    def _inventory_changed(self) -> None:
        if not self.inventory.last_update_success:
            self._inventory_epoch += 1
            self.history.interrupt()
            if self.data:
                self.async_set_updated_data({})
        else:
            self.history.inventory_changed(self.inventory.data.hosts)

    async def _async_update_data(self) -> dict[int, HostObservation]:
        if not self.inventory.last_update_success:
            self.history.interrupt()
            return {}
        epoch = self._inventory_epoch
        try:
            observations = await self.runner.scan(self.inventory.data.hosts)
        except Exception:
            self.history.interrupt()
            raise
        if not self.inventory.last_update_success or epoch != self._inventory_epoch:
            self.history.interrupt()
            return {}
        self.history.record(
            self.inventory.data.hosts, observations, self.max_history_gap
        )
        return observations
