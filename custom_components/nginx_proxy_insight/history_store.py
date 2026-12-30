"""Persist and publish per-instance probe statistics without using Recorder."""

import hashlib
import logging
from collections.abc import Callable, Mapping
from dataclasses import replace
from time import time

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .dead_host_probe import DeadHostObservation, DeadHostTarget, current_dead_host
from .history import HostHistory
from .models import DeadHost, ProxyHost, RedirectionHost, Stream
from .probe import HostObservation, ProbeTarget, current_observation
from .redirection_probe import (
    RedirectionObservation,
    RedirectionTarget,
    current_redirection,
)
from .stream_probe import StreamObservation, StreamTarget, current_stream

_LOGGER = logging.getLogger(__name__)
SAVE_DELAY = 300


def history_store(hass: HomeAssistant, entry_id: str) -> Store:
    """One private, versioned storage object per installation of an instance."""
    return Store(hass, 1, f"{DOMAIN}.history.{entry_id}", atomic_writes=True)


def redirection_history_store(hass: HomeAssistant, entry_id: str) -> Store:
    """Independent history even when proxy and redirection IDs overlap."""
    return Store(
        hass, 1, f"{DOMAIN}.redirection_history.{entry_id}", atomic_writes=True
    )


def _fingerprint(host: ProxyHost) -> str | None:
    # A configured activation change is not a new destination.
    target = ProbeTarget.from_host(replace(host, enabled=True))
    if target is None or target.url is None:
        return None
    # Only a digest of the destination is persisted, not private names or IPs.
    return hashlib.sha256(
        repr((str(target.url), target.tcp_host, target.tcp_port)).encode()
    ).hexdigest()


def _redirection_fingerprint(host: RedirectionHost) -> str | None:
    target = RedirectionTarget.from_host(replace(host, enabled=True))
    if target is None:
        return None
    return hashlib.sha256(
        repr(
            (
                str(target.url),
                target.expected_code,
                str(target.expected_location),
                host.forward_scheme,
                host.preserve_path,
            )
        ).encode()
    ).hexdigest()


def _proxy_sample(
    host: ProxyHost, observations: Mapping[int, HostObservation]
) -> tuple[bool | None, float | None]:
    observation = current_observation(host, observations)
    return (
        (observation.http.reachable, observation.http.response_ms)
        if observation is not None
        else (None, None)
    )


def _redirection_sample(
    host: RedirectionHost, observations: Mapping[int, RedirectionObservation]
) -> tuple[bool | None, float | None]:
    observation = current_redirection(host, observations)
    return (
        (observation.matches, observation.response_ms)
        if observation is not None
        else (None, None)
    )


