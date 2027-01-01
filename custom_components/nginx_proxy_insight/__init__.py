"""Nginx Proxy Insight."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.util.dt import async_get_time_zone

from .card_resources import async_remove_card_resource, async_setup_card
from .certificate_renewal import async_setup_renewal
from .cleanup import track_cleanup
from .const import (
    CONF_ACTIVE_PROBES,
    CONF_CERTIFICATE_TIMEZONE,
    CONF_DEAD_HOST_PROBES,
    CONF_PROBE_CA_PEM,
    CONF_REDIRECTION_PROBES,
    CONF_SERVER_PRODUCT,
    CONF_STREAM_PROBES,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import NpmConfigEntry, NpmCoordinator, make_api
from .dead_host_coordinator import DeadHostCoordinator
from .entity import instance_identity, track_device_metadata
from .health_store import HealthTracker, health_store
from .history_store import (
    dead_host_history_store,
    history_store,
    redirection_history_store,
    stream_history_store,
)
from .maintenance import (
    dead_host_maintenance_store,
    maintenance_store,
    redirection_maintenance_store,
    stream_maintenance_store,
)
from .models import NPM, NPMPLUS
from .probe_coordinator import ProbeCoordinator
from .redirection_coordinator import RedirectionCoordinator
from .stream_coordinator import StreamCoordinator
from .tls import build_probe_ssl_context

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register frontend assets independently of the NPM connection."""
    async_setup_renewal(hass)
    await async_setup_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: NpmConfigEntry) -> bool:
    """Set up a Nginx Proxy Manager instance from a validated config entry."""
    pem = entry.options.get(CONF_PROBE_CA_PEM, "")
    ssl_context = (
        await hass.async_add_executor_job(build_probe_ssl_context, pem) if pem else True
    )
    timezone = None
    if entry.data.get(CONF_SERVER_PRODUCT) == NPMPLUS:
        zone_name = entry.options.get(CONF_CERTIFICATE_TIMEZONE)
        if isinstance(zone_name, str) and zone_name:
            try:
                timezone = await async_get_time_zone(zone_name)
            except ValueError:
                pass  # Invalid persisted settings must not invent an expiry.
    api = make_api(
        hass,
        {CONF_SERVER_PRODUCT: NPM, **entry.data},
        certificate_timezone=timezone,
    )
    coordinator = NpmCoordinator(hass, entry, api, certificate_timezone=timezone)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await coordinator.maintenance.async_load()
    await coordinator.redirection_maintenance.async_load()
    await coordinator.stream_maintenance.async_load()
    await coordinator.dead_host_maintenance.async_load()
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, instance_identity(entry))},
        name=entry.title,
        model=coordinator.data.health.product_name,
        sw_version=coordinator.data.health.version,
        configuration_url=entry.data["url"],
    )
    if entry.options.get(CONF_ACTIVE_PROBES, False):
        coordinator.probes = ProbeCoordinator(
            coordinator, entry, ssl_context=ssl_context
        )
        await coordinator.probes.history.async_load()
        await coordinator.probes.async_refresh()
    if entry.options.get(CONF_REDIRECTION_PROBES, False):
        coordinator.redirection_probes = RedirectionCoordinator(
            coordinator, entry, ssl_context=ssl_context
        )
        await coordinator.redirection_probes.history.async_load()
        await coordinator.redirection_probes.async_refresh()
    if entry.options.get(CONF_STREAM_PROBES, False):
        coordinator.stream_probes = StreamCoordinator(coordinator, entry)
        await coordinator.stream_probes.history.async_load()
        await coordinator.stream_probes.async_refresh()
    if entry.options.get(CONF_DEAD_HOST_PROBES, False):
        coordinator.dead_host_probes = DeadHostCoordinator(
            coordinator, entry, ssl_context=ssl_context
        )
        await coordinator.dead_host_probes.history.async_load()
        await coordinator.dead_host_probes.async_refresh()
    coordinator.health_tracker = HealthTracker(coordinator, entry)
    await coordinator.health_tracker.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    track_device_metadata(entry)
    track_cleanup(entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NpmConfigEntry) -> bool:
    """Unload platforms; Home Assistant owns the shared HTTP session."""
    renewal = entry.runtime_data.certificate_renewal
    if renewal.busy:
        return False
    renewal.closing = True
    maintenance = entry.runtime_data.maintenance
    redirection_maintenance = entry.runtime_data.redirection_maintenance
    maintenance.closing = True
    redirection_maintenance.closing = True
    entry.runtime_data.stream_maintenance.closing = True
    entry.runtime_data.dead_host_maintenance.closing = True
    async with maintenance.lock:
        pass
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unloaded:
        renewal.closing = False
        maintenance.closing = False
        redirection_maintenance.closing = False
        entry.runtime_data.stream_maintenance.closing = False
        entry.runtime_data.dead_host_maintenance.closing = False
    if unloaded and entry.runtime_data.probes is not None:
        await entry.runtime_data.probes.history.async_flush()
    if unloaded and entry.runtime_data.redirection_probes is not None:
        await entry.runtime_data.redirection_probes.history.async_flush()
    if unloaded and entry.runtime_data.stream_probes is not None:
        await entry.runtime_data.stream_probes.history.async_flush()
    if unloaded and entry.runtime_data.dead_host_probes is not None:
        await entry.runtime_data.dead_host_probes.history.async_flush()
    if unloaded:
        await entry.runtime_data.health_tracker.async_flush()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: NpmConfigEntry) -> None:
    """Remove only this instance's history; preserve the shared card."""
    await maintenance_store(hass, entry.entry_id).async_remove()
    await redirection_maintenance_store(hass, entry.entry_id).async_remove()
    await stream_maintenance_store(hass, entry.entry_id).async_remove()
    await dead_host_maintenance_store(hass, entry.entry_id).async_remove()
    await history_store(hass, entry.entry_id).async_remove()
    await redirection_history_store(hass, entry.entry_id).async_remove()
    await stream_history_store(hass, entry.entry_id).async_remove()
    await dead_host_history_store(hass, entry.entry_id).async_remove()
    await health_store(hass, entry.entry_id).async_remove()
    if not any(
        item.entry_id != entry.entry_id
        for item in hass.config_entries.async_entries(DOMAIN)
    ):
        await async_remove_card_resource(hass)
