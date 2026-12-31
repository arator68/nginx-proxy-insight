"""Language-neutral health assessment and evidence-based incident tracking."""

import hashlib
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from .dead_host_probe import DeadHostTarget, current_dead_host
from .models import ProxyHost
from .monitoring import HostPolicy, MonitoringSettings
from .probe import HostObservation, ProbeTarget, current_observation
from .redirection_probe import RedirectionTarget, current_redirection
from .stream_probe import StreamTarget, current_stream
from .tls import TLS_ERRORS

HEALTH_STATES = (
    "healthy",
    "warning",
    "problem",
    "unverified",
    "monitoring_disabled",
    "no_checks",
    "inventory_unavailable",
)
HOST_HEALTH_STATES = (
    "healthy",
    "warning",
    "problem",
    "unverified",
    "disabled",
    "monitoring_disabled",
    "maintenance",
)
RESOURCE_TYPES = ("proxy_host", "redirection_host", "stream", "dead_host")
KINDS = ("http", "tcp", "slow", "api", "redirection", "listener_tcp", "dead_host")
RECENT_LIMIT = 50
RETENTION_SECONDS = 30 * 86400


def timestamp(value: int) -> str:
    """Format an observed epoch as UTC; the frontend localizes it."""
    return datetime.fromtimestamp(value, UTC).isoformat()


def conditions(
    observation: HostObservation | None, threshold: int
) -> dict[str, bool | None]:
    """True is a measured issue, False a confirmed good check."""
    if observation is None:
        return dict.fromkeys(("http", "tcp", "slow"))
    http = observation.http.reachable
    latency = observation.http.response_ms
    return {
        "http": None if http is None else not http,
        "tcp": (
            None if observation.tcp_reachable is None else not observation.tcp_reachable
        ),
        "slow": (
            latency > threshold
            if threshold and http is True and latency is not None
            else None
        ),
    }


