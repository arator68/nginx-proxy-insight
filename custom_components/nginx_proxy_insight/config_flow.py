"""Native configuration and reauthentication flow."""

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector

from .api import (
    AuthenticationFailed,
    ConnectionFailed,
    NpmError,
    PermissionDenied,
    TwoFactorRequired,
    normalize_base_url,
)
from .const import (
    CONF_ACTIVE_PROBES,
    CONF_ALLOW_HTTP,
    CONF_AUTO_CLEANUP,
    CONF_CERTIFICATES,
    CONF_PROBE_INTERVAL,
    CONF_SLOW_RESPONSE_MS,
    DEFAULT_PROBE_INTERVAL,
    DEFAULT_SLOW_RESPONSE_MS,
    DOMAIN,
    MAX_PROBE_INTERVAL,
    MAX_SLOW_RESPONSE_MS,
    MIN_PROBE_INTERVAL,
)
from .coordinator import make_api, validate_access
from .models import InvalidResponse


class NpmConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure a NPM server using its origin and read-capable credentials."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Expose active probe settings independently of API authentication."""
        return NpmOptionsFlow()

    @staticmethod
    @callback
    def _schema(defaults: dict | None = None) -> vol.Schema:
        defaults = defaults or {}
        schema = {
            vol.Required(
                CONF_URL, description={"suggested_value": defaults.get(CONF_URL, "")}
            ): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.URL)
            ),
            vol.Required(
                CONF_USERNAME,
                description={"suggested_value": defaults.get(CONF_USERNAME, "")},
            ): selector.TextSelector(),
            # Never include the stored secret in a form default or placeholder.
            vol.Required(CONF_PASSWORD): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
            vol.Required(
                CONF_ALLOW_HTTP, default=defaults.get(CONF_ALLOW_HTTP, False)
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_CERTIFICATES, default=defaults.get(CONF_CERTIFICATES, True)
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_AUTO_CLEANUP, default=defaults.get(CONF_AUTO_CLEANUP, False)
            ): selector.BooleanSelector(),
        }
        return vol.Schema(schema)

    async def _validate(self, data: dict) -> tuple[dict | None, str | None]:
        try:
            origin = str(
                normalize_base_url(data[CONF_URL], allow_http=data[CONF_ALLOW_HTTP])
            )
        except ValueError:
            return None, "invalid_url"
        validated = {**data, CONF_URL: origin}
        try:
            await validate_access(
                make_api(self.hass, validated), certificates=data[CONF_CERTIFICATES]
            )
        except TwoFactorRequired:
            return None, "two_factor_required"
        except AuthenticationFailed:
            return None, "invalid_auth"
        except PermissionDenied:
            return None, "insufficient_permissions"
        except ConnectionFailed:
            return None, "cannot_connect"
        except (NpmError, InvalidResponse):
            return None, "invalid_response"
        return validated, None

    async def async_step_user(self, user_input=None):
        """Create an integration entry; identical origins cannot be duplicated."""
        errors = {}
        if user_input is not None:
            data, error = await self._validate(user_input)
            if error is None:
                await self.async_set_unique_id(data[CONF_URL])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Nginx Proxy Manager ({data[CONF_URL]})", data=data
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="user", data_schema=self._schema(user_input), errors=errors
        )

    async def async_step_reauth(self, entry_data):
        """Prompt for replacement credentials after authentication failure."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Do not allow a different server to inherit this server's resource IDs."""
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            data = {**entry.data, **user_input}
            validated, error = await self._validate(data)
            if error is None:
                return self.async_update_reload_and_abort(entry, data=validated)
            errors["base"] = error

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_USERNAME,
                    description={"suggested_value": entry.data.get(CONF_USERNAME, "")},
                ): selector.TextSelector(),
                vol.Required(CONF_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=schema, errors=errors
        )

    async def async_step_reconfigure(self, user_input=None):
        """Update account and certificate monitoring, keeping the server identity."""
        entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            try:
                origin = str(
                    normalize_base_url(
                        user_input[CONF_URL], allow_http=user_input[CONF_ALLOW_HTTP]
                    )
                )
            except ValueError:
                errors["base"] = "invalid_url"
            else:
                if origin != entry.data[CONF_URL]:
                    errors["base"] = "different_server"
                else:
                    data, error = await self._validate(user_input)
                    if error is None:
                        return self.async_update_reload_and_abort(entry, data=data)
                    errors["base"] = error

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self._schema(user_input or dict(entry.data)),
            errors=errors,
        )


class NpmOptionsFlow(config_entries.OptionsFlowWithReload):
    """Set up optional active monitoring without changing credentials."""

    async def async_step_init(self, user_input=None):
        """Configure the probe cadence independently of API polling."""
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    CONF_ACTIVE_PROBES: user_input[CONF_ACTIVE_PROBES],
                    CONF_PROBE_INTERVAL: int(user_input[CONF_PROBE_INTERVAL]),
                    CONF_SLOW_RESPONSE_MS: int(
                        user_input.get(CONF_SLOW_RESPONSE_MS, DEFAULT_SLOW_RESPONSE_MS)
                    ),
                },
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ACTIVE_PROBES,
                        default=options.get(CONF_ACTIVE_PROBES, False),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_PROBE_INTERVAL,
                        default=options.get(
                            CONF_PROBE_INTERVAL, DEFAULT_PROBE_INTERVAL
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=MIN_PROBE_INTERVAL,
                            max=MAX_PROBE_INTERVAL,
                            step=1,
                            mode=selector.NumberSelectorMode.BOX,
                            unit_of_measurement="s",
                        )
                    ),
                    vol.Required(
                        CONF_SLOW_RESPONSE_MS,
                        default=options.get(
                            CONF_SLOW_RESPONSE_MS, DEFAULT_SLOW_RESPONSE_MS
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0,
                            max=MAX_SLOW_RESPONSE_MS,
                            step=1,
                            mode=selector.NumberSelectorMode.BOX,
                            unit_of_measurement="ms",
                        )
                    ),
                }
            ),
        )
