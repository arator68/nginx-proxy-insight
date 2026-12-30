"""Native sensors for observed-time availability and recorded outages."""

from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import PERCENTAGE, UnitOfTime
from homeassistant.helpers.entity import EntityCategory

from .coordinator import NpmConfigEntry
from .models import ProxyHost
from .probe_entity import NpmProbeEntity

HISTORY_SENSORS = (
    *(
        SensorEntityDescription(
            key=f"availability_{period}",
            native_unit_of_measurement=PERCENTAGE,
            suggested_display_precision=2,
            entity_category=EntityCategory.DIAGNOSTIC,
        )
        for period in ("24h", "7d", "30d")
    ),
    SensorEntityDescription(
        key="outages_24h", entity_category=EntityCategory.DIAGNOSTIC
    ),
    SensorEntityDescription(
        key="downtime_24h",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="last_outage",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


class NpmHistorySensor(NpmProbeEntity, SensorEntity):
    """Use cached backend statistics; no extra polling or stored attributes."""

    _unrecorded_attributes = frozenset({"observed_seconds", "checks", "window_start"})

    def __init__(
        self,
        entry: NpmConfigEntry,
        resource_id: int,
        description: SensorEntityDescription,
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key, "proxy_host", resource_id)

    @property
    def native_value(self) -> int | float | datetime | None:
        resource = self.resource
        probes = self.coordinator.probes
        if not isinstance(resource, ProxyHost) or probes is None:
            return None
        view = probes.history.view(resource)
        if view is None:
            return None
        key = self.entity_description.key
        if key == "last_outage":
            value = view["last_outage"]
            return datetime.fromisoformat(value) if value is not None else None
        if key == "outages_24h":
            return view["periods"]["24h"]["outages"]
        if key == "downtime_24h":
            return view["periods"]["24h"]["downtime_seconds"]
        return view["periods"][key.removeprefix("availability_")]["availability"]

    @property
    def extra_state_attributes(self) -> dict | None:
        """Expose coverage for availability rather than implying full history."""
        key = self.entity_description.key
        if not key.startswith("availability_"):
            return None
        resource = self.resource
        probes = self.coordinator.probes
        if not isinstance(resource, ProxyHost) or probes is None:
            return None
        view = probes.history.view(resource)
        if view is None:
            return None
        period = view["periods"][key.removeprefix("availability_")]
        return {
            "observed_seconds": period["observed_seconds"],
            "checks": period["checks"],
            "window_start": period["start"],
        }
