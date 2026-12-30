"""Per-instance and per-proxy monitoring settings, independent of HA and NPM."""

from collections.abc import Mapping
from dataclasses import dataclass, field

CONF_HOST_SETTINGS = "host_settings"
CONF_REDIRECTION_SETTINGS = "redirection_host_settings"
CONF_DEAD_HOST_SETTINGS = "dead_host_settings"
CONF_STREAM_SETTINGS = "stream_settings"
CONF_FAILURE_COUNT = "failure_count"
CONF_HOST_MONITORING = "host_monitoring"
CONF_MAINTENANCE = "maintenance"
CONF_MAINTENANCE_NPM = "maintenance_npm"
CONF_SLOW_RESPONSE_MS = "slow_response_ms"
DEFAULT_SLOW_RESPONSE_MS = 1000
MAX_SLOW_RESPONSE_MS = 60000
DEFAULT_FAILURE_COUNT = 1
MAX_FAILURE_COUNT = 10
INHERIT_THRESHOLD = -1
INHERIT_FAILURE_COUNT = 0


def _integer(value, minimum, maximum, default):
    return value if type(value) is int and minimum <= value <= maximum else default


@dataclass(frozen=True, slots=True)
class HostPolicy:
    """Effective settings for a stable NPM resource ID."""

    threshold: int
    failure_count: int
    monitoring: bool = True
    maintenance: bool = False
    maintenance_npm: bool = False

    @property
    def mode(self) -> str:
        if self.maintenance:
            return "maintenance"
        return "active" if self.monitoring else "monitoring_disabled"


@dataclass(frozen=True, slots=True)
class MonitoringSettings:
    """Default settings plus local overrides; never modify NPM itself."""

    threshold: int = DEFAULT_SLOW_RESPONSE_MS
    failure_count: int = DEFAULT_FAILURE_COUNT
    overrides: Mapping = field(default_factory=dict)

    @classmethod
    def from_options(cls, options: Mapping) -> "MonitoringSettings":
        overrides = options.get(CONF_HOST_SETTINGS)
        return cls(
            _integer(
                options.get(CONF_SLOW_RESPONSE_MS),
                0,
                MAX_SLOW_RESPONSE_MS,
                DEFAULT_SLOW_RESPONSE_MS,
            ),
            _integer(
                options.get(CONF_FAILURE_COUNT),
                1,
                MAX_FAILURE_COUNT,
                DEFAULT_FAILURE_COUNT,
            ),
            overrides if isinstance(overrides, Mapping) else {},
        )

    def host(self, host_id: int) -> HostPolicy:
        """Only explicit, valid local values override the global defaults."""
        raw = self.overrides.get(str(host_id))
        raw = raw if isinstance(raw, Mapping) else {}
        return HostPolicy(
            _integer(
                raw.get(CONF_SLOW_RESPONSE_MS), 0, MAX_SLOW_RESPONSE_MS, self.threshold
            ),
            _integer(
                raw.get(CONF_FAILURE_COUNT), 1, MAX_FAILURE_COUNT, self.failure_count
            ),
            raw.get(CONF_HOST_MONITORING) is not False,
            raw.get(CONF_MAINTENANCE) is True,
            raw.get(CONF_MAINTENANCE_NPM) is True,
        )

    def monitored_hosts(self, hosts: Mapping) -> dict:
        """Exclude paused hosts before any HTTP/TCP connections are attempted."""
        return {
            key: host for key, host in hosts.items() if self.host(key).mode == "active"
        }

    def host_form(self, host_id: int) -> dict:
        """Preserve inheritance rather than replacing it with today's defaults."""
        raw = self.overrides.get(str(host_id))
        raw = raw if isinstance(raw, Mapping) else {}
        policy = self.host(host_id)
        return {
            CONF_HOST_MONITORING: policy.monitoring,
            CONF_MAINTENANCE: policy.maintenance,
            CONF_MAINTENANCE_NPM: policy.maintenance_npm,
            CONF_SLOW_RESPONSE_MS: _integer(
                raw.get(CONF_SLOW_RESPONSE_MS),
                -1,
                MAX_SLOW_RESPONSE_MS,
                INHERIT_THRESHOLD,
            ),
            CONF_FAILURE_COUNT: _integer(
                raw.get(CONF_FAILURE_COUNT), 0, MAX_FAILURE_COUNT, INHERIT_FAILURE_COUNT
            ),
        }


def with_host_options(options: Mapping, host_id: int, override: dict) -> dict:
    """Replace one canonical host policy without changing other options."""
    overrides = dict(MonitoringSettings.from_options(options).overrides)
    if override == MonitoringSettings().host_form(host_id):
        overrides.pop(str(host_id), None)
    else:
        overrides[str(host_id)] = override
    return {**options, CONF_HOST_SETTINGS: overrides}


def monitoring_signal(entry_id: str) -> str:
    """Notify only this entry's entities of a local policy change."""
    return f"nginx_proxy_insight_monitoring_{entry_id}"


@dataclass(frozen=True, slots=True)
class RedirectionPolicy:
    """Independent per-redirection maintenance and opt-in NPM coupling."""

    maintenance: bool = False
    maintenance_npm: bool = False

    @classmethod
    def from_options(
        cls,
        options: Mapping,
        host_id: int,
        settings_key: str = CONF_REDIRECTION_SETTINGS,
    ) -> "RedirectionPolicy":
        overrides = options.get(settings_key)
        raw = overrides.get(str(host_id)) if isinstance(overrides, Mapping) else None
        raw = raw if isinstance(raw, Mapping) else {}
        return cls(
            raw.get(CONF_MAINTENANCE) is True,
            raw.get(CONF_MAINTENANCE_NPM) is True,
        )


def with_redirection_options(
    options: Mapping,
    host_id: int,
    policy: RedirectionPolicy,
    settings_key: str = CONF_REDIRECTION_SETTINGS,
) -> dict:
    """Replace only one redirection policy; never reuse proxy host IDs."""
    raw = options.get(settings_key)
    overrides = dict(raw) if isinstance(raw, Mapping) else {}
    if policy == RedirectionPolicy():
        overrides.pop(str(host_id), None)
    else:
        overrides[str(host_id)] = {
            CONF_MAINTENANCE: policy.maintenance,
            CONF_MAINTENANCE_NPM: policy.maintenance_npm,
        }
    return {**options, settings_key: overrides}
