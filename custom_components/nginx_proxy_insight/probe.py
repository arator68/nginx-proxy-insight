"""Bounded, opt-in observations of configured HTTP and TCP destinations."""

import asyncio
import ipaddress
import re
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from time import monotonic

import aiohttp
from yarl import URL

from .models import ProxyHost
from .tls import ProbeSSL, classify_tls_error

PROBE_TIMEOUT = 5
ROUND_TIMEOUT = 20
CONCURRENT_HOSTS = 4
_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")


def literal_host(value: str | None) -> str | None:
    """Accept only a literal IP or DNS hostname, never URL parts or wildcards."""
    if not value or len(value) > 253 or not value.isascii() or "%" in value:
        return None
    bracketed = value.startswith("[") and value.endswith("]")
    if bracketed:
        value = value[1:-1]
    try:
        address = ipaddress.ip_address(value)
        return str(address) if not bracketed or address.version == 6 else None
    except ValueError:
        if bracketed:
            return None
    if all(_LABEL.fullmatch(label) for label in value.removesuffix(".").split(".")):
        return value.lower()
    return None


@dataclass(frozen=True, slots=True)
class ProbeTarget:
    """Probe destinations, independent of unrelated API flags."""

    url: URL | None
    tcp_host: str | None
    tcp_port: int | None

    @classmethod
    def from_host(cls, host: ProxyHost) -> "ProbeTarget | None":
        """Skip disabled/unknown hosts and preserve missing destination data."""
        if host.enabled is not True:
            return None
        name = literal_host(host.domain_names[0]) if host.domain_names else None
        url = None
        if (
            name is not None
            and host.certificate_id is not None
            and host.forward_scheme not in ("grpc", "grpcs")
        ):
            url = URL.build(
                scheme="https" if host.certificate_id > 0 else "http",
                host=name,
                path="/",
            )
        if host.forward_scheme in ("path", "empty"):
            return cls(url, None, None)
        return cls(url, literal_host(host.forward_host), host.forward_port)


@dataclass(frozen=True, slots=True)
class HttpResult:
    """Response headers only; no response body or redirect destination retained."""

    reachable: bool | None = None
    status: int | None = None
    response_ms: float | None = None
    tls_error: str | None = None


@dataclass(frozen=True, slots=True)
class HostObservation:
    """The exact destinations checked, with two independent results."""

    target: ProbeTarget
    http: HttpResult
    tcp_reachable: bool | None


async def probe_http(
    session: aiohttp.ClientSession, url: URL | None, *, ssl_context: ProbeSSL = True
) -> HttpResult:
    """HEAD the configured primary domain; never follow redirects or send auth."""
    if url is None:
        return HttpResult()
    started = monotonic()
    try:
        async with session.head(
            url,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=PROBE_TIMEOUT),
            ssl=ssl_context,
            raise_for_status=False,
        ) as response:
            return HttpResult(
                reachable=200 <= response.status < 500,
                status=response.status,
                response_ms=round((monotonic() - started) * 1000, 1),
            )
    except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as exc:
        return HttpResult(reachable=False, tls_error=classify_tls_error(exc))


async def probe_tcp(host: str | None, port: int | None) -> bool | None:
    """Try one TCP connection from HA, without writing any application data."""
    if host is None or port is None:
        return None
    try:
        async with asyncio.timeout(PROBE_TIMEOUT):
            _, writer = await asyncio.open_connection(host, port)
    except (OSError, TimeoutError, ValueError):
        return False

    writer.close()
    with suppress(OSError, TimeoutError):
        async with asyncio.timeout(1):
            await writer.wait_closed()
    return True


async def probe_host(
    session: aiohttp.ClientSession,
    target: ProbeTarget,
    *,
    ssl_context: ProbeSSL = True,
) -> HostObservation:
    """Neither a failed HTTP check nor a failed TCP check masks the other."""
    http, tcp = await asyncio.gather(
        probe_http(session, target.url, ssl_context=ssl_context),
        probe_tcp(target.tcp_host, target.tcp_port),
    )
    return HostObservation(target, http, tcp)


class ProbeRunner:
    """Limit total round duration and concurrency; share work fairly across rounds."""

    def __init__(
        self, session: aiohttp.ClientSession, *, ssl_context: ProbeSSL = True
    ) -> None:
        self.session = session
        self.ssl_context = ssl_context
        self._offset = 0

    async def scan(self, hosts: Mapping[int, ProxyHost]) -> dict[int, HostObservation]:
        """Return only this round's completed observations; never reuse stale data."""
        targets = [
            (resource_id, target)
            for resource_id, host in sorted(hosts.items())
            if (target := ProbeTarget.from_host(host)) is not None
        ]
        if not targets:
            self._offset = 0
            return {}
        offset = self._offset % len(targets)
        pending = iter(targets[offset:] + targets[:offset])
        results: dict[int, HostObservation] = {}

        async def worker() -> None:
            for resource_id, target in pending:
                results[resource_id] = await probe_host(
                    self.session, target, ssl_context=self.ssl_context
                )

        with suppress(TimeoutError):
            async with asyncio.timeout(ROUND_TIMEOUT):
                async with asyncio.TaskGroup() as group:
                    for _ in range(min(CONCURRENT_HOSTS, len(targets))):
                        group.create_task(worker())
        self._offset = offset + max(1, len(results))
        return results


def current_observation(
    host: ProxyHost | None, observations: Mapping[int, HostObservation]
) -> HostObservation | None:
    """Reject results for old destinations, missing or disabled hosts."""
    if host is None or (observation := observations.get(host.id)) is None:
        return None
    return observation if observation.target == ProbeTarget.from_host(host) else None
