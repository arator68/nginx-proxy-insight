"""Bounded TCP connection observations, without application data or UDP packets."""

import asyncio
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from time import monotonic

from .models import Stream
from .probe import (
    CONCURRENT_HOSTS,
    PROBE_TIMEOUT,
    ROUND_TIMEOUT,
    literal_host,
    probe_tcp,
)


@dataclass(frozen=True, slots=True)
class StreamTarget:
    listener_host: str
    incoming_port: int
    forwarding_host: str | None
    forwarding_port: int | None
    certificate_id: int | None

    @classmethod
    def from_host(
        cls, host: Stream, listener_host: str | None
    ) -> "StreamTarget | None":
        """UDP has no generic connection test. Never guess its availability."""
        name = literal_host(listener_host)
        if (
            host.enabled is not True
            or host.tcp_forwarding is not True
            or not name
            or type(host.incoming_port) is not int
        ):
            return None
        return cls(
            name,
            host.incoming_port,
            literal_host(host.forwarding_host),
            host.forwarding_port if type(host.forwarding_port) is int else None,
            host.certificate_id,
        )


@dataclass(frozen=True, slots=True)
class StreamObservation:
    """Listener handshake and independent direct target connectivity."""

    target: StreamTarget
    reachable: bool
    response_ms: float | None = None
    target_reachable: bool | None = None


async def _connect(target: StreamTarget) -> tuple[bool, float | None]:
    started = monotonic()
    try:
        async with asyncio.timeout(PROBE_TIMEOUT):
            _, writer = await asyncio.open_connection(
                target.listener_host, target.incoming_port
            )
    except (OSError, TimeoutError, ValueError):
        return False, None
    elapsed = round((monotonic() - started) * 1000, 1)
    writer.close()
    with suppress(OSError, TimeoutError):
        async with asyncio.timeout(1):
            await writer.wait_closed()
    return True, elapsed


async def probe_stream(target: StreamTarget) -> StreamObservation:
    """A TCP handshake does not prove forwarding, TLS or application health."""
    (reachable, elapsed), downstream = await asyncio.gather(
        _connect(target),
        probe_tcp(target.forwarding_host, target.forwarding_port),
    )
    return StreamObservation(target, reachable, elapsed, downstream)


def current_stream(
    host: Stream | None,
    observations: Mapping[int, StreamObservation],
    listener_host: str | None,
) -> StreamObservation | None:
    if host is None or (result := observations.get(host.id)) is None:
        return None
    return (
        result if result.target == StreamTarget.from_host(host, listener_host) else None
    )


class StreamRunner:
    """Fair round-limited scheduling, with policy checks before queued probes."""

    def __init__(self, can_probe: Callable[[int, StreamTarget], bool]) -> None:
        self.can_probe = can_probe
        self._offset = 0

    async def scan(
        self, targets: Mapping[int, StreamTarget]
    ) -> dict[int, StreamObservation]:
        ordered = sorted(targets.items())
        if not ordered:
            self._offset = 0
            return {}
        offset = self._offset % len(ordered)
        pending = iter(ordered[offset:] + ordered[:offset])
        results: dict[int, StreamObservation] = {}

        async def worker() -> None:
            for key, target in pending:
                if self.can_probe(key, target):
                    results[key] = await probe_stream(target)

        with suppress(TimeoutError):
            async with asyncio.timeout(ROUND_TIMEOUT):
                async with asyncio.TaskGroup() as group:
                    for _ in range(min(CONCURRENT_HOSTS, len(ordered))):
                        group.create_task(worker())
        self._offset = offset + max(1, len(results))
        return results
