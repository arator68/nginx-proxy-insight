"""Language-neutral health assessment and evidence-based incident tracking."""

import hashlib
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from .models import ProxyHost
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


def fingerprint(host: ProxyHost, kind: str, threshold: int) -> str:
    """Do not attach an old incident to a changed measurement or criterion."""
    return hashlib.sha256(
        repr((ProbeTarget.from_host(host), threshold if kind == "slow" else 0)).encode()
    ).hexdigest()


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


class HealthMonitor:
    """Maintain distinct incident streams; calculate all health counts here."""

    def __init__(self) -> None:
        self.active: dict[tuple[int | None, str], Incident] = {}
        self.recent: list[Incident] = []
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
            item = self.active[key] = Incident(
                key[0], key[1], identity, name, now, now
            )
        if item is not None:
            item.confirmed = True
            item.last_seen = max(now, item.last_seen)
            item.name = name
            if observation is not None:
                item.http_status = observation.http.status
                item.response_ms = observation.http.response_ms

    def update(
        self,
        hosts: Mapping[int, ProxyHost] | None,
        observations: Mapping[int, HostObservation],
        *,
        probes_enabled: bool,
        threshold: int,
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
        counts = dict.fromkeys(
            ("healthy", "warning", "problem", "unverified", "disabled")
        )
        if hosts is None:
            for key, item in self.active.items():
                if key[0] is not None:
                    item.confirmed = False
            state = "inventory_unavailable"
        else:
            counts = dict.fromkeys(counts, 0)
            for key, item in list(self.active.items()):
                host_id, kind = key
                if host_id is None:
                    continue
                host = hosts.get(host_id)
                if (
                    not probes_enabled
                    or host is None
                    or host.enabled is False
                    or (kind == "slow" and not threshold)
                    or (
                        host.enabled is True
                        and item.fingerprint != fingerprint(host, kind, threshold)
                    )
                ):
                    self._end(key, now, "monitoring_ended")
            for host in hosts.values():
                if host.enabled is False:
                    counts["disabled"] += 1
                    continue
                observation = (
                    current_observation(host, observations) if probes_enabled else None
                )
                checks = conditions(observation, threshold)
                if host.enabled is not True:
                    observation = None
                    checks = conditions(None, threshold)
                for kind, issue in checks.items():
                    key = (host.id, kind)
                    if probe_sample and host.enabled is True and probes_enabled:
                        if kind == "slow" and not threshold:
                            continue
                        self._observe(
                            key,
                            issue,
                            now=now,
                            max_gap=max_gap,
                            identity=fingerprint(host, kind, threshold),
                            name=host.domain_names[0] if host.domain_names else None,
                            observation=observation,
                        )
                    elif issue is None and key in self.active:
                        self.active[key].confirmed = False
                relevant = [checks["http"], checks["tcp"]]
                if threshold:
                    relevant.append(checks["slow"])
                category = (
                    "problem"
                    if checks["http"] is True
                    else "warning"
                    if any(value is True for value in relevant)
                    else "unverified"
                    if any(value is None for value in relevant)
                    else "healthy"
                )
                counts[category] += 1
            state = (
                "monitoring_disabled"
                if not probes_enabled
                else "problem"
                if counts["problem"]
                else "warning"
                if counts["warning"]
                else "unverified"
                if counts["unverified"]
                else "healthy"
                if counts["healthy"]
                else "no_checks"
            )
        self._prune(now)
        self.view = {
            "state": state,
            "counts": counts,
            "threshold_ms": threshold,
            "active": [
                item.view()
                for item in sorted(
                    self.active.values(), key=lambda item: item.started, reverse=True
                )
            ],
            "recent": [item.view() for item in self.recent],
        }
