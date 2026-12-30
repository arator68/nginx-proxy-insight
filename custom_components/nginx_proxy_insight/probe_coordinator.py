"""Own the active probe schedule independently of the NPM API inventory."""

import logging
from datetime import timedelta

from aiohttp import DummyCookieJar
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import CONF_PROBE_INTERVAL, DEFAULT_PROBE_INTERVAL, DOMAIN
from .probe import HostObservation, ProbeRunner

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
        # Separate session: never forward NPM API credentials or cookies.
        # Home Assistant manages session shutdown on entry unload.
        self.runner = ProbeRunner(
            async_create_clientsession(
                inventory.hass, cookie_jar=DummyCookieJar(), trust_env=False
            )
        )

    async def _async_update_data(self) -> dict[int, HostObservation]:
        if not self.inventory.last_update_success:
            return {}
        return await self.runner.scan(self.inventory.data.hosts)
