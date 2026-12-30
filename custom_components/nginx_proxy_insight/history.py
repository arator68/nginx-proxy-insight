"""Bounded, observed-time HTTP history, independent of HA Recorder.

Hourly UTC buckets deliberately include the current partial hour; no synthetic
samples are created and no time is credited across interrupted measurements.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from math import isfinite

HOUR = 3600
RETENTION_HOURS = 30 * 24
PERIODS = {"24h": 24, "7d": 7 * 24, "30d": RETENTION_HOURS}


def _hour(timestamp: int) -> int:
    return timestamp // HOUR


def _iso(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, UTC).isoformat()


@dataclass(slots=True)
class Bucket:
    """Aggregates for one UTC hour; durations are estimated between checks."""

    observed: int = 0
    failed: int = 0
    checks: int = 0
    failures: int = 0
    outages: int = 0
    latency_count: int = 0
    latency_sum: float = 0.0

    def dump(self) -> list:
        return [
            self.observed,
            self.failed,
            self.checks,
            self.failures,
            self.outages,
            self.latency_count,
            self.latency_sum,
        ]

    @classmethod
    def load(cls, values) -> "Bucket | None":
        """Reject malformed stored observations rather than manufacturing data."""
        if (
            not isinstance(values, list)
            or len(values) != 7
            or any(type(value) is not int or value < 0 for value in values[:6])
            or type(values[6]) not in (int, float)
            or abs(values[6]) > 1e12
            or not isfinite(values[6])
            or values[6] < 0
        ):
            return None
        row = cls(*values)
        if (
            row.observed > HOUR
            or row.failed > row.observed
            or row.failures > row.checks
            or row.outages > row.failures
            or row.latency_count > row.checks
        ):
            return None
        return row


@dataclass(slots=True)
class HostHistory:
    """One resource and one checked destination; never resume a pre-restart span."""

    fingerprint: str
    buckets: dict[int, Bucket] = field(default_factory=dict)
    last_outage: int | None = None
    last_outage_seconds: int | None = None
    previous: tuple[int, bool] | None = None
    outage_start: int | None = None

    def interrupt(self) -> None:
        """End observation continuity without treating a gap as success/failure."""
        self.previous = None
        self.outage_start = None

    def prune(self, now: int) -> None:
        minimum = _hour(now) - RETENTION_HOURS + 1
        self.buckets = {
            hour: row
            for hour, row in self.buckets.items()
            if minimum <= hour <= _hour(now)
        }
        if self.last_outage is not None and not (
            minimum * HOUR <= self.last_outage <= now
        ):
            self.last_outage = None
            self.last_outage_seconds = None

    def _bucket(self, timestamp: int) -> Bucket:
        return self.buckets.setdefault(_hour(timestamp), Bucket())

    def observe(
        self,
        now: int,
        reachable: bool | None,
        response_ms: float | None,
        max_gap: int,
    ) -> None:
        """Credit time only between consecutive, valid measurements."""
        self.prune(now)
        if reachable is None:
            self.interrupt()
            return
        previous = self.previous
        if previous is not None:
            start, was_reachable = previous
            if now == start:
                return
            if not 0 < now - start <= max_gap:
                self.interrupt()
                previous = None
            else:
                # The last measured state is assumed until this check, never
                # extended beyond it. Split at UTC hour boundaries.
                while start < now:
                    end = min(now, (_hour(start) + 1) * HOUR)
                    row = self._bucket(start)
                    seconds = min(end - start, HOUR - row.observed)
                    row.observed += seconds
                    if not was_reachable:
                        row.failed += seconds
                    start = end
                if (
                    not was_reachable
                    and self.outage_start is not None
                    and self.last_outage is not None
                ):
                    self.last_outage_seconds = now - self.outage_start
        row = self._bucket(now)
        row.checks += 1
        if not reachable:
            row.failures += 1
            if previous is None or previous[1]:
                row.outages += 1
                self.outage_start = now
                self.last_outage = now
                self.last_outage_seconds = None
        else:
            self.outage_start = None
        if (
            type(response_ms) in (float, int)
            and isfinite(response_ms)
            and response_ms >= 0
        ):
            row.latency_count += 1
            row.latency_sum += response_ms
        self.previous = (now, reachable)
        self.prune(now)

    def view(self, now: int) -> dict:
        """Produce backend-owned summaries and a sparse hourly response chart."""
        self.prune(now)
        current = _hour(now)
        periods = {}
        for key, hours in PERIODS.items():
            first = current - hours + 1
            rows = [
                row for hour, row in self.buckets.items() if first <= hour <= current
            ]
            observed = sum(row.observed for row in rows)
            failed = sum(row.failed for row in rows)
            checks = sum(row.checks for row in rows)
            periods[key] = {
                "availability": (
                    round(100 * (observed - failed) / observed, 2) if observed else None
                ),
                "observed_seconds": observed,
                "downtime_seconds": failed if observed else None,
                "checks": checks,
                "outages": sum(row.outages for row in rows) if checks else None,
                "start": _iso(first * HOUR),
            }
        points = []
        for hour in range(current - 23, current + 1):
            row = self.buckets.get(hour)
            average = (
                round(row.latency_sum / row.latency_count, 1)
                if row and row.latency_count
                else None
            )
            points.append(
                {
                    "time": _iso(hour * HOUR),
                    "response_ms": average,
                    "failed_checks": row.failures if row else None,
                }
            )
        maximum = max(
            (
                point["response_ms"]
                for point in points
                if point["response_ms"] is not None
            ),
            default=None,
        )
        for point in points:
            value = point["response_ms"]
            point["height_percent"] = (
                round(100 * value / maximum, 2)
                if value is not None and maximum
                else (0 if value is not None else None)
            )
        return {
            "periods": periods,
            "latency": points,
            "latency_max_ms": maximum,
            "last_outage": (
                _iso(self.last_outage) if self.last_outage is not None else None
            ),
            "last_outage_seconds": self.last_outage_seconds,
        }

    def dump(self) -> dict:
        """Persist only aggregates and the last observed episode, never continuity."""
        return {
            "fingerprint": self.fingerprint,
            "buckets": {str(hour): row.dump() for hour, row in self.buckets.items()},
            "last_outage": self.last_outage,
            "last_outage_seconds": self.last_outage_seconds,
        }

    @classmethod
    def load(cls, data, now: int) -> "HostHistory | None":
        if not isinstance(data, dict):
            return None
        fingerprint = data.get("fingerprint")
        buckets = data.get("buckets")
        if (
            not isinstance(fingerprint, str)
            or len(fingerprint) != 64
            or not isinstance(buckets, dict)
        ):
            return None
        result = cls(fingerprint)
        minimum = _hour(now) - RETENTION_HOURS + 1
        for key, values in buckets.items():
            if (
                not isinstance(key, str)
                or not key.isascii()
                or not key.isdigit()
                or len(key) > 10
            ):
                continue
            hour = int(key)
            if minimum <= hour <= _hour(now) and (row := Bucket.load(values)):
                result.buckets[hour] = row
        last = data.get("last_outage")
        duration = data.get("last_outage_seconds")
        if type(last) is int and minimum * HOUR <= last <= now:
            result.last_outage = last
            if type(duration) is int and 0 <= duration <= now - last:
                result.last_outage_seconds = duration
        return result
