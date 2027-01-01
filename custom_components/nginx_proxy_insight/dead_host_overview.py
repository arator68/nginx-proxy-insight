"""Shared, backend-owned 404-host counts and dashboard data."""

from collections.abc import Callable, Collection, Mapping

from .dead_host_probe import (
    EXPECTED_STATUS,
    DeadHostObservation,
    DeadHostTarget,
    current_dead_host,
)
from .models import DeadHost

COUNT_KEYS = (
    "dead_host_count",
    "dead_host_enabled_count",
    "dead_host_online_count",
    "dead_host_match_count",
    "dead_host_failed_count",
    "dead_host_unverified_count",
    "dead_host_maintenance_count",
    "dead_host_disabled_count",
)
PROBE_COUNT_KEYS = COUNT_KEYS[3:6]


def dead_host_counts(
    hosts: Mapping[int, DeadHost] | None,
    observations: Mapping[int, DeadHostObservation] | None,
    maintenance: Collection[int] = (),
) -> dict[str, int | None]:
    """Unknown inventory is never zero; disabled hosts are not failed checks."""
    counts = dict.fromkeys(COUNT_KEYS)
    if hosts is None:
        return counts
    counts["dead_host_count"] = len(hosts)
    counts["dead_host_maintenance_count"] = sum(key in maintenance for key in hosts)
    if all(host.enabled is not None for host in hosts.values()):
        counts["dead_host_enabled_count"] = sum(
            host.enabled is True for host in hosts.values()
        )
        counts["dead_host_disabled_count"] = sum(
            host.enabled is False for host in hosts.values()
        )
    possible_online = [
        host
        for host in hosts.values()
        if host.enabled is not False and host.nginx_online is not False
    ]
    if all(
        host.enabled is True and host.nginx_online is True for host in possible_online
    ):
        counts["dead_host_online_count"] = len(possible_online)
    if observations is not None:
        counts.update(dict.fromkeys(PROBE_COUNT_KEYS, 0))
        for host in hosts.values():
            if host.enabled is False or host.id in maintenance:
                continue
            result = current_dead_host(host, observations)
            key = (
                "dead_host_unverified_count"
                if result is None
                else (
                    "dead_host_match_count"
                    if result.matches
                    else "dead_host_failed_count"
                )
            )
            counts[key] += 1
    return counts


def dead_host_view(
    hosts: Mapping[int, DeadHost] | None,
    observations: Mapping[int, DeadHostObservation] | None,
    *,
    probes_enabled: bool,
    maintenance: Collection[int] = (),
    history_view: Callable[[DeadHost], dict | None] | None = None,
) -> dict:
    """Isolate the new card section; expose only configured and measured fields."""
    rows = None
    if hosts is not None:
        rows = []
        for host in sorted(hosts.values(), key=lambda item: item.id):
            target = DeadHostTarget.from_host(host)
            paused = host.id in maintenance
            result = None if paused else current_dead_host(host, observations or {})
            rows.append(
                {
                    "id": host.id,
                    "domain_names": (
                        list(host.domain_names) if host.domain_names else None
                    ),
                    "enabled": host.enabled,
                    "maintenance": paused,
                    "nginx_online": host.nginx_online,
                    "ssl_forced": host.ssl_forced,
                    "expected_status": EXPECTED_STATUS,
                    "certificate_id": host.certificate_id,
                    "probe_scheme": target.url.scheme if target else None,
                    "tls_error": result.tls_error if result else None,
                    "matches": result.matches if result else None,
                    "http_status": result.status if result else None,
                    "response_ms": result.response_ms if result else None,
                    "statistics": history_view(host) if history_view else None,
                }
            )
    return {
        "counts": dead_host_counts(hosts, observations, maintenance),
        "hosts": rows,
        "probes_enabled": probes_enabled,
    }
