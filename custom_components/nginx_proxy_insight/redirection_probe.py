"""Read-only bounded validation of NPM redirection hosts."""

import asyncio
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from time import monotonic

import aiohttp
from yarl import URL

from .models import RedirectionHost
from .probe import CONCURRENT_HOSTS, PROBE_TIMEOUT, ROUND_TIMEOUT, literal_host
from .tls import ProbeSSL, classify_tls_error


def _absolute_http_url(value: str) -> URL | None:
    """Validate an absolute, credential-free HTTP(S) URL for comparison only."""
    try:
        url = URL(value)
        if (
            url.scheme not in ("http", "https")
            or not url.host
            or url.user is not None
            or url.password is not None
            or url.port is None
            or not 1 <= url.port <= 65535
        ):
            return None
        return url
    except (ValueError, UnicodeError):
        return None


@dataclass(frozen=True, slots=True)
class RedirectionTarget:
    """The source URL and exact expected status/location; never visit the target."""

    url: URL
    expected_code: int
    expected_location: URL

    @classmethod
    def from_host(cls, host: RedirectionHost) -> "RedirectionTarget | None":
        """Check the primary literal source domain at its root path."""
        if (
            host.enabled is not True
            or host.certificate_id is None
            or not host.domain_names
            or host.forward_http_code is None
            or host.forward_scheme is None
            or host.forward_domain_name is None
            or host.preserve_path is None
        ):
            return None
        name = literal_host(host.domain_names[0])
        if name is None:
            return None
        source_scheme = "https" if host.certificate_id else "http"
        url = URL.build(scheme=source_scheme, host=name, path="/")
        scheme = source_scheme if host.forward_scheme == "auto" else host.forward_scheme
        destination = f"{scheme}://{host.forward_domain_name}"
        if host.preserve_path:
            destination += url.raw_path_qs
        expected = _absolute_http_url(destination)
        if expected is None:
            return None
        return cls(url, host.forward_http_code, expected)


@dataclass(frozen=True, slots=True)
class RedirectionObservation:
    """Actual code/time and boolean comparison; no returned Location retained."""

    target: RedirectionTarget
    matches: bool
    status: int | None = None
    response_ms: float | None = None
    tls_error: str | None = None


async def probe_redirection(
    session: aiohttp.ClientSession,
    target: RedirectionTarget,
    *,
    ssl_context: ProbeSSL = True,
) -> RedirectionObservation:
    """Compare code and Location without following it or reading response bodies."""
    started = monotonic()
    try:
        async with session.head(
            target.url,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=PROBE_TIMEOUT),
            ssl=ssl_context,
            raise_for_status=False,
        ) as response:
            locations = response.headers.getall("Location", [])
            actual = _absolute_http_url(locations[0]) if len(locations) == 1 else None
            return RedirectionObservation(
                target,
                response.status == target.expected_code
                and actual is not None
                and actual == target.expected_location,
                response.status,
                round((monotonic() - started) * 1000, 1),
            )
    except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as exc:
        return RedirectionObservation(target, False, tls_error=classify_tls_error(exc))


def current_redirection(
    host: RedirectionHost | None, observations: Mapping[int, RedirectionObservation]
) -> RedirectionObservation | None:
    """Never display observations from a stale or disabled configuration."""
    if host is None or (result := observations.get(host.id)) is None:
        return None
    return result if result.target == RedirectionTarget.from_host(host) else None


class RedirectionRunner:
    """Separate bounded fair schedule for redirection checks."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        can_probe: Callable[[int, RedirectionTarget], bool] | None = None,
        *,
        ssl_context: ProbeSSL = True,
    ) -> None:
        self.session = session
        self.ssl_context = ssl_context
        self.can_probe = can_probe
        self._offset = 0

    async def scan(
        self, targets: Mapping[int, RedirectionTarget]
    ) -> dict[int, RedirectionObservation]:
        ordered = sorted(targets.items())
        if not ordered:
            self._offset = 0
            return {}
        offset = self._offset % len(ordered)
        pending = iter(ordered[offset:] + ordered[:offset])
        results: dict[int, RedirectionObservation] = {}

        async def worker() -> None:
            for key, target in pending:
                if self.can_probe is None or self.can_probe(key, target):
                    results[key] = await probe_redirection(
                        self.session, target, ssl_context=self.ssl_context
                    )

        with suppress(TimeoutError):
            async with asyncio.timeout(ROUND_TIMEOUT):
                async with asyncio.TaskGroup() as group:
                    for _ in range(min(CONCURRENT_HOSTS, len(ordered))):
                        group.create_task(worker())
        self._offset = offset + max(1, len(results))
        return results
