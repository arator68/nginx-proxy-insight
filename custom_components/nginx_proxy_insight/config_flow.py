"""Native configuration and reauthentication flow."""

from zoneinfo import available_timezones

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.util.dt import async_get_time_zone

from .api import (
    AuthenticationFailed,
    ConnectionFailed,
    HttpsRequired,
    NpmError,
    PasswordLoginDisabled,
    PermissionDenied,
    ServerChanged,
    TwoFactorRequired,
    normalize_base_url,
    normalize_tls_fingerprint,
)
from .const import (
    CONF_ACTIVE_PROBES,
    CONF_ALLOW_HTTP,
    CONF_AUTO_CLEANUP,
    CONF_CERTIFICATE_RENEWAL,
    CONF_CERTIFICATE_TIMEZONE,
    CONF_CERTIFICATES,
    CONF_DEAD_HOST_PROBES,
    CONF_PROBE_CA_PEM,
    CONF_PROBE_INTERVAL,
    CONF_REDIRECTION_PROBES,
    CONF_SERVER_PRODUCT,
    CONF_SLOW_RESPONSE_MS,
    CONF_STREAM_PROBE_HOST,
    CONF_STREAM_PROBES,
    CONF_TLS_FINGERPRINT,
    DEFAULT_PROBE_INTERVAL,
    DEFAULT_SLOW_RESPONSE_MS,
    DOMAIN,
    MAX_PROBE_INTERVAL,
    MAX_SLOW_RESPONSE_MS,
    MIN_PROBE_INTERVAL,
)
from .coordinator import temporary_api, validate_access
from .entity import dead_host_name, proxy_name, redirection_name, stream_name
from .models import NPM, NPMPLUS, InvalidResponse
from .monitoring import (
    CONF_DEAD_HOST_SETTINGS,
    CONF_FAILURE_COUNT,
    CONF_MAINTENANCE,
    CONF_MAINTENANCE_NPM,
    CONF_STREAM_SETTINGS,
    DEFAULT_FAILURE_COUNT,
    MAX_FAILURE_COUNT,
    MonitoringSettings,
    RedirectionPolicy,
    with_host_options,
    with_redirection_options,
)
from .probe import literal_host
from .tls import build_probe_ssl_context

_TIMEZONE_UNSET = "not_configured"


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
            vol.Optional(
                CONF_TLS_FINGERPRINT,
                description={"suggested_value": defaults.get(CONF_TLS_FINGERPRINT, "")},
            ): selector.TextSelector(),
            vol.Required(
                CONF_CERTIFICATES, default=defaults.get(CONF_CERTIFICATES, True)
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_AUTO_CLEANUP, default=defaults.get(CONF_AUTO_CLEANUP, False)
            ): selector.BooleanSelector(),
        }
        return vol.Schema(schema)

    async def _validate(
        self, data: dict, expected_product: str | None = None
    ) -> tuple[dict | None, str | None]:
        try:
            origin = str(
                normalize_base_url(data[CONF_URL], allow_http=data[CONF_ALLOW_HTTP])
            )
        except ValueError:
            return None, "invalid_url"
        validated = {**data, CONF_URL: origin}
        try:
            fingerprint = normalize_tls_fingerprint(data.get(CONF_TLS_FINGERPRINT))
            if fingerprint and not origin.startswith("https://"):
                raise ValueError
        except ValueError:
            return None, "invalid_tls_fingerprint"
        validated.pop(CONF_TLS_FINGERPRINT, None)
        if fingerprint:
            validated[CONF_TLS_FINGERPRINT] = fingerprint
        if expected_product is not None:
            validated[CONF_SERVER_PRODUCT] = expected_product
        try:
            with temporary_api(self.hass, validated) as api:
                health = await validate_access(
                    api, certificates=data[CONF_CERTIFICATES]
                )
        except HttpsRequired:
            return None, "npmplus_https_required"
        except PasswordLoginDisabled:
            return None, "npmplus_password_disabled"
        except ServerChanged:
            return None, "different_server"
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
        if expected_product is not None and health.product != expected_product:
            return None, "different_server"
        if health.product == NPMPLUS:
            if not origin.startswith("https://"):
                return None, "npmplus_https_required"
            if data.get(CONF_AUTO_CLEANUP):
                return None, "npmplus_cleanup_unsupported"
        validated[CONF_SERVER_PRODUCT] = health.product
        return validated, None

    async def async_step_user(self, user_input=None):
        """Create an integration entry; identical origins cannot be duplicated."""
        errors = {}
        if user_input is not None:
            data, error = await self._validate(user_input)
            if error is None:
                await self.async_set_unique_id(data[CONF_URL])
                self._abort_if_unique_id_configured()
                product = (
                    "NPMplus"
                    if data[CONF_SERVER_PRODUCT] == NPMPLUS
                    else "Nginx Proxy Manager"
                )
                return self.async_create_entry(
                    title=f"{product} ({data[CONF_URL]})", data=data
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
            validated, error = await self._validate(
                data, entry.data.get(CONF_SERVER_PRODUCT, NPM)
            )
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
                    data, error = await self._validate(
                        user_input, entry.data.get(CONF_SERVER_PRODUCT, NPM)
                    )
                    if error is None:
                        return self.async_update_reload_and_abort(entry, data=data)
                    errors["base"] = error

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self._schema(user_input or dict(entry.data)),
            errors=errors,
        )


