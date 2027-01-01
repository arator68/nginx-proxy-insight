"""Deliver backend-owned dashboard data through a permission-aware HA entity."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.helpers.entity import EntityCategory

from .coordinator import NpmConfigEntry
from .dead_host_overview import dead_host_view
from .entity import NpmEntity
from .models import NPMPLUS
from .overview import build_overview, certificate_name
from .redirection_overview import redirection_view
from .stream_overview import stream_view

OVERVIEW_DESCRIPTION = SensorEntityDescription(
    key="dashboard_overview",
    device_class=SensorDeviceClass.ENUM,
    options=["ready"],
    entity_category=EntityCategory.DIAGNOSTIC,
    icon="mdi:view-dashboard-outline",
)


class NpmOverviewSensor(NpmEntity, SensorEntity):
    """Update on both schedules; keep detailed payload out of recorder history."""

    _unrecorded_attributes = frozenset({"overview"})

    def __init__(self, entry: NpmConfigEntry) -> None:
        self.entity_description = OVERVIEW_DESCRIPTION
        super().__init__(entry, OVERVIEW_DESCRIPTION.key)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        probes = self.coordinator.probes
        if probes is not None:
            self.async_on_remove(
                probes.async_add_listener(self._handle_coordinator_update)
            )

        redirections = self.coordinator.redirection_probes
        if redirections is not None:
            self.async_on_remove(
                redirections.async_add_listener(self._handle_coordinator_update)
            )

        streams = self.coordinator.stream_probes
        if streams is not None:
            self.async_on_remove(
                streams.async_add_listener(self._handle_coordinator_update)
            )

        dead_hosts = self.coordinator.dead_host_probes
        if dead_hosts is not None:
            self.async_on_remove(
                dead_hosts.async_add_listener(self._handle_coordinator_update)
            )

    @property
    def native_value(self) -> str:
        """Ready means a current inventory exists, not that hosts are healthy."""
        return "ready"

    @property
    def capability_attributes(self) -> dict:
        """Keep the dashboard identity even when HA removes state attributes."""
        return {
            **(super().capability_attributes or {}),
            "nginx_proxy_insight_dashboard": True,
            "nginx_proxy_insight_instance": self._entry.entry_id,
        }

    @property
    def extra_state_attributes(self) -> dict:
        attrs = {"instance_name": self._entry.title}
        if not self.coordinator.last_update_success:
            return attrs
        probes = self.coordinator.probes
        attrs["overview"] = build_overview(
            self.coordinator.data,
            probes.data if probes is not None and probes.last_update_success else None,
            probes_enabled=probes is not None,
            certificates_enabled=self.coordinator.monitor_certificates,
            history_view=probes.history.view if probes is not None else None,
            settings=self.coordinator.monitoring,
        )
        redirections = self.coordinator.redirection_probes
        attrs["overview"]["redirections"] = redirection_view(
            self.coordinator.data.redirections,
            (
                redirections.data
                if redirections is not None and redirections.last_update_success
                else None
            ),
            probes_enabled=redirections is not None,
            maintenance=self.coordinator.redirection_maintenance_ids,
            history_view=(
                redirections.history.view if redirections is not None else None
            ),
        )
        streams = self.coordinator.stream_probes
        attrs["overview"]["streams"] = stream_view(
            self.coordinator.data.streams,
            (
                streams.data
                if streams is not None and streams.last_update_success
                else None
            ),
            probes_enabled=streams is not None,
            listener_host=streams.listener_host if streams is not None else None,
            maintenance=self.coordinator.stream_maintenance_ids,
            history_view=streams.history.view if streams is not None else None,
        )
        dead_hosts = self.coordinator.dead_host_probes
        attrs["overview"]["dead_hosts"] = dead_host_view(
            self.coordinator.data.dead_hosts,
            (
                dead_hosts.data
                if dead_hosts is not None and dead_hosts.last_update_success
                else None
            ),
            probes_enabled=dead_hosts is not None,
            maintenance=self.coordinator.dead_host_maintenance_ids,
            history_view=dead_hosts.history.view if dead_hosts is not None else None,
        )
        certificates = (
            self.coordinator.data.certificates
            if self.coordinator.monitor_certificates
            else None
        )
        attrs["overview"]["certificate_timezone_required"] = (
            self.coordinator.monitor_certificates
            and self.coordinator.data.health.product == NPMPLUS
            and self.coordinator.certificate_timezone is None
        )
        for row in attrs["overview"]["certificates"] or []:
            action = self.coordinator.certificate_renewal.view(certificates[row["id"]])
            if action is not None:
                row["renewal"] = action
        for group in ("redirections", "streams", "dead_hosts"):
            for row in attrs["overview"][group]["hosts"] or []:
                row["certificate_name"] = certificate_name(
                    certificates, row["certificate_id"]
                )
        return attrs
