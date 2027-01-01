"""Shared, backend-owned redirection counts and dashboard data."""

from collections.abc import Callable, Collection, Mapping

from .models import RedirectionHost
from .redirection_probe import (
    RedirectionObservation,
    RedirectionTarget,
    current_redirection,
)

COUNT_KEYS = (
    "redirection_host_count",
    "redirection_enabled_count",
    "redirection_online_count",
    "redirection_match_count",
    "redirection_failed_count",
    "redirection_unverified_count",
    "redirection_maintenance_count",
)
PROBE_COUNT_KEYS = COUNT_KEYS[3:6]


def redirection_counts(
    hosts: Mapping[int, RedirectionHost] | None,
    observations: Mapping[int, RedirectionObservation] | None,
    maintenance: Collection[int] = (),
) -> dict[str, int | None]:
    """Unknown inventory is never zero; disabled hosts are not failed checks."""
    counts = dict.fromkeys(COUNT_KEYS)
    if hosts is None:
        return counts
    counts["redirection_host_count"] = len(hosts)
    counts["redirection_maintenance_count"] = sum(key in maintenance for key in hosts)
    if all(host.enabled is not None for host in hosts.values()):
        counts["redirection_enabled_count"] = sum(
            host.enabled is True for host in hosts.values()
        )
    possible_online = [
        host
        for host in hosts.values()
        if host.enabled is not False and host.nginx_online is not False
    ]
    if all(
        host.enabled is True and host.nginx_online is True for host in possible_online
    ):
        counts["redirection_online_count"] = len(possible_online)
    if observations is not None:
        counts.update(dict.fromkeys(PROBE_COUNT_KEYS, 0))
        for host in hosts.values():
            if host.enabled is False or host.id in maintenance:
                continue
            result = current_redirection(host, observations)
            key = (
                "redirection_unverified_count"
                if result is None
                else (
                    "redirection_match_count"
                    if result.matches
                    else "redirection_failed_count"
                )
            )
            counts[key] += 1
    return counts


def redirection_view(
    hosts: Mapping[int, RedirectionHost] | None,
    observations: Mapping[int, RedirectionObservation] | None,
    *,
    probes_enabled: bool,
    maintenance: Collection[int] = (),
    history_view: Callable[[RedirectionHost], dict | None] | None = None,
) -> dict:
    """Isolate the new card section; expose only configured and measured fields."""
    rows = None
    if hosts is not None:
        rows = []
        for host in sorted(hosts.values(), key=lambda item: item.id):
            target = RedirectionTarget.from_host(host)
            paused = host.id in maintenance
            result = None if paused else current_redirection(host, observations or {})
            rows.append(
                {
                    "id": host.id,
                    "domain_names": (
                        list(host.domain_names) if host.domain_names else None
                    ),
                    "enabled": host.enabled,
                    "maintenance": paused,
                    "nginx_online": host.nginx_online,
                    "forward_domain_name": host.forward_domain_name,
                    "forward_scheme": host.forward_scheme,
                    "forward_http_code": host.forward_http_code,
                    "preserve_path": host.preserve_path,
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
        "counts": redirection_counts(hosts, observations, maintenance),
        "hosts": rows,
        "probes_enabled": probes_enabled,
    }
