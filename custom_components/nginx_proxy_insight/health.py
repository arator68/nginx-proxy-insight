"""Language-neutral health assessment and evidence-based incident tracking."""

import hashlib
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from .models import ProxyHost
from .monitoring import HostPolicy, MonitoringSettings
from .probe import HostObservation, ProbeTarget, current_observation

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
KINDS = ("http", "tcp", "slow", "api")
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


def fingerprint(host: ProxyHost, kind: str, policy: HostPolicy) -> str:
    """Do not attach an old incident to a changed measurement or criterion."""
    identity = (ProbeTarget.from_host(host), policy.threshold if kind == "slow" else 0)
    # Preserve the identity of incidents created before confirmation settings.
    if policy.failure_count != 1:
        identity = (*identity, policy.failure_count)
    return hashlib.sha256(repr(identity).encode()).hexdigest()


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

    def view(self) -> dict:
        return {
            "host_id": self.host_id,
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
        if (
            item.kind not in KINDS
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
        self.active: dict[tuple[int | None, str], Incident] = {}
        self.recent: list[Incident] = []
        self.pending: dict[tuple[int, str], PendingIssue] = {}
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
                    self.active[(item.host_id, item.kind)] = item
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
        observation: HostObservation | None = None,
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
            item = self.active[key] = Incident(key[0], key[1], identity, name, now, now)
        if item is not None:
            item.confirmed = True
            item.last_seen = max(now, item.last_seen)
            item.name = name
            if observation is not None:
                item.http_status = observation.http.status
                item.response_ms = observation.http.response_ms

    def _confirmed_check(
        self,
        host: ProxyHost,
        kind: str,
        issue: bool | None,
        policy: HostPolicy,
        *,
        now: int,
        max_gap: int,
        probe_sample: bool,
        observation: HostObservation | None,
    ) -> bool | None:
        """Confirm only consecutive fresh failures; unknowns break a streak."""
        key = (host.id, kind)
        identity = fingerprint(host, kind, policy)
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
            name=host.domain_names[0] if host.domain_names else None,
            observation=observation,
        )
        if pending is not None:
            incident = self.active[key]
            incident.started = pending.first_seen
            incident.seconds = now - pending.first_seen
        return issue

    @staticmethod
    def _valid_check(host, kind, policy, probes_enabled) -> bool:
        return bool(
            probes_enabled
            and host is not None
            and host.enabled is not False
            and policy.mode == "active"
            and (kind != "slow" or policy.threshold)
        )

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
    ) -> None:
        """Inventory-only updates never add elapsed host measurement time."""
        if inventory_sample:
            self._observe(
                (None, "api"),
                hosts is None,
                now=now,
                max_gap=90,
                identity="api",
            )
        counts = dict.fromkeys(HOST_HEALTH_STATES)
        host_states = {}
        if hosts is None:
            for key, item in self.active.items():
                if key[0] is not None:
                    item.confirmed = False
            self.pending.clear()
            state = "inventory_unavailable"
        else:
            counts = dict.fromkeys(counts, 0)
            for key, item in list(self.active.items()):
                host_id, kind = key
                if host_id is None:
                    continue
                host = hosts.get(host_id)
                policy = settings.host(host_id)
                if not self._valid_check(host, kind, policy, probes_enabled) or (
                    host.enabled is True
                    and item.fingerprint != fingerprint(host, kind, policy)
                ):
                    self._end(key, now, "monitoring_ended")
            for key, pending in list(self.pending.items()):
                host_id, kind = key
                host = hosts.get(host_id)
                policy = settings.host(host_id)
                if (
                    not self._valid_check(host, kind, policy, probes_enabled)
                    or host.enabled is not True
                    or pending.identity != fingerprint(host, kind, policy)
                ):
                    self.pending.pop(key)
            for host in hosts.values():
                policy = settings.host(host.id)
                problem = warning = None
                if policy.maintenance:
                    category = "maintenance"
                elif host.enabled is False:
                    category = "disabled"
                elif policy.mode != "active":
                    category = policy.mode
                elif not probes_enabled:
                    category = "monitoring_disabled"
                else:
                    observation = current_observation(host, observations)
                    checks = conditions(observation, policy.threshold)
                    confirmed = {
                        kind: self._confirmed_check(
                            host,
                            kind,
                            issue,
                            policy,
                            now=now,
                            max_gap=max_gap,
                            probe_sample=probe_sample,
                            observation=observation,
                        )
                        for kind, issue in checks.items()
                        if kind != "slow" or policy.threshold
                    }
                    problem = confirmed["http"]
                    warning_checks = [confirmed["tcp"]]
                    if policy.threshold:
                        warning_checks.append(confirmed["slow"])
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
            if not probes_enabled:
                state = "monitoring_disabled"
            else:
                state = next(
                    (
                        category
                        for category in ("problem", "warning", "unverified", "healthy")
                        if counts[category]
                    ),
                    "no_checks",
                )
        self._prune(now)
        self.view = {
            "state": state,
            "counts": counts,
            "threshold_ms": settings.threshold,
            "failure_count": settings.failure_count,
            "hosts": host_states,
            "active": [
                item.view()
                for item in sorted(
                    self.active.values(), key=lambda item: item.started, reverse=True
                )
            ],
            "recent": [item.view() for item in self.recent],
        }
