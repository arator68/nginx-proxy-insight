"""Bounded read-only HTTP 404 status checks, without following redirects."""

import asyncio
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from time import monotonic

import aiohttp
from yarl import URL

from .models import DeadHost
from .probe import CONCURRENT_HOSTS, PROBE_TIMEOUT, ROUND_TIMEOUT, literal_host
from .tls import ProbeSSL, classify_tls_error

EXPECTED_STATUS = 404


@dataclass(frozen=True, slots=True)
class DeadHostTarget:
    """Check the primary literal source domain, not a guessed destination."""

    url: URL
    certificate_id: int

    @classmethod
    def from_host(cls, host: DeadHost) -> "DeadHostTarget | None":
        if (
            host.enabled is not True
            or host.certificate_id is None
            or not host.domain_names
        ):
            return None
        name = literal_host(host.domain_names[0])
        if name is None:
            return None
        scheme = "https" if host.certificate_id else "http"
        return cls(URL.build(scheme=scheme, host=name, path="/"), host.certificate_id)


@dataclass(frozen=True, slots=True)
class DeadHostObservation:
    """Observed status and latency; a returned 404 is expected, not an outage."""

    target: DeadHostTarget
    matches: bool
    status: int | None = None
    response_ms: float | None = None
    tls_error: str | None = None


async def probe_dead_host(
    session: aiohttp.ClientSession,
    target: DeadHostTarget,
    *,
    ssl_context: ProbeSSL = True,
) -> DeadHostObservation:
    """HEAD with verified TLS, no redirect, no body and no credentials."""
    started = monotonic()
    try:
        async with session.head(
            target.url,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=PROBE_TIMEOUT),
            ssl=ssl_context,
            raise_for_status=False,
        ) as response:
            return DeadHostObservation(
                target,
                response.status == EXPECTED_STATUS,
                response.status,
                round((monotonic() - started) * 1000, 1),
            )
    except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as exc:
        return DeadHostObservation(target, False, tls_error=classify_tls_error(exc))


def current_dead_host(
    host: DeadHost | None, observations: Mapping[int, DeadHostObservation]
) -> DeadHostObservation | None:
    if host is None or (result := observations.get(host.id)) is None:
        return None
    return result if result.target == DeadHostTarget.from_host(host) else None


class DeadHostRunner:
    """Separate bounded fair schedule for 404-host checks."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        can_probe: Callable[[int, DeadHostTarget], bool] | None = None,
        *,
        ssl_context: ProbeSSL = True,
    ) -> None:
        self.session = session
        self.ssl_context = ssl_context
        self.can_probe = can_probe
        self._offset = 0

    async def scan(
        self, targets: Mapping[int, DeadHostTarget]
    ) -> dict[int, DeadHostObservation]:
        ordered = sorted(targets.items())
        if not ordered:
            self._offset = 0
            return {}
        offset = self._offset % len(ordered)
        pending = iter(ordered[offset:] + ordered[:offset])
        results: dict[int, DeadHostObservation] = {}

        async def worker() -> None:
            for key, target in pending:
                if self.can_probe is None or self.can_probe(key, target):
                    results[key] = await probe_dead_host(
                        self.session, target, ssl_context=self.ssl_context
                    )

        with suppress(TimeoutError):
            async with asyncio.timeout(ROUND_TIMEOUT):
                async with asyncio.TaskGroup() as group:
                    for _ in range(min(CONCURRENT_HOSTS, len(ordered))):
                        group.create_task(worker())
        self._offset = offset + max(1, len(results))
        return results
