"""Persist and publish per-instance probe statistics without using Recorder."""

import hashlib
import logging
from collections.abc import Mapping
from dataclasses import replace
from time import time

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .history import HostHistory
from .models import ProxyHost
from .probe import HostObservation, ProbeTarget, current_observation

_LOGGER = logging.getLogger(__name__)
SAVE_DELAY = 300


def history_store(hass: HomeAssistant, entry_id: str) -> Store:
    """One private, versioned storage object per installation of an instance."""
    return Store(hass, 1, f"{DOMAIN}.history.{entry_id}", atomic_writes=True)


def _fingerprint(host: ProxyHost) -> str | None:
    # A configured activation change is not a new destination.
    target = ProbeTarget.from_host(replace(host, enabled=True))
    if target is None or target.url is None:
        return None
    # Only a digest of the destination is persisted, not private names or IPs.
    return hashlib.sha256(
        repr((str(target.url), target.tcp_host, target.tcp_port)).encode()
    ).hexdigest()


class ProbeHistory:
    """Collect history once per round and cache the published presentation."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self.store = history_store(hass, entry_id)
        self.records: dict[int, HostHistory] = {}
        self.views: dict[int, dict] = {}
        self._save_pending = False
        self._closed = False

    async def async_load(self) -> None:
        try:
            data = await self.store.async_load()
        except (HomeAssistantError, OSError):
            _LOGGER.warning("Unable to load proxy history")
            return
        if not isinstance(data, dict) or not isinstance(data.get("hosts"), dict):
            return
        now = int(time())
        for key, value in data["hosts"].items():
            if (
                not isinstance(key, str)
                or not key.isascii()
                or not key.isdigit()
                or len(key) > 20
            ):
                continue
            record = HostHistory.load(value, now)
            if record and record.buckets:
                self.records[int(key)] = record

    @callback
    def _snapshot(self) -> dict:
        self._save_pending = False
        return {
            "hosts": {str(key): record.dump() for key, record in self.records.items()}
        }

    @callback
    def _schedule_save(self) -> None:
        if not self._save_pending:
            self._save_pending = True
            self.store.async_delay_save(self._snapshot, SAVE_DELAY)

    async def async_flush(self) -> None:
        """Save on normal config-entry unload; storage handles HA final writes."""
        self._closed = True
        self.interrupt()
        try:
            await self.store.async_save(self._snapshot())
        except (HomeAssistantError, OSError):
            _LOGGER.warning("Unable to save proxy history")

    @callback
    def interrupt(self) -> None:
        for record in self.records.values():
            record.interrupt()

    @callback
    def interrupt_host(self, host_id: int) -> None:
        """Break only this host's measurement continuity on a policy change."""
        if (record := self.records.get(host_id)) is not None:
            record.interrupt()

    @callback
    def inventory_changed(self, hosts: Mapping[int, ProxyHost]) -> None:
        """Break continuity immediately if a target changes or disappears."""
        for key, record in self.records.items():
            host = hosts.get(key)
            if host is None or _fingerprint(host) != record.fingerprint:
                record.interrupt()

    @callback
    def record(
        self,
        hosts: Mapping[int, ProxyHost],
        observations: Mapping[int, HostObservation],
        max_gap: int,
    ) -> None:
        """Never reuse an old observation after an incomplete scan or API failure."""
        if self._closed:
            return
        now = int(time())
        self.inventory_changed(hosts)
        self.views = {}
        for key, host in hosts.items():
            fingerprint = _fingerprint(host)
            if fingerprint is None:
                continue
            observation = current_observation(host, observations)
            record = self.records.get(key)
            if record is not None and fingerprint != record.fingerprint:
                # A changed target is a different measurement series, even if
                # NPM retained its numeric ID. Never attribute old measurements.
                self.records.pop(key)
                record = None
            if observation is None or observation.http.reachable is None:
                if record:
                    record.interrupt()
                continue
            if record is None:
                record = self.records[key] = HostHistory(fingerprint)
            record.observe(
                now, observation.http.reachable, observation.http.response_ms, max_gap
            )
        for key, record in list(self.records.items()):
            record.prune(now)
            if not record.buckets:
                self.records.pop(key)
                continue
            host = hosts.get(key)
            if host is not None and _fingerprint(host) == record.fingerprint:
                self.views[key] = record.view(now)
        self._schedule_save()

    def view(self, host: ProxyHost) -> dict | None:
        """Only show history belonging to the current checked target."""
        record = self.records.get(host.id)
        if record is None or _fingerprint(host) != record.fingerprint:
            return None
        return self.views.get(host.id)
