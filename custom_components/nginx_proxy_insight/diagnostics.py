"""Intentionally minimal, allowlisted diagnostics without private inventory."""

from homeassistant.core import HomeAssistant

from .coordinator import NpmConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: NpmConfigEntry
) -> dict:
    """Expose update status and totals, not configuration, credentials or names."""
    coordinator = entry.runtime_data
    snapshot = coordinator.data
    return {
        "last_update_success": coordinator.last_update_success,
        "monitor_certificates": coordinator.monitor_certificates,
        "auto_cleanup": coordinator.auto_cleanup,
        "complete_proxy_host_scope": bool(
            snapshot
            and coordinator.last_update_success
            and snapshot.scope
            and snapshot.scope.all_proxy_hosts
        ),
        "complete_certificate_scope": bool(
            snapshot
            and coordinator.last_update_success
            and snapshot.scope
            and snapshot.scope.all_certificates
            and snapshot.certificates is not None
        ),
        "product": snapshot.health.product if snapshot else None,
        "version": snapshot.health.version if snapshot else None,
        "visible_proxy_hosts": (
            len(snapshot.hosts)
            if snapshot and coordinator.last_update_success
            else None
        ),
        "visible_redirection_hosts": (
            len(snapshot.redirections)
            if snapshot
            and coordinator.last_update_success
            and snapshot.redirections is not None
            else None
        ),
        "visible_streams": (
            len(snapshot.streams)
            if snapshot
            and coordinator.last_update_success
            and snapshot.streams is not None
            else None
        ),
        "visible_dead_hosts": (
            len(snapshot.dead_hosts)
            if snapshot
            and coordinator.last_update_success
            and snapshot.dead_hosts is not None
            else None
        ),
        "visible_certificates": (
            len(snapshot.certificates)
            if snapshot
            and coordinator.last_update_success
            and snapshot.certificates is not None
            else None
        ),
    }
