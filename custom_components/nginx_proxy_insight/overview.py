"""Language-neutral presentation data shared by sensors and the dashboard."""

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from .models import Certificate, ProxyHost
from .monitoring import MonitoringSettings
from .probe import HostObservation, ProbeTarget, current_observation

if TYPE_CHECKING:
    from .coordinator import Snapshot


def certificate_name(
    certificates: Mapping[int, Certificate] | None, certificate_id: int | None
) -> str | None:
    """Resolve the configured certificate from authorized inventory only."""
    cert = (certificates or {}).get(certificate_id)
    return cert.nice_name if cert else None


def enabled_count(snapshot: "Snapshot", enabled: bool) -> int | None:
    """A missing configuration flag prevents an authoritative count."""
    if any(host.enabled is None for host in snapshot.hosts.values()):
        return None
    return sum(host.enabled is enabled for host in snapshot.hosts.values())


def nginx_count(snapshot: "Snapshot") -> int | None:
    """Count enabled hosts with positive NPM configuration status."""
    count = 0
    for host in snapshot.hosts.values():
        # NPM can retain a positive nginx_online flag after disabling a host.
        # Either explicit negative flag is enough to exclude it from the count.
        if host.enabled is False or host.nginx_online is False:
            continue
        if host.enabled is None or host.nginx_online is None:
            return None
        count += 1
    return count


def probe_counts(
    hosts: Mapping[int, ProxyHost], observations: Mapping[int, HostObservation]
) -> dict[str, int]:
    """Use exactly the same observations and semantics as the native sensors."""
    counts = {
        "proxy_reachable_count": 0,
        "proxy_unreachable_count": 0,
        "proxy_unverified_count": 0,
    }
    for host in hosts.values():
        if host.enabled is False:
            continue
        observation = current_observation(host, observations)
        value = observation.http.reachable if observation else None
        key = {
            True: "proxy_reachable_count",
            False: "proxy_unreachable_count",
            None: "proxy_unverified_count",
        }[value]
        counts[key] += 1
    return counts


def observed_failure(observation: HostObservation | None) -> str | None:
    """Describe independent failed observations, never diagnose a root cause."""
    if observation is None or observation.http.reachable is not False:
        return None
    if observation.http.tls_error is not None:
        return observation.http.tls_error
    if observation.http.status is not None:
        return (
            "http_error_and_tcp_failure"
            if observation.tcp_reachable is False
            else "http_error"
        )
    return (
        "http_connection_and_tcp_failure"
        if observation.tcp_reachable is False
        else "http_connection_failure"
    )


def build_overview(
    snapshot: "Snapshot",
    observations: Mapping[int, HostObservation] | None,
    *,
    probes_enabled: bool,
    certificates_enabled: bool,
    history_view: Callable[[ProxyHost], dict | None] | None = None,
    settings: MonitoringSettings | None = None,
) -> dict:
    """Publish only allowlisted current fields, with unknown distinct from zero."""
    counts = {
        "proxy_host_count": len(snapshot.hosts),
        "enabled_host_count": enabled_count(snapshot, True),
        "disabled_host_count": enabled_count(snapshot, False),
        "nginx_online_count": nginx_count(snapshot),
        "certificate_count": (
            len(snapshot.certificates) if snapshot.certificates is not None else None
        ),
        "proxy_reachable_count": None,
        "proxy_unreachable_count": None,
        "proxy_unverified_count": None,
    }
    settings = settings or MonitoringSettings()
    if probes_enabled and observations is not None:
        observations = {
            key: value
            for key, value in observations.items()
            if settings.host(key).mode == "active"
        }
        counts.update(probe_counts(snapshot.hosts, observations))
    hosts = []
    for host in sorted(snapshot.hosts.values(), key=lambda item: item.id):
        result = (
            current_observation(host, observations)
            if probes_enabled and observations is not None
            else None
        )
        policy = settings.host(host.id)
        target = ProbeTarget.from_host(host)
        hosts.append(
            {
                "id": host.id,
                "domain_names": (
                    list(host.domain_names) if host.domain_names is not None else None
                ),
                "enabled": host.enabled,
                "nginx_online": host.nginx_online,
                "forward_host": host.forward_host,
                "forward_port": host.forward_port,
                "forward_scheme": host.forward_scheme,
                "certificate_id": host.certificate_id,
                "certificate_name": (
                    certificate_name(snapshot.certificates, host.certificate_id)
                    if certificates_enabled
                    else None
                ),
                "probe_scheme": target.url.scheme if target and target.url else None,
                "tls_error": result.http.tls_error if result else None,
                "http_reachable": result.http.reachable if result else None,
                "http_status": result.http.status if result else None,
                "response_ms": result.http.response_ms if result else None,
                "tcp_reachable": result.tcp_reachable if result else None,
                "statistics": history_view(host) if history_view else None,
                "failure_kind": observed_failure(result),
                "monitoring_mode": policy.mode,
                "threshold_override_ms": (
                    policy.threshold if policy.threshold != settings.threshold else None
                ),
                "failure_count_override": (
                    policy.failure_count
                    if policy.failure_count != settings.failure_count
                    else None
                ),
            }
        )
    certificates = None
    if certificates_enabled and snapshot.certificates is not None:
        certificates = [
            {
                "id": cert.id,
                "name": cert.nice_name,
                "domain_names": (
                    list(cert.domain_names) if cert.domain_names is not None else None
                ),
                "provider": cert.provider,
                "expires_on": cert.expires_on.isoformat() if cert.expires_on else None,
            }
            for cert in sorted(snapshot.certificates.values(), key=lambda item: item.id)
        ]
    return {
        "schema_version": 1,
        "api_status": "ok" if snapshot.health.status == "OK" else "other",
        "version": snapshot.health.version,
        "probes_enabled": probes_enabled,
        "certificates_enabled": certificates_enabled,
        "counts": counts,
        "hosts": hosts,
        "certificates": certificates,
    }
