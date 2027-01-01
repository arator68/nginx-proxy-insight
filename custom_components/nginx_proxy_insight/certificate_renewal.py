"""Explicit, per-instance certificate renewal; never a scheduled write."""

import asyncio
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.service import async_register_admin_service

from .api import (
    NpmError,
    PermissionDenied,
    RenewalConflict,
    RenewalUnconfirmed,
)
from .const import CONF_CERTIFICATE_RENEWAL, DOMAIN
from .models import NPMPLUS, Certificate, InvalidResponse
from .monitoring import monitoring_signal

if TYPE_CHECKING:
    from .coordinator import NpmConfigEntry, NpmCoordinator

SERVICE_RENEW = "renew_certificate"
RENEW_SCHEMA = vol.Schema(
    {
        vol.Required("entry_id"): str,
        vol.Required("certificate_id"): vol.All(int, vol.Range(min=1)),
        vol.Required("confirmation_token"): vol.Match(r"^[0-9a-f]{64}$"),
        vol.Required("confirm"): vol.All(bool, vol.In([True])),
        vol.Optional("acknowledge_revocation", default=False): bool,
    }
)


def validation_error(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


class CertificateRenewal:
    """Track only one manual renewal at a time for the configured instance."""

    def __init__(self, coordinator: "NpmCoordinator", entry: "NpmConfigEntry") -> None:
        self.coordinator = coordinator
        self.entry = entry
        self.closing = False
        self.busy = False
        self._identity: tuple | None = None
        self._status: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(
            not self.closing
            and self.entry.options.get(CONF_CERTIFICATE_RENEWAL, False) is True
            and self.coordinator.monitor_certificates
            and self.coordinator.last_update_success
            and self.coordinator.data is not None
            and self.coordinator.data.health.supports_certificate_renewal
            and (
                self.coordinator.data.health.product != NPMPLUS
                or self.coordinator.certificate_timezone is not None
            )
        )

    def view(self, certificate: Certificate) -> dict | None:
        """Expose action state and a metadata confirmation token, never credentials."""
        if not self.enabled or not certificate.renewable:
            return None
        return {
            "confirmation_token": certificate.renewal_token,
            "busy": self.busy,
            "experimental": self.coordinator.data.health.product == NPMPLUS,
            "status": (
                self._status if self._identity == certificate.renewal_identity else None
            ),
        }

    @callback
    def _publish(self) -> None:
        async_dispatcher_send(
            self.coordinator.hass, monitoring_signal(self.entry.entry_id)
        )

    async def async_renew(
        self, cert_id: int, confirmation_token: str, *, acknowledge_revocation: bool
    ) -> None:
        """Require current inventory and confirmation; no automatic retries."""
        if not self.enabled:
            raise validation_error("renewal_disabled")
        if self.coordinator.maintenance_busy:
            raise validation_error("renewal_busy")
        if type(cert_id) is not int:
            raise validation_error("renewal_changed")
        cert = (self.coordinator.data.certificates or {}).get(cert_id)
        if (
            cert is None
            or not cert.renewable
            or confirmation_token != cert.renewal_token
        ):
            raise validation_error("renewal_changed")
        if (
            self.coordinator.data.health.product == NPMPLUS
            and not acknowledge_revocation
        ):
            raise validation_error("renewal_confirmation")

        # No await between the busy check and acquisition. This remains true
        # across all cards and service callers, independently of client state.
        self.busy = True
        self._identity = cert.renewal_identity
        self._status = "running"
        self._publish()
        error = None
        refresh = False
        try:
            await self.coordinator.api.renew_certificate(
                cert, acknowledge_revocation=acknowledge_revocation
            )
            self._status = "renewed"
            refresh = True
        except RenewalUnconfirmed:
            self._status = "unconfirmed"
            error = "renewal_unconfirmed"
            refresh = True
        except RenewalConflict:
            self._status = "failed"
            error = "renewal_changed"
            refresh = True
        except PermissionDenied:
            self._status = "denied"
            error = "renewal_permission"
        except (NpmError, InvalidResponse):
            self._status = "failed"
            error = "renewal_preflight"
        except asyncio.CancelledError:
            self._status = "unconfirmed"
            raise
        finally:
            try:
                # A confirmed response is not proof that nginx serves the new
                # certificate. Refresh the regular authoritative inventory.
                if refresh:
                    await self.coordinator.async_refresh()
            finally:
                self.busy = False
                self._publish()
        if error is not None:
            raise validation_error(error)


@callback
def async_setup_renewal(hass: HomeAssistant) -> None:
    """Register one explicitly confirmed, administrator-only card action."""

    async def renew(call: ServiceCall) -> None:
        # The admin helper permits context-free internal calls. This action
        # additionally requires an authenticated user and explicit confirmation.
        if call.context.user_id is None:
            raise validation_error("renewal_confirmation")
        entry = hass.config_entries.async_get_entry(call.data["entry_id"])
        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.state != ConfigEntryState.LOADED
        ):
            raise validation_error("renewal_disabled")
        await entry.runtime_data.certificate_renewal.async_renew(
            call.data["certificate_id"],
            call.data["confirmation_token"],
            acknowledge_revocation=call.data["acknowledge_revocation"],
        )

    async_register_admin_service(
        hass, DOMAIN, SERVICE_RENEW, renew, schema=RENEW_SCHEMA
    )