def fingerprint(target, kind: str, policy: HostPolicy) -> str:
    """Do not attach an old incident to a changed measurement or criterion."""
    identity = (target, policy.threshold if kind == "slow" else 0)
    # Preserve the identity of incidents created before confirmation settings.
    if policy.failure_count != 1:
        identity = (*identity, policy.failure_count)
    return hashlib.sha256(repr(identity).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class HealthResource:
    """Normalized evidence for one resource, independent of its check protocol."""

    id: int
    enabled: bool | None
    name: str | None
    target: object
    policy: HostPolicy
    problem_kind: str
    checks: Mapping[str, bool | None]
    http_status: int | None
    response_ms: float | None
    tls_error: str | None = None


@dataclass(frozen=True, slots=True)
class HealthGroup:
    """One inventory and its independent measurement clock."""

    hosts: Mapping[int, HealthResource] | None
    probes_enabled: bool
    probe_sample: bool
    max_gap: int


def build_group(
    kind: str,
    hosts: Mapping | None,
    observations: Mapping,
    *,
    settings: MonitoringSettings,
    probes_enabled: bool,
    probe_sample: bool,
    max_gap: int,
    maintenance: frozenset[int] = frozenset(),
    listener_host: str | None = None,
) -> HealthGroup:
    """Adapt only current, matching probe evidence to the shared health rules."""
    if hosts is None:
        return HealthGroup(None, probes_enabled, probe_sample, max_gap)
    resources = {}
    for host in hosts.values():
        policy = (
            settings.host(host.id)
            if kind == "proxy_host"
            else HostPolicy(
                settings.threshold, settings.failure_count, host.id in maintenance
            )
        )
        name = None
        status = latency = tls_error = None
        if kind != "stream":
            name = host.domain_names[0] if host.domain_names else None
        if kind == "proxy_host":
            target = ProbeTarget.from_host(host)
            result = current_observation(host, observations)
            problem_kind = "http"
            checks = conditions(result, policy.threshold)
            if result is not None:
                status, latency = result.http.status, result.http.response_ms
                tls_error = result.http.tls_error
        elif kind == "stream":
            target = StreamTarget.from_host(host, listener_host)
            result = current_stream(host, observations, listener_host)
            name = (
                f"TCP {host.incoming_port}" if host.incoming_port is not None else None
            )
            problem_kind = "listener_tcp"
            reachable = result.reachable if result is not None else None
            downstream = result.target_reachable if result is not None else None
            latency = result.response_ms if result is not None else None
            checks = {
                problem_kind: None if reachable is None else not reachable,
                "tcp": None if downstream is None else not downstream,
            }
        else:
            if kind == "redirection_host":
                target = RedirectionTarget.from_host(host)
                result = current_redirection(host, observations)
                problem_kind = "redirection"
            elif kind == "dead_host":
                target = DeadHostTarget.from_host(host)
                result = current_dead_host(host, observations)
                problem_kind = "dead_host"
            else:
                raise ValueError(f"Unknown health resource type: {kind}")
            checks = {problem_kind: None if result is None else not result.matches}
            if result is not None:
                status, latency = result.status, result.response_ms
                tls_error = result.tls_error
        if policy.threshold:
            checks["slow"] = (
                latency > policy.threshold
                if checks[problem_kind] is False and latency is not None
                else None
            )
        else:
            checks.pop("slow", None)
        resources[host.id] = HealthResource(
            host.id,
            host.enabled,
            name,
            target,
            policy,
            problem_kind,
            checks,
            status,
            latency,
            tls_error,
        )
    return HealthGroup(resources, probes_enabled, probe_sample, max_gap)


@dataclass
class Incident:
    """An observed issue, counting only adjacent verified measurement intervals."""

    host_id: int | None
    kind: str
    fingerprint: str
    name: str | None
    started: int
    last_seen: int
    seconds: int = 0
    confirmed: bool = False
    ended: int | None = None
    outcome: str | None = None
    http_status: int | None = None
    response_ms: float | None = None
    resource_type: str = "proxy_host"
    tls_error: str | None = None

    @property
    def key(self) -> tuple[str, int | None, str]:
        return self.resource_type, self.host_id, self.kind

    def view(self) -> dict:
        return {
            "host_id": self.host_id,
            "resource_type": self.resource_type,
            "kind": self.kind,
            "name": self.name,
            "started": timestamp(self.started),
            "last_seen": timestamp(self.last_seen),
            "seconds": self.seconds,
            "confirmed": self.confirmed,
            "ended": timestamp(self.ended) if self.ended is not None else None,
            "outcome": self.outcome,
            "http_status": self.http_status,
            "response_ms": self.response_ms,
            "tls_error": self.tls_error,
        }

    @classmethod
    def load(cls, data: object, now: int) -> "Incident | None":
        """Ignore invalid records and never bridge a restart with measured time."""
        if not isinstance(data, dict):
            return None
        try:
            item = cls(**data)
        except TypeError:
            return None
        if item.kind == "api":
            item.resource_type = "api"
        if (
            item.kind not in KINDS
            or item.tls_error not in (None, *TLS_ERRORS)
            or (item.kind != "api" and item.resource_type not in RESOURCE_TYPES)
            or not isinstance(item.fingerprint, str)
            or (item.name is not None and not isinstance(item.name, str))
            or (item.kind == "api" and item.host_id is not None)
            or (item.kind != "api" and type(item.host_id) is not int)
            or any(
                type(value) is not int or value < 0
                for value in (item.started, item.last_seen, item.seconds)
            )
            or not item.started <= item.last_seen <= now
            or (
                item.ended is not None
                and (
                    type(item.ended) is not int
                    or not item.last_seen <= item.ended <= now
                )
            )
            or item.seconds > (item.ended or item.last_seen) - item.started
            or item.outcome not in (None, "recovered", "monitoring_ended")
            or (item.ended is None) != (item.outcome is None)
            or (
                item.http_status is not None
                and (
                    type(item.http_status) is not int
                    or not 100 <= item.http_status <= 599
                )
            )
            or (
                item.response_ms is not None
                and (
                    type(item.response_ms) not in (int, float)
                    or not 0 <= item.response_ms <= 60000
                )
            )
        ):
            return None
        item.confirmed = False
        return item


@dataclass(frozen=True, slots=True)
class PendingIssue:
    """An uninterrupted series of failed samples, not yet an alarm."""

    identity: str
    first_seen: int
    last_seen: int
    count: int


class HealthMonitor:
    """Maintain distinct incident streams; calculate all health counts here."""

    def __init__(self) -> None:
        self.active: dict[tuple[str, int | None, str], Incident] = {}
        self.recent: list[Incident] = []
        self.pending: dict[tuple[str, int, str], PendingIssue] = {}
        self.view: dict = {}

    def dump(self) -> dict:
        return {
            "active": [asdict(item) for item in self.active.values()],
            "recent": [asdict(item) for item in self.recent],
        }

    def load(self, data: object, now: int) -> None:
        if not isinstance(data, dict):
            return
        for key in ("active", "recent"):
            records = data.get(key)
            if not isinstance(records, list):
                continue
            for record in records:
                item = Incident.load(record, now)
                if item is None:
                    continue
                if key == "active" and item.ended is None:
                    self.active[item.key] = item
                elif key == "recent" and item.ended is not None:
                    self.recent.append(item)
        self._prune(now)

    def _prune(self, now: int) -> None:
        self.recent = sorted(
            (
                item
                for item in self.recent
                if item.ended is not None and now - item.ended <= RETENTION_SECONDS
            ),
            key=lambda item: item.ended,
            reverse=True,
        )[:RECENT_LIMIT]

    def _end(self, key: tuple, now: int, outcome: str) -> None:
        item = self.active.pop(key)
        item.ended = max(now, item.last_seen)
        item.outcome = outcome
        item.confirmed = False
        self.recent.append(item)

    def interrupt(self) -> None:
        self.pending.clear()
        for item in self.active.values():
            item.confirmed = False

    def _observe(
        self,
        key: tuple,
        issue: bool | None,
        *,
        now: int,
        max_gap: int,
        identity: str,
        name: str | None = None,
        resource: HealthResource | None = None,
    ) -> None:
        item = self.active.get(key)
        if item is not None and item.fingerprint != identity:
            self._end(key, now, "monitoring_ended")
            item = None
        if issue is None:
            if item is not None:
                item.confirmed = False
            return
        if item is not None:
            gap = now - item.last_seen
            if item.confirmed and 0 <= gap <= max_gap:
                item.seconds += gap
            if not issue:
                self._end(key, now, "recovered")
                return
        elif issue:
            item = self.active[key] = Incident(
                key[1], key[2], identity, name, now, now, resource_type=key[0]
            )
        if item is not None:
            item.confirmed = True
            item.last_seen = max(now, item.last_seen)
            item.name = name
            if resource is not None:
                item.http_status = resource.http_status
                item.response_ms = resource.response_ms
                item.tls_error = (
                    resource.tls_error if key[2] == resource.problem_kind else None
                )

    def _confirmed_check(
        self,
        resource_type: str,
        host: HealthResource,
        kind: str,
        issue: bool | None,
        policy: HostPolicy,
        *,
        now: int,
        max_gap: int,
        probe_sample: bool,
    ) -> bool | None:
        """Confirm only consecutive fresh failures; unknowns break a streak."""
        key = (resource_type, host.id, kind)
        identity = fingerprint(host.target, kind, policy)
        active = self.active.get(key)
        if issue is None:
            self.pending.pop(key, None)
            if active is not None:
                active.confirmed = False
            return None
        if not probe_sample:
            # API-only refreshes must never count as additional checks.
            if issue:
                return True if active and active.confirmed else None
            return False

        pending = None
        if issue and active is None:
            previous = self.pending.get(key)
            if (
                previous is not None
                and previous.identity == identity
                and 0 <= now - previous.last_seen <= max_gap
            ):
                pending = PendingIssue(
                    identity, previous.first_seen, now, previous.count + 1
                )
            else:
                pending = PendingIssue(identity, now, now, 1)
            if pending.count < policy.failure_count:
                self.pending[key] = pending
                return None
        self.pending.pop(key, None)
        self._observe(
            key,
            issue,
            now=now,
            max_gap=max_gap,
            identity=identity,
            name=host.name,
            resource=host,
        )
        if pending is not None:
            incident = self.active[key]
            incident.started = pending.first_seen
            incident.seconds = now - pending.first_seen
        return issue

    @staticmethod
    def _valid_check(host, kind, probes_enabled) -> bool:
        return bool(
            probes_enabled
            and host is not None
            and host.enabled is not False
            and host.policy.mode == "active"
            and kind in host.checks
        )

    def _evaluate_group(self, resource_type: str, group: HealthGroup, now: int) -> dict:
        hosts = group.hosts
        counts = dict.fromkeys(HOST_HEALTH_STATES)
        host_states = {}
        if hosts is None:
            for key, item in self.active.items():
                if key[0] == resource_type:
                    item.confirmed = False
            for key in list(self.pending):
                if key[0] == resource_type:
                    self.pending.pop(key)
            return {
                "counts": counts,
                "hosts": host_states,
                "state": "inventory_unavailable",
            }

        counts = dict.fromkeys(counts, 0)
        for key, item in list(self.active.items()):
            group_type, host_id, kind = key
            if group_type != resource_type:
                continue
            host = hosts.get(host_id)
            if not self._valid_check(host, kind, group.probes_enabled) or (
                host.enabled is True
                and item.fingerprint != fingerprint(host.target, kind, host.policy)
            ):
                self._end(key, now, "monitoring_ended")
        for key, pending in list(self.pending.items()):
            group_type, host_id, kind = key
            if group_type != resource_type:
                continue
            host = hosts.get(host_id)
            if (
                not self._valid_check(host, kind, group.probes_enabled)
                or host.enabled is not True
                or pending.identity != fingerprint(host.target, kind, host.policy)
            ):
                self.pending.pop(key)
        for host in hosts.values():
            policy = host.policy
            problem = warning = None
            if policy.maintenance:
                category = "maintenance"
            elif host.enabled is False:
                category = "disabled"
            elif not group.probes_enabled:
                category = "monitoring_disabled"
            else:
                confirmed = {
                    kind: self._confirmed_check(
                        resource_type,
                        host,
                        kind,
                        issue,
                        policy,
                        now=now,
                        max_gap=group.max_gap,
                        probe_sample=group.probe_sample,
                    )
                    for kind, issue in host.checks.items()
                }
                problem = confirmed[host.problem_kind]
                warning_checks = [
                    value
                    for kind, value in confirmed.items()
                    if kind != host.problem_kind
                ]
                warning = (
                    True
                    if any(value is True for value in warning_checks)
                    else (
                        None
                        if any(value is None for value in warning_checks)
                        else False
                    )
                )
                if problem is True:
                    category = "problem"
                elif warning is True:
                    category = "warning"
                elif problem is None or warning is None:
                    category = "unverified"
                else:
                    category = "healthy"
            counts[category] += 1
            host_states[str(host.id)] = {
                "state": category,
                "problem": problem,
                "warning": warning,
                "threshold_ms": policy.threshold,
                "failure_count": policy.failure_count,
            }
        state = (
            self._overall_state(counts, False)
            if group.probes_enabled
            else "monitoring_disabled"
        )
        return {"counts": counts, "hosts": host_states, "state": state}

    @staticmethod
    def _overall_state(counts: dict, partial: bool) -> str:
        if counts["problem"]:
            return "problem"
        if counts["warning"]:
            return "warning"
        if partial or counts["unverified"] or counts["monitoring_disabled"]:
            return "unverified"
        return "healthy" if counts["healthy"] else "no_checks"

    def update(
        self,
        hosts: Mapping[int, ProxyHost] | None,
        observations: Mapping[int, HostObservation],
        *,
        probes_enabled: bool,
        settings: MonitoringSettings,
        now: int,
        max_gap: int,
        inventory_sample: bool,
        probe_sample: bool,
        extra_groups: Mapping[str, HealthGroup] | None = None,
    ) -> None:
        """Combine types without advancing one group's clock on another's sample."""
        if inventory_sample:
            self._observe(
                ("api", None, "api"),
                hosts is None,
                now=now,
                max_gap=90,
                identity="api",
            )
        inputs = {
            "proxy_host": build_group(
                "proxy_host",
                hosts,
                observations,
                settings=settings,
                probes_enabled=probes_enabled,
                probe_sample=probe_sample,
                max_gap=max_gap,
            ),
            **(extra_groups or {}),
        }
        groups = {
            kind: self._evaluate_group(kind, group, now)
            for kind, group in inputs.items()
        }
        unavailable = [kind for kind, group in inputs.items() if group.hosts is None]
        if hosts is None:
            counts = dict.fromkeys(HOST_HEALTH_STATES)
            state = "inventory_unavailable"
        else:
            counts = {
                category: sum(
                    group["counts"][category]
                    for kind, group in groups.items()
                    if kind not in unavailable
                )
                for category in HOST_HEALTH_STATES
            }
            any_probes = any(group.probes_enabled for group in inputs.values())
            state = (
                "monitoring_disabled"
                if not unavailable and not any_probes
                else self._overall_state(counts, bool(unavailable))
            )
        self._prune(now)
        self.view = {
            "state": state,
            "counts": counts,
            "threshold_ms": settings.threshold,
            "failure_count": settings.failure_count,
            "hosts": groups["proxy_host"]["hosts"],
            "groups": groups,
            "unavailable_groups": unavailable,
            "active": [
                item.view()
                for item in sorted(
                    self.active.values(), key=lambda item: item.started, reverse=True
                )
            ],
            "recent": [item.view() for item in self.recent],
        }
