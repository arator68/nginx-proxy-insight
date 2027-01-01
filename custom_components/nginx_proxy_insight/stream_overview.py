"""Backend-owned stream counters and measurements, not inferred UDP health."""

from collections.abc import Callable, Collection, Mapping

from .models import Stream
from .stream_probe import StreamObservation, current_stream

COUNT_KEYS = (
    "stream_count",
    "stream_enabled_count",
    "stream_disabled_count",
    "stream_online_count",
    "stream_maintenance_count",
    "stream_reachable_count",
    "stream_failed_count",
    "stream_unverified_count",
)
PROBE_COUNT_KEYS = COUNT_KEYS[5:]


def stream_counts(
    hosts: Mapping[int, Stream] | None,
    observations: Mapping[int, StreamObservation] | None,
    listener_host: str | None,
    maintenance: Collection[int] = (),
) -> dict[str, int | None]:
    counts = dict.fromkeys(COUNT_KEYS)
    if hosts is None:
        return counts
    counts["stream_count"] = len(hosts)
    counts["stream_maintenance_count"] = sum(key in maintenance for key in hosts)
    if all(host.enabled is not None for host in hosts.values()):
        counts["stream_enabled_count"] = sum(
            host.enabled is True for host in hosts.values()
        )
        counts["stream_disabled_count"] = sum(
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
        counts["stream_online_count"] = len(possible_online)
    if observations is not None:
        counts.update(dict.fromkeys(PROBE_COUNT_KEYS, 0))
        for host in hosts.values():
            if host.enabled is False or host.id in maintenance:
                continue
            result = current_stream(host, observations, listener_host)
            key = (
                "stream_unverified_count"
                if result is None
                else (
                    "stream_reachable_count"
                    if result.reachable
                    else "stream_failed_count"
                )
            )
            counts[key] += 1
    return counts


def stream_view(
    hosts: Mapping[int, Stream] | None,
    observations: Mapping[int, StreamObservation] | None,
    *,
    probes_enabled: bool,
    listener_host: str | None,
    maintenance: Collection[int] = (),
    history_view: Callable[[Stream], dict | None] | None = None,
) -> dict:
    rows = None
    if hosts is not None:
        rows = []
        for host in sorted(
            hosts.values(),
            key=lambda item: (int(str(item.incoming_port or 0).split("-")[0]), item.id),
        ):
            paused = host.id in maintenance
            result = (
                None
                if paused
                else current_stream(host, observations or {}, listener_host)
            )
            rows.append(
                {
                    "id": host.id,
                    "incoming_port": host.incoming_port,
                    "forwarding_host": host.forwarding_host,
                    "forwarding_port": host.forwarding_port,
                    "tcp_forwarding": host.tcp_forwarding,
                    "udp_forwarding": host.udp_forwarding,
                    "enabled": host.enabled,
                    "nginx_online": host.nginx_online,
                    "certificate_id": host.certificate_id,
                    "maintenance": paused,
                    "reachable": result.reachable if result else None,
                    "target_reachable": result.target_reachable if result else None,
                    "response_ms": result.response_ms if result else None,
                    "statistics": history_view(host) if history_view else None,
                }
            )
    return {
        "counts": stream_counts(hosts, observations, listener_host, maintenance),
        "hosts": rows,
        "probes_enabled": probes_enabled,
        "listener_host": listener_host,
    }