class NpmOptionsFlow(config_entries.OptionsFlowWithReload):
    """Configure local monitoring, preserving NPM credentials and identities."""

    _host_id: int | None = None
    _redirection_id: int | None = None
    _stream_id: int | None = None
    _dead_host_id: int | None = None

    async def async_step_init(self, user_input=None):
        """Keep global and per-host controls separate."""
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "global_settings",
                "tls_settings",
                "certificate_renewal",
                *(
                    ["certificate_timezone"]
                    if self.config_entry.data.get(CONF_SERVER_PRODUCT) == NPMPLUS
                    else []
                ),
                "select_host",
                "select_redirection_host",
                "select_stream",
                "select_dead_host",
            ],
        )

    async def async_step_certificate_renewal(self, user_input=None):
        """Opt in to manual certificate writes, separately from monitoring."""
        options = dict(self.config_entry.options)
        errors = {}
        if user_input is not None:
            coordinator = getattr(self.config_entry, "runtime_data", None)
            if coordinator is not None and coordinator.maintenance_busy:
                return self.async_abort(reason="maintenance_busy")
            enabled = user_input[CONF_CERTIFICATE_RENEWAL]
            if enabled and (
                coordinator is None
                or not coordinator.last_update_success
                or not coordinator.monitor_certificates
                or not coordinator.data.health.supports_certificate_renewal
            ):
                errors[CONF_CERTIFICATE_RENEWAL] = "renewal_unavailable"
            elif enabled and (
                coordinator.data.health.product == NPMPLUS
                and coordinator.certificate_timezone is None
            ):
                errors[CONF_CERTIFICATE_RENEWAL] = "certificate_timezone_required"
            else:
                options[CONF_CERTIFICATE_RENEWAL] = enabled
                return self.async_create_entry(title="", data=options)
        return self.async_show_form(
            step_id="certificate_renewal",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_CERTIFICATE_RENEWAL,
                        default=options.get(CONF_CERTIFICATE_RENEWAL, False),
                    ): selector.BooleanSelector(),
                }
            ),
        )

    async def async_step_certificate_timezone(self, user_input=None):
        """Confirm the NPMplus container's own IANA timezone, not HA's zone."""
        options = dict(self.config_entry.options)
        errors = {}
        if self.config_entry.data.get(CONF_SERVER_PRODUCT) != NPMPLUS:
            return await self.async_step_init()
        if user_input is not None:
            selected = user_input[CONF_CERTIFICATE_TIMEZONE]
            name = "" if selected == _TIMEZONE_UNSET else selected
            timezone = None
            if name:
                try:
                    timezone = await async_get_time_zone(name)
                except ValueError:
                    pass
            if name and timezone is None:
                errors[CONF_CERTIFICATE_TIMEZONE] = "invalid_certificate_timezone"
            else:
                coordinator = getattr(self.config_entry, "runtime_data", None)
                if coordinator is not None and coordinator.maintenance_busy:
                    return self.async_abort(reason="maintenance_busy")
                if name:
                    options[CONF_CERTIFICATE_TIMEZONE] = name
                else:
                    options.pop(CONF_CERTIFICATE_TIMEZONE, None)
                    options[CONF_CERTIFICATE_RENEWAL] = False
                return self.async_create_entry(title="", data=options)
        # ZoneInfo enumeration reads the system/tzdata database. Do it off
        # the event loop, and let the native dropdown search long option lists.
        zones = await self.hass.async_add_executor_job(available_timezones)
        saved = options.get(CONF_CERTIFICATE_TIMEZONE)
        if not isinstance(saved, str):
            saved = ""
        if saved and saved not in zones:
            try:
                if await async_get_time_zone(saved) is not None:
                    zones.add(saved)
            except ValueError:
                pass
        choices = [_TIMEZONE_UNSET, *sorted(zones)]
        return self.async_show_form(
            step_id="certificate_timezone",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_CERTIFICATE_TIMEZONE,
                        default=saved if saved in zones else _TIMEZONE_UNSET,
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=choices,
                            mode=selector.SelectSelectorMode.DROPDOWN,
                            translation_key="certificate_timezone",
                        )
                    ),
                }
            ),
        )

    async def async_step_tls_settings(self, user_input=None):
        """Trust an explicit public CA only for this entry's HTTPS probes."""
        errors = {}
        options = dict(self.config_entry.options)
        if user_input is not None:
            pem = user_input.get(CONF_PROBE_CA_PEM, "")
            try:
                await self.hass.async_add_executor_job(build_probe_ssl_context, pem)
            except ValueError:
                errors[CONF_PROBE_CA_PEM] = "invalid_probe_ca"
            else:
                coordinator = getattr(self.config_entry, "runtime_data", None)
                if coordinator is not None and coordinator.maintenance_busy:
                    return self.async_abort(reason="maintenance_busy")
                if pem.strip():
                    options[CONF_PROBE_CA_PEM] = pem.strip()
                else:
                    options.pop(CONF_PROBE_CA_PEM, None)
                return self.async_create_entry(title="", data=options)
        return self.async_show_form(
            step_id="tls_settings",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_PROBE_CA_PEM,
                        default=options.get(CONF_PROBE_CA_PEM, ""),
                    ): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    ),
                }
            ),
        )

    @staticmethod
    def _number(minimum, maximum, unit=None):
        config = {
            "min": minimum,
            "max": maximum,
            "step": 1,
            "mode": selector.NumberSelectorMode.BOX,
        }
        if unit is not None:
            config["unit_of_measurement"] = unit
        return selector.NumberSelector(selector.NumberSelectorConfig(**config))

    async def async_step_global_settings(self, user_input=None):
        """Configure defaults without discarding existing host overrides."""
        errors = {}
        if user_input is not None:
            listener = user_input.get(
                CONF_STREAM_PROBE_HOST,
                self.config_entry.options.get(CONF_STREAM_PROBE_HOST, ""),
            ).strip()
            if listener and literal_host(listener) is None:
                errors[CONF_STREAM_PROBE_HOST] = "invalid_stream_probe_host"
            else:
                return self._save_global_settings(user_input, listener)
        options = self.config_entry.options
        settings = MonitoringSettings.from_options(options)
        return self.async_show_form(
            step_id="global_settings",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ACTIVE_PROBES,
                        default=options.get(CONF_ACTIVE_PROBES, False),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_REDIRECTION_PROBES,
                        default=options.get(CONF_REDIRECTION_PROBES, False),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_STREAM_PROBES,
                        default=options.get(CONF_STREAM_PROBES, False),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_DEAD_HOST_PROBES,
                        default=options.get(CONF_DEAD_HOST_PROBES, False),
                    ): selector.BooleanSelector(),
                    vol.Optional(
                        CONF_STREAM_PROBE_HOST,
                        default=(
                            user_input.get(CONF_STREAM_PROBE_HOST, "")
                            if user_input
                            else options.get(CONF_STREAM_PROBE_HOST, "")
                        ),
                    ): selector.TextSelector(),
                    vol.Required(
                        CONF_PROBE_INTERVAL,
                        default=options.get(
                            CONF_PROBE_INTERVAL, DEFAULT_PROBE_INTERVAL
                        ),
                    ): self._number(MIN_PROBE_INTERVAL, MAX_PROBE_INTERVAL, "s"),
                    vol.Required(
                        CONF_SLOW_RESPONSE_MS, default=settings.threshold
                    ): self._number(0, MAX_SLOW_RESPONSE_MS, "ms"),
                    vol.Required(
                        CONF_FAILURE_COUNT, default=settings.failure_count
                    ): self._number(1, MAX_FAILURE_COUNT),
                }
            ),
        )

    def _save_global_settings(self, user_input, listener):
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if coordinator is not None and coordinator.maintenance_busy:
            return self.async_abort(reason="maintenance_busy")
        return self.async_create_entry(
            title="",
            data={
                **self.config_entry.options,
                CONF_ACTIVE_PROBES: user_input[CONF_ACTIVE_PROBES],
                CONF_REDIRECTION_PROBES: user_input.get(
                    CONF_REDIRECTION_PROBES,
                    self.config_entry.options.get(CONF_REDIRECTION_PROBES, False),
                ),
                CONF_STREAM_PROBES: user_input.get(
                    CONF_STREAM_PROBES,
                    self.config_entry.options.get(CONF_STREAM_PROBES, False),
                ),
                CONF_DEAD_HOST_PROBES: user_input.get(
                    CONF_DEAD_HOST_PROBES,
                    self.config_entry.options.get(CONF_DEAD_HOST_PROBES, False),
                ),
                CONF_STREAM_PROBE_HOST: listener,
                CONF_PROBE_INTERVAL: int(user_input[CONF_PROBE_INTERVAL]),
                CONF_SLOW_RESPONSE_MS: int(
                    user_input.get(CONF_SLOW_RESPONSE_MS, DEFAULT_SLOW_RESPONSE_MS)
                ),
                CONF_FAILURE_COUNT: int(
                    user_input.get(CONF_FAILURE_COUNT, DEFAULT_FAILURE_COUNT)
                ),
            },
        )

    def _hosts(self):
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if coordinator is None or not coordinator.last_update_success:
            return None
        return coordinator.data.hosts

    async def async_step_select_host(self, user_input=None):
        """Choose a currently visible NPM resource by ID, not its name."""
        hosts = self._hosts()
        if not hosts:
            return self.async_abort(reason="no_current_hosts")
        errors = {}
        if user_input is not None:
            selected = {str(host_id): host_id for host_id in hosts}.get(
                user_input["host_id"]
            )
            if selected is not None:
                self._host_id = selected
                return await self.async_step_host_settings()
            errors["base"] = "host_unavailable"
        choices = [
            selector.SelectOptionDict(
                value=str(host.id), label=f"{proxy_name(host)} (#{host.id})"
            )
            for host in sorted(
                hosts.values(), key=lambda item: (proxy_name(item).casefold(), item.id)
            )
        ]
        return self.async_show_form(
            step_id="select_host",
            data_schema=vol.Schema(
                {
                    vol.Required("host_id"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=choices, mode=selector.SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_host_settings(self, user_input=None):
        """Set a host's policy; inheritance is explicit and persistent."""
        hosts = self._hosts()
        if hosts is None or self._host_id not in hosts:
            return self.async_abort(reason="no_current_hosts")
        host = hosts[self._host_id]
        options = self.config_entry.options
        settings = MonitoringSettings.from_options(options)
        defaults = settings.host_form(host.id)
        plus = self.config_entry.data.get(CONF_SERVER_PRODUCT) == NPMPLUS
        errors = {}
        if user_input is not None:
            controller = self.config_entry.runtime_data.maintenance
            if self.config_entry.runtime_data.maintenance_busy:
                return self.async_abort(reason="maintenance_busy")
            override = {
                CONF_MAINTENANCE: defaults[CONF_MAINTENANCE],
                CONF_MAINTENANCE_NPM: (
                    False
                    if plus
                    else user_input.get(
                        CONF_MAINTENANCE_NPM, defaults[CONF_MAINTENANCE_NPM]
                    )
                ),
                CONF_SLOW_RESPONSE_MS: int(user_input[CONF_SLOW_RESPONSE_MS]),
                CONF_FAILURE_COUNT: int(user_input[CONF_FAILURE_COUNT]),
            }
            # The device switch owns the pause state. Read the current
            # options on submission, even if the form has been open for a while.
            journaled = host.id in controller.records
            if (defaults[CONF_MAINTENANCE] or journaled) and (
                defaults[CONF_MAINTENANCE_NPM] != override[CONF_MAINTENANCE_NPM]
            ):
                errors["base"] = "maintenance_coupling_locked"
            else:
                return self.async_create_entry(
                    title="", data=with_host_options(options, host.id, override)
                )
        return self.async_show_form(
            step_id="host_settings",
            errors=errors,
            description_placeholders={"host": proxy_name(host)},
            data_schema=vol.Schema(
                {
                    **(
                        {}
                        if plus
                        else {
                            vol.Required(
                                CONF_MAINTENANCE_NPM,
                                default=defaults[CONF_MAINTENANCE_NPM],
                            ): selector.BooleanSelector()
                        }
                    ),
                    vol.Required(
                        CONF_SLOW_RESPONSE_MS, default=defaults[CONF_SLOW_RESPONSE_MS]
                    ): self._number(-1, MAX_SLOW_RESPONSE_MS, "ms"),
                    vol.Required(
                        CONF_FAILURE_COUNT, default=defaults[CONF_FAILURE_COUNT]
                    ): self._number(0, MAX_FAILURE_COUNT),
                }
            ),
        )

    def _redirections(self):
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if coordinator is None or not coordinator.last_update_success:
            return None
        return coordinator.data.redirections

    async def async_step_select_redirection_host(self, user_input=None):
        """Select a redirection by its own stable resource ID."""
        hosts = self._redirections()
        if not hosts:
            return self.async_abort(reason="no_current_redirections")
        errors = {}
        if user_input is not None:
            selected = {str(host_id): host_id for host_id in hosts}.get(
                user_input["host_id"]
            )
            if selected is not None:
                self._redirection_id = selected
                return await self.async_step_redirection_host_settings()
            errors["base"] = "redirection_host_unavailable"
        choices = [
            selector.SelectOptionDict(
                value=str(host.id), label=f"{redirection_name(host)} (#{host.id})"
            )
            for host in sorted(
                hosts.values(),
                key=lambda item: (redirection_name(item).casefold(), item.id),
            )
        ]
        return self.async_show_form(
            step_id="select_redirection_host",
            data_schema=vol.Schema(
                {
                    vol.Required("host_id"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=choices, mode=selector.SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_redirection_host_settings(self, user_input=None):
        """Saving options never writes to NPM; explicit switch controls coupling."""
        if self.config_entry.data.get(CONF_SERVER_PRODUCT) == NPMPLUS:
            return self.async_abort(reason="npmplus_local_maintenance")
        hosts = self._redirections()
        if hosts is None or self._redirection_id not in hosts:
            return self.async_abort(reason="no_current_redirections")
        host = hosts[self._redirection_id]
        coordinator = self.config_entry.runtime_data
        controller = coordinator.redirection_maintenance
        options = self.config_entry.options
        defaults = RedirectionPolicy.from_options(options, host.id)
        errors = {}
        if user_input is not None:
            if coordinator.maintenance_busy:
                return self.async_abort(reason="maintenance_busy")
            policy = RedirectionPolicy(
                defaults.maintenance, user_input[CONF_MAINTENANCE_NPM]
            )
            journaled = host.id in controller.records
            if (
                defaults.maintenance or journaled
            ) and defaults.maintenance_npm != policy.maintenance_npm:
                errors["base"] = "maintenance_coupling_locked"
            else:
                return self.async_create_entry(
                    title="", data=with_redirection_options(options, host.id, policy)
                )
        return self.async_show_form(
            step_id="redirection_host_settings",
            description_placeholders={"host": redirection_name(host)},
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_MAINTENANCE_NPM, default=defaults.maintenance_npm
                    ): selector.BooleanSelector(),
                }
            ),
        )

    def _streams(self):
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if coordinator is None or not coordinator.last_update_success:
            return None
        return coordinator.data.streams

    async def async_step_select_stream(self, user_input=None):
        """Select a stream by its own stable resource ID."""
        hosts = self._streams()
        if not hosts:
            return self.async_abort(reason="no_current_streams")
        errors = {}
        if user_input is not None:
            selected = {str(host_id): host_id for host_id in hosts}.get(
                user_input["host_id"]
            )
            if selected is not None:
                self._stream_id = selected
                return await self.async_step_stream_settings()
            errors["base"] = "stream_unavailable"
        choices = [
            selector.SelectOptionDict(
                value=str(host.id), label=f"{stream_name(host)} (#{host.id})"
            )
            for host in sorted(
                hosts.values(),
                key=lambda item: (stream_name(item).casefold(), item.id),
            )
        ]
        return self.async_show_form(
            step_id="select_stream",
            data_schema=vol.Schema(
                {
                    vol.Required("host_id"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=choices, mode=selector.SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_stream_settings(self, user_input=None):
        """Saving options never writes to NPM; explicit switch controls coupling."""
        if self.config_entry.data.get(CONF_SERVER_PRODUCT) == NPMPLUS:
            return self.async_abort(reason="npmplus_local_maintenance")
        hosts = self._streams()
        if hosts is None or self._stream_id not in hosts:
            return self.async_abort(reason="no_current_streams")
        host = hosts[self._stream_id]
        coordinator = self.config_entry.runtime_data
        controller = coordinator.stream_maintenance
        options = self.config_entry.options
        defaults = RedirectionPolicy.from_options(
            options, host.id, CONF_STREAM_SETTINGS
        )
        errors = {}
        if user_input is not None:
            if coordinator.maintenance_busy:
                return self.async_abort(reason="maintenance_busy")
            policy = RedirectionPolicy(
                defaults.maintenance, user_input[CONF_MAINTENANCE_NPM]
            )
            journaled = host.id in controller.records
            if (
                defaults.maintenance or journaled
            ) and defaults.maintenance_npm != policy.maintenance_npm:
                errors["base"] = "maintenance_coupling_locked"
            else:
                return self.async_create_entry(
                    title="",
                    data=with_redirection_options(
                        options, host.id, policy, CONF_STREAM_SETTINGS
                    ),
                )
        return self.async_show_form(
            step_id="stream_settings",
            description_placeholders={"host": stream_name(host)},
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_MAINTENANCE_NPM, default=defaults.maintenance_npm
                    ): selector.BooleanSelector(),
                }
            ),
        )

    def _dead_hosts(self):
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if coordinator is None or not coordinator.last_update_success:
            return None
        return coordinator.data.dead_hosts

    async def async_step_select_dead_host(self, user_input=None):
        """Select a 404 host by its own stable resource ID."""
        hosts = self._dead_hosts()
        if not hosts:
            return self.async_abort(reason="no_current_dead_hosts")
        errors = {}
        if user_input is not None:
            selected = {str(host_id): host_id for host_id in hosts}.get(
                user_input["host_id"]
            )
            if selected is not None:
                self._dead_host_id = selected
                return await self.async_step_dead_host_settings()
            errors["base"] = "dead_host_unavailable"
        choices = [
            selector.SelectOptionDict(
                value=str(host.id), label=f"{dead_host_name(host)} (#{host.id})"
            )
            for host in sorted(
                hosts.values(),
                key=lambda item: (dead_host_name(item).casefold(), item.id),
            )
        ]
        return self.async_show_form(
            step_id="select_dead_host",
            data_schema=vol.Schema(
                {
                    vol.Required("host_id"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=choices, mode=selector.SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_dead_host_settings(self, user_input=None):
        """Saving options never writes to NPM; explicit switch controls coupling."""
        if self.config_entry.data.get(CONF_SERVER_PRODUCT) == NPMPLUS:
            return self.async_abort(reason="npmplus_local_maintenance")
        hosts = self._dead_hosts()
        if hosts is None or self._dead_host_id not in hosts:
            return self.async_abort(reason="no_current_dead_hosts")
        host = hosts[self._dead_host_id]
        coordinator = self.config_entry.runtime_data
        controller = coordinator.dead_host_maintenance
        options = self.config_entry.options
        defaults = RedirectionPolicy.from_options(
            options, host.id, CONF_DEAD_HOST_SETTINGS
        )
        errors = {}
        if user_input is not None:
            if coordinator.maintenance_busy:
                return self.async_abort(reason="maintenance_busy")
            policy = RedirectionPolicy(
                defaults.maintenance, user_input[CONF_MAINTENANCE_NPM]
            )
            journaled = host.id in controller.records
            if (
                defaults.maintenance or journaled
            ) and defaults.maintenance_npm != policy.maintenance_npm:
                errors["base"] = "maintenance_coupling_locked"
            else:
                return self.async_create_entry(
                    title="",
                    data=with_redirection_options(
                        options, host.id, policy, CONF_DEAD_HOST_SETTINGS
                    ),
                )
        return self.async_show_form(
            step_id="dead_host_settings",
            description_placeholders={"host": dead_host_name(host)},
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_MAINTENANCE_NPM, default=defaults.maintenance_npm
                    ): selector.BooleanSelector(),
                }
            ),
        )