class ObservationHistory[
    HostT: (ProxyHost, RedirectionHost, Stream, DeadHost),
    ObservationT: (
        HostObservation,
        RedirectionObservation,
        StreamObservation,
        DeadHostObservation,
    ),
]:
    """Collect history once per round and cache the published presentation."""

    def __init__(
        self,
        store: Store,
        fingerprint: Callable[[HostT], str | None],
        sample: Callable[
            [HostT, Mapping[int, ObservationT]], tuple[bool | None, float | None]
        ],
    ) -> None:
        self.store = store
        self._fingerprint = fingerprint
        self._sample = sample
        self.records: dict[int, HostHistory] = {}
        self.views: dict[int, dict] = {}
        self._save_pending = False
        self._closed = False

    async def async_load(self) -> None:
        try:
            data = await self.store.async_load()
        except (HomeAssistantError, OSError):
            _LOGGER.warning("Unable to load probe history")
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
            _LOGGER.warning("Unable to save probe history")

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
    def inventory_changed(self, hosts: Mapping[int, HostT]) -> None:
        """Break continuity immediately if a target changes or disappears."""
        for key, record in self.records.items():
            host = hosts.get(key)
            if host is None or self._fingerprint(host) != record.fingerprint:
                record.interrupt()

    @callback
    def record(
        self,
        hosts: Mapping[int, HostT],
        observations: Mapping[int, ObservationT],
        max_gap: int,
    ) -> None:
        """Never reuse an old observation after an incomplete scan or API failure."""
        if self._closed:
            return
        now = int(time())
        self.inventory_changed(hosts)
        self.views = {}
        for key, host in hosts.items():
            fingerprint = self._fingerprint(host)
            if fingerprint is None:
                continue
            reachable, response_ms = self._sample(host, observations)
            record = self.records.get(key)
            if record is not None and fingerprint != record.fingerprint:
                # A changed target is a different measurement series, even if
                # NPM retained its numeric ID. Never attribute old measurements.
                self.records.pop(key)
                record = None
            if reachable is None:
                if record:
                    record.interrupt()
                continue
            if record is None:
                record = self.records[key] = HostHistory(fingerprint)
            record.observe(now, reachable, response_ms, max_gap)
        for key, record in list(self.records.items()):
            record.prune(now)
            if not record.buckets:
                self.records.pop(key)
                continue
            host = hosts.get(key)
            if host is not None and self._fingerprint(host) == record.fingerprint:
                self.views[key] = record.view(now)
        self._schedule_save()

    def view(self, host: HostT) -> dict | None:
        """Only show history belonging to the current checked target."""
        record = self.records.get(host.id)
        if record is None or self._fingerprint(host) != record.fingerprint:
            return None
        return self.views.get(host.id)


class ProbeHistory(ObservationHistory[ProxyHost, HostObservation]):
    """Existing proxy history and storage layout are unchanged."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        super().__init__(history_store(hass, entry_id), _fingerprint, _proxy_sample)


class RedirectionHistory(ObservationHistory[RedirectionHost, RedirectionObservation]):
    """Measure correctness of the redirect, not connectivity of its destination."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        super().__init__(
            redirection_history_store(hass, entry_id),
            _redirection_fingerprint,
            _redirection_sample,
        )


def stream_history_store(hass: HomeAssistant, entry_id: str) -> Store:
    """Independent 30-day history namespace for layer-four resources."""
    return Store(hass, 1, f"{DOMAIN}.stream_history.{entry_id}", atomic_writes=True)


class StreamHistory(ObservationHistory[Stream, StreamObservation]):
    """Only listener TCP reachability and connection time form this series."""

    def __init__(
        self, hass: HomeAssistant, entry_id: str, listener_host: str | None
    ) -> None:
        def fingerprint(host: Stream) -> str | None:
            target = StreamTarget.from_host(replace(host, enabled=True), listener_host)
            return hashlib.sha256(repr(target).encode()).hexdigest() if target else None

        def sample(host: Stream, observations: Mapping[int, StreamObservation]):
            observation = current_stream(host, observations, listener_host)
            return (
                (observation.reachable, observation.response_ms)
                if observation is not None
                else (None, None)
            )

        super().__init__(stream_history_store(hass, entry_id), fingerprint, sample)


def dead_host_history_store(hass: HomeAssistant, entry_id: str) -> Store:
    """Independent 404-host observed-time history."""
    return Store(hass, 1, f"{DOMAIN}.dead_host_history.{entry_id}", atomic_writes=True)


class DeadHostHistory(ObservationHistory[DeadHost, DeadHostObservation]):
    """Measure expected HTTP 404 results; never count a paused check as a failure."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        def fingerprint(host: DeadHost) -> str | None:
            target = DeadHostTarget.from_host(replace(host, enabled=True))
            return hashlib.sha256(repr(target).encode()).hexdigest() if target else None

        def sample(host: DeadHost, observations: Mapping[int, DeadHostObservation]):
            observation = current_dead_host(host, observations)
            return (
                (observation.matches, observation.response_ms)
                if observation is not None
                else (None, None)
            )

        super().__init__(dead_host_history_store(hass, entry_id), fingerprint, sample)
