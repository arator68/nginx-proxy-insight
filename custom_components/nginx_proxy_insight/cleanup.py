"""Conservative, opt-in cleanup of resources confirmed absent by NPM."""

import logging
from time import monotonic

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, UPDATE_INTERVAL
from .coordinator import NpmConfigEntry
from .models import resource_identity

_LOGGER = logging.getLogger(__name__)


@callback
def track_cleanup(entry: NpmConfigEntry) -> None:
    """Require two authoritative observations separated by one polling interval.

    Scope must be confirmed before and after the inventory. Restricted accounts,
    failed requests, optional certificate failures or changed permissions reset
    evidence. The integration never modifies NPM. Disabled HA devices are retained.
    """
    coordinator = entry.runtime_data
    if not coordinator.auto_cleanup:
        return

    # Resource key -> (authenticated user ID, first observation monotonic time).
    missing: dict[tuple[str, int], tuple[int, float]] = {}
    minimum_age = UPDATE_INTERVAL.total_seconds()

    @callback
    def reconcile() -> None:
        if not coordinator.last_update_success or coordinator.data.scope is None:
            missing.clear()
            return

        data = coordinator.data
        scope = data.scope
        registry = dr.async_get(coordinator.hass)
        entities = er.async_get(coordinator.hass)
        candidates: set[tuple[str, int]] = set()
        now = monotonic()
        prefix = f"{entry.entry_id}:"
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
            if device.disabled_by is not None or len(device.identifiers) != 1:
                continue
            domain, identity = next(iter(device.identifiers))
            if domain != DOMAIN or not identity.startswith(prefix):
                continue
            parts = identity[len(prefix) :].split(":")
            if len(parts) != 2 or not parts[1].isdigit():
                continue
            kind, resource_id = parts[0], int(parts[1])
            if resource_id <= 0 or kind not in ("proxy_host", "certificate"):
                continue
            if identity != resource_identity(entry.entry_id, kind, resource_id):
                continue
            if kind == "proxy_host":
                authoritative = scope.all_proxy_hosts
                records = data.hosts
            else:
                authoritative = scope.all_certificates and data.certificates is not None
                records = data.certificates
            if not authoritative or records is None or resource_id in records:
                continue
            # A device with foreign entities or children is never removed.
            if any(
                entity.config_entry_id != entry.entry_id or entity.platform != DOMAIN
                for entity in er.async_entries_for_device(
                    entities, device.id, include_disabled_entities=True
                )
            ) or dr.async_entries_for_parent_device(registry, device.id):
                continue
            candidates.add((kind, resource_id))
            previous = missing.get((kind, resource_id))
            if previous is None or previous[0] != scope.user_id:
                missing[(kind, resource_id)] = (scope.user_id, now)
                continue
            if now - previous[1] < minimum_age:
                continue
            # The HA device-registry removal event also removes owned entities.
            registry.async_remove_device(device.id)
            missing.pop((kind, resource_id), None)
            _LOGGER.info("Removed a confirmed absent NPM %s device", kind)

        for key in set(missing) - candidates:
            missing.pop(key, None)

    entry.async_on_unload(coordinator.async_add_listener(reconcile))
