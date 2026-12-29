"""Nginx Proxy Insight."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .cleanup import track_cleanup
from .const import DOMAIN, PLATFORMS
from .coordinator import NpmConfigEntry, NpmCoordinator, make_api
from .entity import instance_identity, track_device_metadata


async def async_setup_entry(hass: HomeAssistant, entry: NpmConfigEntry) -> bool:
    """Set up a Nginx Proxy Manager instance from a validated config entry."""
    coordinator = NpmCoordinator(hass, entry, make_api(hass, entry.data))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, instance_identity(entry))},
        name=entry.title,
        model="Nginx Proxy Manager",
        sw_version=coordinator.data.health.version,
        configuration_url=entry.data["url"],
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    track_device_metadata(entry)
    track_cleanup(entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NpmConfigEntry) -> bool:
    """Unload platforms; Home Assistant owns the shared HTTP session."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
