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
from .entity import NpmEntity
from .models import DeadHost, ProxyHost, RedirectionHost, Stream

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


class NpmHistorySensor(NpmEntity, SensorEntity):
    """Use cached backend statistics; no extra polling or stored attributes."""

    _unrecorded_attributes = frozenset({"observed_seconds", "checks", "window_start"})

    def __init__(
        self,
        entry: NpmConfigEntry,
        resource_id: int,
        description: SensorEntityDescription,
        kind: str = "proxy_host",
    ) -> None:
        self.entity_description = description
        super().__init__(entry, description.key, kind, resource_id)
        if kind == "stream":
            self._attr_translation_key = f"stream_{description.key}"

    @property
    def _probes(self):
        if self.kind == "dead_host":
            return self.coordinator.dead_host_probes
        if self.kind == "stream":
            return self.coordinator.stream_probes
        if self.kind == "redirection_host":
            return self.coordinator.redirection_probes
        return self.coordinator.probes

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        probes = self._probes
        if probes is not None:
            self.async_on_remove(
                probes.async_add_listener(self._handle_coordinator_update)
            )

    @property
    def available(self) -> bool:
        probes = self._probes
        return super().available and probes is not None and probes.last_update_success

    def _view(self) -> dict | None:
        resource = self.resource
        probes = self._probes
        if (
            not isinstance(resource, (ProxyHost, RedirectionHost, Stream, DeadHost))
            or probes is None
        ):
            return None
        return probes.history.view(resource)

    @property
    def native_value(self) -> int | float | datetime | None:
        view = self._view()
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
        view = self._view()
        if view is None:
            return None
        period = view["periods"][key.removeprefix("availability_")]
        return {
            "observed_seconds": period["observed_seconds"],
            "checks": period["checks"],
            "window_start": period["start"],
        }
