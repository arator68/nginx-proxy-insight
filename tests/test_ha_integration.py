"""Exercise native Home Assistant setup, registry, polling and config flow."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from aiohttp import DummyCookieJar
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    CONF_PASSWORD,
    CONF_URL,
    CONF_USERNAME,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Context
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import SelectSelector
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.nginx_proxy_insight import CONFIG_SCHEMA
from custom_components.nginx_proxy_insight.api import (
    AuthenticationFailed,
    ConnectionFailed,
    PermissionDenied,
    RenewalUnconfirmed,
    TwoFactorRequired,
)
from custom_components.nginx_proxy_insight.const import (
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
    DOMAIN,
)
from custom_components.nginx_proxy_insight.coordinator import temporary_api
from custom_components.nginx_proxy_insight.dead_host_probe import (
    DeadHostObservation,
    DeadHostTarget,
)
from custom_components.nginx_proxy_insight.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.nginx_proxy_insight.models import (
    NPMPLUS,
    AccountScope,
    Certificate,
    DeadHost,
    DeadHostControl,
    Health,
    InvalidResponse,
    ProxyHost,
    ProxyHostControl,
    RedirectionHost,
    RedirectionHostControl,
    Stream,
    StreamControl,
)
from custom_components.nginx_proxy_insight.monitoring import (
    CONF_DEAD_HOST_SETTINGS,
    CONF_FAILURE_COUNT,
    CONF_HOST_SETTINGS,
    CONF_MAINTENANCE,
    CONF_MAINTENANCE_NPM,
    CONF_REDIRECTION_SETTINGS,
    CONF_STREAM_SETTINGS,
)
from custom_components.nginx_proxy_insight.probe import (
    HostObservation,
    HttpResult,
    ProbeTarget,
)
from custom_components.nginx_proxy_insight.redirection_probe import (
    RedirectionObservation,
    RedirectionTarget,
)
from custom_components.nginx_proxy_insight.stream_probe import (
    StreamObservation,
    StreamTarget,
)

DATA = {
    CONF_URL: "https://npm.example.test:81",
    CONF_USERNAME: "reader@example.test",
    CONF_PASSWORD: "synthetic-password",
    CONF_ALLOW_HTTP: False,
    CONF_CERTIFICATES: True,
    CONF_AUTO_CLEANUP: False,
}


def host(resource_id=3, name="app.example.test", *, enabled=True, online=True):
    return ProxyHost.from_json(
        {
            "id": resource_id,
            "domain_names": [name],
            "forward_host": "upstream.example.test",
            "forward_port": 8080,
            "forward_scheme": "http",
            "enabled": enabled,
            "certificate_id": 5,
            "meta": {"nginx_online": online},
        }
    )


def certificate():
    return Certificate.from_json(
        {
            "id": 5,
            "nice_name": "Example certificate",
            "domain_names": ["app.example.test"],
            "provider": "letsencrypt",
            "expires_on": "2030-01-02T03:04:05.000Z",
            "meta": {"certificate_key": "do-not-export"},
        }
    )


@pytest.fixture
def api():
    """Return a controlled API with genuine model objects."""
    with patch(
        "custom_components.nginx_proxy_insight.coordinator.NpmApi",
        autospec=True,
    ) as api_mock:
        instance = api_mock.return_value
        instance.health = AsyncMock(return_value=Health("OK", True, "2.17.1"))
        instance.proxy_hosts = AsyncMock(return_value=(host(),))
        instance.redirection_hosts = AsyncMock(return_value=())
        instance.streams = AsyncMock(return_value=())
        instance.dead_hosts = AsyncMock(return_value=())
        instance.certificates = AsyncMock(return_value=(certificate(),))
        instance.account_scope = AsyncMock(return_value=AccountScope(1, True, True))
        yield instance


@pytest.fixture
def entry(hass):
    result = MockConfigEntry(
        domain=DOMAIN, title="NPM test", data=DATA, unique_id=DATA[CONF_URL]
    )
    result.add_to_hass(hass)
    return result


async def setup_entry(hass, entry):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


def entity_id(hass, entry, platform, suffix):
    value = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}:{suffix}"
    )
    assert value is not None, suffix
    return value


async def refresh(hass, entry):
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


@pytest.mark.asyncio
async def test_config_entry_only_schema(hass, caplog):
    """Allow unrelated YAML and report unsupported integration YAML."""
    config = {"homeassistant": {}}
    assert CONFIG_SCHEMA(config) == config
    assert "does not support YAML setup" not in caplog.text

    config[DOMAIN] = {CONF_URL: DATA[CONF_URL]}
    assert CONFIG_SCHEMA(config) == config
    assert f"The {DOMAIN} integration does not support YAML setup" in caplog.text


@pytest.mark.asyncio
async def test_native_config_flow(hass, api):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=DATA
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].state is ConfigEntryState.LOADED
    assert result["result"].unique_id == DATA[CONF_URL]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "translation"),
    (
        (AuthenticationFailed("synthetic"), "invalid_auth"),
        (TwoFactorRequired("synthetic"), "two_factor_required"),
        (PermissionDenied("synthetic"), "insufficient_permissions"),
        (ConnectionFailed("synthetic"), "cannot_connect"),
        (InvalidResponse("synthetic"), "invalid_response"),
    ),
)
async def test_config_flow_errors(hass, api, error, translation):
    api.proxy_hosts.side_effect = error
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}, data=DATA
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": translation}


@pytest.mark.asyncio
async def test_http_requires_explicit_consent(hass, api):
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": "user"},
        data={**DATA, CONF_URL: "http://npm.example.test:81"},
    )
    assert result["errors"] == {"base": "invalid_url"}
    api.health.assert_not_awaited()


@pytest.mark.asyncio
async def test_duplicate_origin_is_not_created(hass, entry, api):
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": "user"},
        data={**DATA, CONF_URL: DATA[CONF_URL] + "/"},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.asyncio
async def test_entities_device_identity_and_reload(hass, entry, api):
    await setup_entry(hass, entry)
    count = entity_id(hass, entry, "sensor", "instance:proxy_host_count")
    enabled = entity_id(hass, entry, "binary_sensor", "proxy_host:3:enabled")
    online = entity_id(hass, entry, "binary_sensor", "proxy_host:3:nginx_online")
    port = entity_id(hass, entry, "sensor", "proxy_host:3:forward_port")
    expiry = entity_id(hass, entry, "sensor", "certificate:5:expires_on")
    assert hass.states.get(count).state == "1"
    assert hass.states.get(enabled).state == "on"
    assert hass.states.get(online).state == "on"
    assert hass.states.get(port).state == "8080"
    assert datetime.fromisoformat(hass.states.get(expiry).state) == datetime(
        2030, 1, 2, 3, 4, 5, tzinfo=UTC
    )

    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier(
        (DOMAIN, f"{entry.entry_id}:proxy_host:3"), entry.entry_id
    )
    parent = registry.async_get_device_by_identifier(
        (DOMAIN, f"{entry.entry_id}:instance"), entry.entry_id
    )
    assert device.via_device_id == parent.id
    registry.async_update_device(device.id, name_by_user="My own label")
    api.proxy_hosts.return_value = (host(name="renamed.example.test"), host(9))
    await refresh(hass, entry)
    updated = registry.async_get(device.id)
    assert updated.name == "renamed.example.test"
    assert updated.name_by_user == "My own label"
    assert entity_id(hass, entry, "sensor", "proxy_host:3:forward_port") == port
    assert hass.states.get(count).state == "2"
    assert (
        hass.states.get(
            entity_id(hass, entry, "binary_sensor", "proxy_host:9:enabled")
        ).state
        == "on"
    )

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entity_id(hass, entry, "sensor", "proxy_host:3:forward_port") == port
    assert dr.async_get(hass).async_get(device.id).name_by_user == "My own label"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.asyncio
async def test_missing_and_failed_inventory_are_not_deleted(hass, entry, api):
    await setup_entry(hass, entry)
    enabled = entity_id(hass, entry, "binary_sensor", "proxy_host:3:enabled")
    count = entity_id(hass, entry, "sensor", "instance:proxy_host_count")
    api.proxy_hosts.side_effect = ConnectionFailed("synthetic")
    await refresh(hass, entry)
    assert hass.states.get(enabled).state == STATE_UNAVAILABLE
    assert hass.states.get(count).state == STATE_UNAVAILABLE
    assert er.async_get(hass).async_get(enabled) is not None

    api.proxy_hosts.side_effect = None
    api.proxy_hosts.return_value = ()
    await refresh(hass, entry)
    assert hass.states.get(count).state == "0"
    assert hass.states.get(enabled).state == STATE_UNAVAILABLE
    assert er.async_get(hass).async_get(enabled) is not None

    api.proxy_hosts.return_value = (host(enabled=False, online=None),)
    await refresh(hass, entry)
    assert hass.states.get(enabled).state == "off"
    online = entity_id(hass, entry, "binary_sensor", "proxy_host:3:nginx_online")
    assert hass.states.get(online).state == STATE_UNKNOWN


@pytest.mark.asyncio
async def test_nginx_online_count_requires_enabled_and_positive_status(
    hass, entry, api
):
    """The native sensor and card share an authoritative three-state count."""
    await setup_entry(hass, entry)
    count = entity_id(hass, entry, "sensor", "instance:nginx_online_count")
    overview = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
    raw = entity_id(hass, entry, "binary_sensor", "proxy_host:3:nginx_online")
    for enabled, online, total in (
        (True, True, 2),
        (True, False, 1),
        (True, None, None),
        (False, True, 1),
        (False, False, 1),
        (False, None, 1),
        (None, True, None),
        (None, False, 1),
        (None, None, None),
    ):
        api.proxy_hosts.return_value = (host(enabled=enabled, online=online), host(4))
        await refresh(hass, entry)
        assert hass.states.get(count).state == (
            STATE_UNKNOWN if total is None else str(total)
        )
        view = hass.states.get(overview).attributes["overview"]
        assert view["counts"]["nginx_online_count"] == total
        assert view["hosts"][0]["nginx_online"] is online
        assert (
            hass.states.get(raw).state
            == {
                True: STATE_ON,
                False: STATE_OFF,
                None: STATE_UNKNOWN,
            }[online]
        )


@pytest.mark.asyncio
async def test_certificate_failure_is_independent(hass, entry, api):
    await setup_entry(hass, entry)
    count = entity_id(hass, entry, "sensor", "instance:proxy_host_count")
    cert_count = entity_id(hass, entry, "sensor", "instance:certificate_count")
    expiry = entity_id(hass, entry, "sensor", "certificate:5:expires_on")
    api.certificates.side_effect = PermissionDenied("synthetic")
    await refresh(hass, entry)
    assert hass.states.get(count).state == "1"
    assert hass.states.get(cert_count).state == STATE_UNAVAILABLE
    assert hass.states.get(expiry).state == STATE_UNAVAILABLE
    assert er.async_get(hass).async_get(expiry) is not None
    api.certificates.side_effect = None
    await refresh(hass, entry)
    assert hass.states.get(cert_count).state == "1"


@pytest.mark.asyncio
async def test_certificate_monitoring_can_be_disabled(hass, api):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**DATA, CONF_CERTIFICATES: False},
        title="NPM test",
        unique_id=DATA[CONF_URL],
    )
    entry.add_to_hass(hass)
    await setup_entry(hass, entry)
    api.certificates.assert_not_awaited()
    assert (
        er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}:instance:certificate_count"
        )
        is None
    )


@pytest.mark.asyncio
async def test_diagnostics_do_not_export_secrets_or_domains(hass, entry, api):
    await setup_entry(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["visible_proxy_hosts"] == 1
    assert diagnostics["visible_certificates"] == 1
    assert "example.test" not in repr(diagnostics)
    assert "synthetic-password" not in repr(diagnostics)
    assert "do-not-export" not in repr(diagnostics)


@pytest.mark.asyncio
async def test_opt_in_confirmed_cleanup_and_reappearance(hass, api):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**DATA, CONF_AUTO_CLEANUP: True},
        title="Cleanup test",
        unique_id=DATA[CONF_URL],
    )
    entry.add_to_hass(hass)
    await setup_entry(hass, entry)
    enabled = entity_id(hass, entry, "binary_sensor", "proxy_host:3:enabled")
    cert = entity_id(hass, entry, "sensor", "certificate:5:expires_on")
    api.proxy_hosts.return_value = ()
    api.certificates.return_value = ()
    with patch("custom_components.nginx_proxy_insight.cleanup.monotonic") as clock:
        clock.return_value = 100
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is not None
        clock.return_value = 120
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is not None
        clock.return_value = 161
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is None
        assert er.async_get(hass).async_get(cert) is None
        assert (
            dr.async_get(hass).async_get_device_by_identifier(
                (DOMAIN, f"{entry.entry_id}:proxy_host:3"), entry.entry_id
            )
            is None
        )
        api.proxy_hosts.return_value = (host(),)
        api.certificates.return_value = (certificate(),)
        clock.return_value = 222
        await refresh(hass, entry)
        assert (
            hass.states.get(
                entity_id(hass, entry, "binary_sensor", "proxy_host:3:enabled")
            ).state
            == "on"
        )


@pytest.mark.asyncio
async def test_cleanup_restricted_account_and_failure_reset_evidence(hass, api):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**DATA, CONF_AUTO_CLEANUP: True},
        title="Cleanup test",
        unique_id=DATA[CONF_URL],
    )
    entry.add_to_hass(hass)
    await setup_entry(hass, entry)
    enabled = entity_id(hass, entry, "binary_sensor", "proxy_host:3:enabled")
    api.proxy_hosts.return_value = ()
    with patch("custom_components.nginx_proxy_insight.cleanup.monotonic") as clock:
        clock.return_value = 100
        await refresh(hass, entry)
        api.account_scope.return_value = AccountScope(1, False, False)
        clock.return_value = 161
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is not None
        api.account_scope.return_value = AccountScope(1, True, True)
        clock.return_value = 222
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is not None
        api.proxy_hosts.side_effect = InvalidResponse("invalid")
        clock.return_value = 283
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is not None
        api.proxy_hosts.side_effect = None
        clock.return_value = 344
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is not None
        # A change in the before/after permission proof also resets evidence.
        api.account_scope.side_effect = [
            AccountScope(1, True, True),
            AccountScope(1, False, False),
        ]
        clock.return_value = 405
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is not None
        api.account_scope.side_effect = None
        clock.return_value = 466
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is not None
        clock.return_value = 527
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is None


@pytest.mark.asyncio
async def test_unique_ids_isolated_between_servers(hass, entry, api):
    await setup_entry(hass, entry)
    second = MockConfigEntry(
        domain=DOMAIN,
        data={**DATA, CONF_URL: "https://other.example.test:81"},
        title="Other instance",
        unique_id="https://other.example.test:81",
    )
    second.add_to_hass(hass)
    await setup_entry(hass, second)
    assert entity_id(hass, entry, "sensor", "proxy_host:3:forward_port") != entity_id(
        hass, second, "sensor", "proxy_host:3:forward_port"
    )


@pytest.mark.asyncio
async def test_reconfigure_and_reauthentication_preserve_entry(hass, entry, api):
    await setup_entry(hass, entry)
    original = entity_id(hass, entry, "sensor", "proxy_host:3:forward_port")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={**DATA, CONF_URL: "https://other.example.test"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "different_server"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={**DATA, CONF_PASSWORD: "replacement-test"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert entry.data[CONF_PASSWORD] == "replacement-test"
    assert entity_id(hass, entry, "sensor", "proxy_host:3:forward_port") == original

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": "reauth", "entry_id": entry.entry_id},
        data=dict(entry.data),
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_USERNAME: "another@example.test", CONF_PASSWORD: "test-new"},
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert entry.data[CONF_USERNAME] == "another@example.test"
    assert entity_id(hass, entry, "sensor", "proxy_host:3:forward_port") == original


@pytest.mark.asyncio
async def test_cleanup_blocks_partial_records_and_unverified_versions(hass, api):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**DATA, CONF_AUTO_CLEANUP: True},
        title="Cleanup test",
        unique_id=DATA[CONF_URL],
    )
    entry.add_to_hass(hass)
    await setup_entry(hass, entry)
    enabled = entity_id(hass, entry, "binary_sensor", "proxy_host:3:enabled")
    with patch("custom_components.nginx_proxy_insight.cleanup.monotonic") as clock:
        api.proxy_hosts.return_value = (ProxyHost.from_json({"id": 9}),)
        clock.return_value = 100
        await refresh(hass, entry)
        clock.return_value = 161
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is not None
        api.proxy_hosts.return_value = ()
        api.health.return_value = Health("OK", True, "2.18.0")
        clock.return_value = 222
        await refresh(hass, entry)
        clock.return_value = 283
        await refresh(hass, entry)
        assert er.async_get(hass).async_get(enabled) is not None


@pytest.mark.asyncio
async def test_active_probes_opt_in_and_native_entities(hass, entry, api):
    await setup_entry(hass, entry)
    original = entity_id(hass, entry, "sensor", "proxy_host:3:forward_port")
    assert entry.runtime_data.probes is None
    assert (
        er.async_get(hass).async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            f"{entry.entry_id}:proxy_host:3:proxy_http_reachable",
        )
        is None
    )

    observed = host()
    observation = HostObservation(
        ProbeTarget.from_host(observed), HttpResult(True, 200, 12.5), True
    )
    with patch(
        "custom_components.nginx_proxy_insight.probe_coordinator.ProbeRunner.scan",
        new_callable=AsyncMock,
        return_value={3: observation},
    ) as scan:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.MENU
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"next_step_id": "global_settings"}
        )
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_ACTIVE_PROBES: True,
                CONF_PROBE_INTERVAL: 45,
                CONF_SLOW_RESPONSE_MS: 1500,
            },
        )
        await hass.async_block_till_done()
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.runtime_data.probes.update_interval.total_seconds() == 45
        assert entity_id(hass, entry, "sensor", "proxy_host:3:forward_port") == original
        proxy = entity_id(
            hass, entry, "binary_sensor", "proxy_host:3:proxy_http_reachable"
        )
        target = entity_id(
            hass, entry, "binary_sensor", "proxy_host:3:target_tcp_reachable"
        )
        status = entity_id(hass, entry, "sensor", "proxy_host:3:proxy_http_status")
        duration = entity_id(hass, entry, "sensor", "proxy_host:3:proxy_response_time")
        reachable = entity_id(hass, entry, "sensor", "instance:proxy_reachable_count")
        failed = entity_id(hass, entry, "sensor", "instance:proxy_unreachable_count")
        unverified = entity_id(hass, entry, "sensor", "instance:proxy_unverified_count")
        assert hass.states.get(proxy).state == "on"
        assert hass.states.get(target).state == "on"
        assert hass.states.get(status).state == "200"
        assert float(hass.states.get(duration).state) == 12.5
        assert hass.states.get(reachable).state == "1"
        assert hass.states.get(failed).state == "0"
        assert hass.states.get(unverified).state == "0"

        # Probe failures never fail the primary inventory or trigger an API read.
        scan.return_value = {
            3: HostObservation(
                ProbeTarget.from_host(observed), HttpResult(False, 502, 22.0), True
            )
        }
        api_calls = api.proxy_hosts.await_count
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert api.proxy_hosts.await_count == api_calls
        assert entry.runtime_data.last_update_success
        assert hass.states.get(proxy).state == "off"
        assert hass.states.get(target).state == "on"
        assert hass.states.get(status).state == "502"
        assert hass.states.get(failed).state == "1"

        # An inventory rename cannot expose old probe results for the new target.
        api.proxy_hosts.return_value = (host(name="new.example.test"), host(9))
        await refresh(hass, entry)
        assert hass.states.get(proxy).state == STATE_UNKNOWN
        assert hass.states.get(status).state == STATE_UNKNOWN
        assert hass.states.get(reachable).state == "0"
        assert hass.states.get(failed).state == "0"
        assert hass.states.get(unverified).state == "2"
        assert entity_id(
            hass, entry, "binary_sensor", "proxy_host:9:proxy_http_reachable"
        )

        # A failed API update does not display stale reachability as current.
        api.proxy_hosts.side_effect = ConnectionFailed("synthetic")
        await refresh(hass, entry)
        assert hass.states.get(proxy).state == STATE_UNAVAILABLE
        assert hass.states.get(reachable).state == STATE_UNAVAILABLE
        api.proxy_hosts.side_effect = None

        # Disabling probes via options keeps existing entities in the registry.
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"next_step_id": "global_settings"}
        )
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_ACTIVE_PROBES: False,
                CONF_PROBE_INTERVAL: 45,
                CONF_SLOW_RESPONSE_MS: 1500,
            },
        )
        await hass.async_block_till_done()
        assert entry.runtime_data.probes is None
        assert er.async_get(hass).async_get(proxy) is not None
        assert entity_id(hass, entry, "sensor", "proxy_host:3:forward_port") == original


@pytest.mark.asyncio
async def test_probe_ca_options_validation_and_removal(hass, entry, api):
    """Do not persist private keys or invalid input; preserve existing settings."""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from test_probe import generate_probe_certificates

    def material():
        with TemporaryDirectory() as directory:
            pem, _, key_path = generate_probe_certificates(Path(directory))
            return pem, key_path.read_text()

    await setup_entry(hass, entry)
    pem, invalid = await hass.async_add_executor_job(material)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"next_step_id": "tls_settings"}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={CONF_PROBE_CA_PEM: invalid}
    )
    assert result["errors"][CONF_PROBE_CA_PEM] == "invalid_probe_ca"
    assert CONF_PROBE_CA_PEM not in entry.options
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={CONF_PROBE_CA_PEM: pem}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_PROBE_CA_PEM] == pem.strip()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"next_step_id": "tls_settings"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={CONF_PROBE_CA_PEM: ""}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_PROBE_CA_PEM not in entry.options


@pytest.mark.asyncio
async def test_dashboard_live_inventory_and_recovery(hass, entry, api):
    """Use the same observed counts as native sensors throughout a real update."""
    hass.config_entries.async_update_entry(
        entry, options={CONF_ACTIVE_PROBES: True, CONF_PROBE_INTERVAL: 45}
    )
    observed = host()
    target = ProbeTarget.from_host(observed)
    with patch(
        "custom_components.nginx_proxy_insight.probe_coordinator.ProbeRunner.scan",
        new_callable=AsyncMock,
        return_value={3: HostObservation(target, HttpResult(True, 302, 12.5), True)},
    ) as scan:
        await setup_entry(hass, entry)
        overview_id = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
        state = hass.states.get(overview_id)
        assert state.state == "ready"
        assert state.attributes["nginx_proxy_insight_dashboard"] is True
        view = state.attributes["overview"]
        assert view["schema_version"] == 1
        assert view["counts"]["proxy_reachable_count"] == 1
        assert view["counts"]["proxy_unreachable_count"] == 0
        assert view["counts"]["certificate_count"] == 1
        assert view["hosts"][0]["http_status"] == 302
        assert view["hosts"][0]["probe_scheme"] == "https"
        assert view["hosts"][0]["certificate_name"] == "Example certificate"
        assert view["hosts"][0]["tcp_reachable"] is True
        assert view["certificates"][0]["expires_on"] == "2030-01-02T03:04:05+00:00"
        assert "synthetic-password" not in repr(view)
        assert "do-not-export" not in repr(view)
        api_calls = api.proxy_hosts.await_count

        scan.return_value = {
            3: HostObservation(target, HttpResult(False, 502, 5), False)
        }
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        view = hass.states.get(overview_id).attributes["overview"]
        assert view["counts"]["proxy_reachable_count"] == 0
        assert view["counts"]["proxy_unreachable_count"] == 1
        assert view["hosts"][0]["nginx_online"] is True
        assert view["hosts"][0]["http_status"] == 502
        assert api.proxy_hosts.await_count == api_calls

        scan.return_value = {
            3: HostObservation(
                target, HttpResult(False, tls_error="tls_untrusted_ca"), True
            )
        }
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        view = hass.states.get(overview_id).attributes["overview"]
        assert view["hosts"][0]["tls_error"] == "tls_untrusted_ca"
        assert view["hosts"][0]["failure_kind"] == "tls_untrusted_ca"
        assert view["hosts"][0]["http_status"] is None
        assert view["hosts"][0]["tcp_reachable"] is True

        scan.return_value = {
            3: HostObservation(target, HttpResult(True, 200, 19.4), True)
        }
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        view = hass.states.get(overview_id).attributes["overview"]
        assert view["counts"]["proxy_reachable_count"] == 1
        assert view["counts"]["proxy_unreachable_count"] == 0

        api.proxy_hosts.return_value = (host(name="renamed.example.test"),)
        api.certificates.side_effect = PermissionDenied("synthetic")
        await refresh(hass, entry)
        view = hass.states.get(overview_id).attributes["overview"]
        assert view["counts"]["proxy_unverified_count"] == 1
        assert view["hosts"][0]["http_status"] is None
        assert view["certificates"] is None
        assert view["counts"]["certificate_count"] is None

        api.proxy_hosts.side_effect = ConnectionFailed("synthetic")
        await refresh(hass, entry)
        state = hass.states.get(overview_id)
        assert state.state == STATE_UNAVAILABLE
        assert "overview" not in state.attributes


@pytest.mark.asyncio
async def test_dashboard_without_active_checks(hass, entry, api):
    """No disabled monitoring mode can be rendered as an observed zero."""
    await setup_entry(hass, entry)
    overview_id = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
    view = hass.states.get(overview_id).attributes["overview"]
    assert view["probes_enabled"] is False
    assert view["counts"]["proxy_host_count"] == 1
    assert view["counts"]["proxy_reachable_count"] is None
    assert view["counts"]["proxy_unreachable_count"] is None
    assert view["hosts"][0]["http_reachable"] is None


@pytest.mark.asyncio
async def test_history_native_sensors_api_gap_and_reload(hass, entry, api):
    """Persist observations across reload, not elapsed time with no probes."""
    hass.config_entries.async_update_entry(
        entry, options={CONF_ACTIVE_PROBES: True, CONF_PROBE_INTERVAL: 60}
    )
    target = ProbeTarget.from_host(host())
    ok = HostObservation(target, HttpResult(True, 200, 30.0), True)
    failed = HostObservation(target, HttpResult(False, 502, 10.0), False)
    start = 1_800_000_000
    with (
        patch(
            "custom_components.nginx_proxy_insight.probe_coordinator.ProbeRunner.scan",
            new_callable=AsyncMock,
            return_value={3: ok},
        ) as scan,
        patch(
            "custom_components.nginx_proxy_insight.history_store.time",
            return_value=start,
        ) as clock,
    ):
        await setup_entry(hass, entry)
        uptime = entity_id(hass, entry, "sensor", "proxy_host:3:availability_24h")
        downtime = entity_id(hass, entry, "sensor", "proxy_host:3:downtime_24h")
        count = entity_id(hass, entry, "sensor", "proxy_host:3:outages_24h")
        overview = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
        assert hass.states.get(uptime).state == STATE_UNKNOWN
        clock.return_value = start + 60
        scan.return_value = {3: failed}
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(count).state == "1"
        view = hass.states.get(overview).attributes["overview"]["hosts"][0]
        assert view["failure_kind"] == "http_error_and_tcp_failure"
        clock.return_value = start + 120
        scan.return_value = {3: ok}
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert float(hass.states.get(uptime).state) == 50
        assert float(hass.states.get(downtime).state) == 60

        # A failed API update interrupts continuity even without a probe round.
        api.proxy_hosts.side_effect = ConnectionFailed("synthetic")
        await refresh(hass, entry)
        assert hass.states.get(overview).state == STATE_UNAVAILABLE
        assert hass.states.get(overview).attributes["nginx_proxy_insight_dashboard"]
        api.proxy_hosts.side_effect = None
        clock.return_value = start + 150
        await refresh(hass, entry)
        assert (
            hass.states.get(overview).attributes["overview"]["hosts"][0]["http_status"]
            is None
        )
        clock.return_value = start + 180
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert float(hass.states.get(uptime).state) == 50
        assert hass.states.get(uptime).attributes["observed_seconds"] == 120

        clock.return_value = start + 190
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert (
            entity_id(hass, entry, "sensor", "proxy_host:3:availability_24h") == uptime
        )
        assert float(hass.states.get(uptime).state) == 50
        assert hass.states.get(uptime).attributes["observed_seconds"] == 120
        assert float(hass.states.get(downtime).state) == 60
        assert hass.states.get(count).state == "1"

        # No previous target history attaches to a new destination.
        api.proxy_hosts.return_value = (host(name="new.example.test"),)
        await refresh(hass, entry)
        assert hass.states.get(uptime).state == STATE_UNKNOWN
        renamed = ProbeTarget.from_host(api.proxy_hosts.return_value[0])
        scan.return_value = {
            3: HostObservation(renamed, HttpResult(True, 200, 5), True)
        }
        clock.return_value = start + 250
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(uptime).state == STATE_UNKNOWN
        view = hass.states.get(overview).attributes["overview"]["hosts"][0]
        assert view["statistics"]["periods"]["24h"]["checks"] == 1
        assert view["statistics"]["last_outage"] is None


@pytest.mark.asyncio
async def test_health_incidents_restart_and_inventory_loss(hass, entry, api):
    """Health stays meaningful while inventory is unavailable, with no fake recovery."""
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_ACTIVE_PROBES: True,
            CONF_PROBE_INTERVAL: 60,
            CONF_SLOW_RESPONSE_MS: 500,
        },
    )
    target = ProbeTarget.from_host(host())
    ok = HostObservation(target, HttpResult(True, 302, 20.0), True)
    failed = HostObservation(target, HttpResult(False, 502, 5.0), False)
    start = 1_800_000_000
    with (
        patch(
            "custom_components.nginx_proxy_insight.probe_coordinator.ProbeRunner.scan",
            new_callable=AsyncMock,
            return_value={3: ok},
        ) as scan,
        patch(
            "custom_components.nginx_proxy_insight.health_store.time",
            return_value=start,
        ) as clock,
    ):
        await setup_entry(hass, entry)
        health_id = entity_id(hass, entry, "sensor", "instance:network_health")
        overview_id = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
        assert hass.states.get(health_id).state == "healthy"
        assert (
            hass.states.get(health_id).attributes["nginx_proxy_insight_health"]
            == hass.states.get(overview_id).attributes["nginx_proxy_insight_instance"]
        )
        scan.return_value = {
            3: HostObservation(target, HttpResult(True, 200, 501.0), True)
        }
        clock.return_value = start + 60
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(health_id).state == "warning"
        assert hass.states.get(health_id).attributes["warning_hosts"] == 1
        scan.return_value = {3: failed}
        clock.return_value = start + 120
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(health_id).state == "problem"
        assert hass.states.get(health_id).attributes["problem_hosts"] == 1
        clock.return_value = start + 180
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        api.proxy_hosts.side_effect = ConnectionFailed("synthetic")
        clock.return_value = start + 210
        await refresh(hass, entry)
        state = hass.states.get(health_id)
        assert state.state == "inventory_unavailable"
        assert state.attributes["problem_hosts"] is None
        assert hass.states.get(overview_id).state == STATE_UNAVAILABLE
        active = state.attributes["health"]["active"]
        assert {item["kind"] for item in active} == {"api", "http", "tcp", "slow"}
        assert all(not item["confirmed"] for item in active if item["kind"] != "api")
        assert not state.attributes["health"]["recent"]
        api.proxy_hosts.side_effect = None
        clock.return_value = start + 270
        await refresh(hass, entry)
        assert hass.states.get(health_id).state == "unverified"
        scan.return_value = {3: failed}
        clock.return_value = start + 300
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(health_id).state == "problem"
        clock.return_value = start + 360
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entity_id(hass, entry, "sensor", "instance:network_health") == health_id
        active = hass.states.get(health_id).attributes["health"]["active"]
        assert next(item for item in active if item["kind"] == "http")["seconds"] == 60
        scan.return_value = {3: ok}
        clock.return_value = start + 420
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        state = hass.states.get(health_id)
        assert state.state == "healthy"
        assert state.attributes["health"]["active"] == []
        recent = state.attributes["health"]["recent"]
        assert next(item for item in recent if item["kind"] == "http")["seconds"] == 120
        assert all(item["outcome"] == "recovered" for item in recent)


@pytest.mark.asyncio
async def test_health_invalidated_probe_is_not_reused(hass, entry, api):
    """A disable/re-enable cycle needs a new measurement, even at the same target."""
    hass.config_entries.async_update_entry(entry, options={CONF_ACTIVE_PROBES: True})
    observed = host()
    target = ProbeTarget.from_host(observed)
    with patch(
        "custom_components.nginx_proxy_insight.probe_coordinator.ProbeRunner.scan",
        new_callable=AsyncMock,
        return_value={3: HostObservation(target, HttpResult(False, 502, 5), True)},
    ):
        await setup_entry(hass, entry)
        health_id = entity_id(hass, entry, "sensor", "instance:network_health")
        assert hass.states.get(health_id).state == "problem"
        api.proxy_hosts.return_value = (host(enabled=False),)
        await refresh(hass, entry)
        assert hass.states.get(health_id).state == "no_checks"
        api.proxy_hosts.return_value = (observed,)
        await refresh(hass, entry)
        state = hass.states.get(health_id)
        assert state.state == "unverified"
        assert not state.attributes["health"]["active"]
        assert state.attributes["health"]["recent"][0]["outcome"] == "monitoring_ended"


@pytest.mark.asyncio
async def test_per_host_options_maintenance_and_delayed_alarms(hass, entry, api):
    first, second = host(), host(4, "second.example.test")
    api.proxy_hosts.return_value = (first, second)
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_ACTIVE_PROBES: True,
            CONF_FAILURE_COUNT: 2,
            CONF_HOST_SETTINGS: {"3": {"host_monitoring": False}},
        },
    )

    def observed(resource, ok=True, latency=20):
        return HostObservation(
            ProbeTarget.from_host(resource),
            HttpResult(ok, 200 if ok else 502, latency),
            ok,
        )

    async def host_options(threshold=-1, failures=0):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.MENU
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"next_step_id": "select_host"}
        )
        assert result["step_id"] == "select_host"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"host_id": "3"}
        )
        assert result["step_id"] == "host_settings"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_SLOW_RESPONSE_MS: threshold,
                CONF_FAILURE_COUNT: failures,
            },
        )
        await hass.async_block_till_done()
        assert result["type"] is FlowResultType.CREATE_ENTRY

    with patch(
        "custom_components.nginx_proxy_insight.probe_coordinator.ProbeRunner.scan",
        new_callable=AsyncMock,
        return_value={3: observed(first), 4: observed(second)},
    ) as scan:
        await setup_entry(hass, entry)
        health = entity_id(hass, entry, "sensor", "proxy_host:3:host_health")
        problem = entity_id(hass, entry, "binary_sensor", "proxy_host:3:host_problem")
        warning = entity_id(hass, entry, "binary_sensor", "proxy_host:3:host_warning")
        raw = entity_id(
            hass, entry, "binary_sensor", "proxy_host:3:proxy_http_reachable"
        )
        central = entity_id(hass, entry, "sensor", "instance:network_health")
        assert set(scan.call_args.args[0]) == {3, 4}
        assert hass.states.get(health).state == "healthy"
        assert hass.states.get(problem).state == "off"
        assert hass.states.get(warning).state == "off"

        switch_id = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
        assert hass.states.get(switch_id).state == STATE_OFF
        await set_maintenance(hass, switch_id, True)
        await host_options(threshold=50, failures=3)
        assert hass.states.get(switch_id).state == STATE_ON
        assert set(scan.call_args.args[0]) == {4}
        assert hass.states.get(health).state == "maintenance"
        assert hass.states.get(problem).state == STATE_UNKNOWN
        assert hass.states.get(raw).state == STATE_UNKNOWN
        assert hass.states.get(central).attributes["maintenance_hosts"] == 1
        assert entry.options[CONF_HOST_SETTINGS]["3"][CONF_FAILURE_COUNT] == 3
        assert "host_monitoring" not in entry.options[CONF_HOST_SETTINGS]["3"]

        # Global settings do not discard per-host overrides.
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"next_step_id": "global_settings"}
        )
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_ACTIVE_PROBES: True,
                CONF_PROBE_INTERVAL: 45,
                CONF_SLOW_RESPONSE_MS: 1000,
                CONF_FAILURE_COUNT: 2,
            },
        )
        await hass.async_block_till_done()
        assert entry.options[CONF_HOST_SETTINGS]["3"][CONF_MAINTENANCE]
        assert set(scan.call_args.args[0]) == {4}

        # Resume only through the switch, then wait for a fresh observation.
        await set_maintenance(hass, switch_id, False)
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(switch_id).state == STATE_OFF
        assert set(scan.call_args.args[0]) == {3, 4}
        assert hass.states.get(health).state == "healthy"
        scan.return_value = {3: observed(first, False), 4: observed(second)}
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(raw).state == "off"
        assert hass.states.get(problem).state == STATE_UNKNOWN
        assert hass.states.get(health).state == "unverified"
        await refresh(hass, entry)
        assert hass.states.get(problem).state == STATE_UNKNOWN
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(problem).state == STATE_UNKNOWN
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(problem).state == "on"
        assert hass.states.get(warning).state == "on"
        assert hass.states.get(central).state == "problem"

        await set_maintenance(hass, switch_id, True)
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert set(scan.call_args.args[0]) == {4}
        assert hass.states.get(health).state == "maintenance"
        assert hass.states.get(problem).state == STATE_UNKNOWN
        assert hass.states.get(central).attributes["maintenance_hosts"] == 1
        assert all(
            item["outcome"] == "monitoring_ended"
            for item in hass.states.get(central).attributes["health"]["recent"]
        )
        assert entity_id(hass, entry, "sensor", "proxy_host:3:host_health") == health
        await host_options()
        assert entry.options[CONF_HOST_SETTINGS]["3"][CONF_MAINTENANCE]
        await set_maintenance(hass, switch_id, False)
        await entry.runtime_data.probes.async_refresh()
        await hass.async_block_till_done()
        assert "3" not in entry.options[CONF_HOST_SETTINGS]
        assert set(scan.call_args.args[0]) == {3, 4}
        assert hass.states.get(problem).state == STATE_UNKNOWN
        api.set_proxy_enabled.assert_not_awaited()


async def set_maintenance(hass, switch_id, enabled):
    """Use the same native switch service as dashboards and automations."""
    await hass.services.async_call(
        "switch",
        "turn_on" if enabled else "turn_off",
        {"entity_id": switch_id},
        blocking=True,
    )


@pytest.mark.asyncio
async def test_maintenance_switch_no_reload_or_other_host_gap(hass, entry, api):
    """Keep local settings, observations and incident history in sync immediately."""
    first, second = host(), host(4, "second.example.test")
    api.proxy_hosts.return_value = (first, second)
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_ACTIVE_PROBES: True,
            CONF_HOST_SETTINGS: {
                "3": {CONF_FAILURE_COUNT: 3, CONF_SLOW_RESPONSE_MS: 500},
                "4": {CONF_FAILURE_COUNT: 1},
            },
        },
    )
    failed = HostObservation(
        ProbeTarget.from_host(first), HttpResult(False, 502, 5), False
    )
    ok = HostObservation(ProbeTarget.from_host(second), HttpResult(True, 200, 30), True)
    start = 1_800_000_000
    with (
        patch(
            "custom_components.nginx_proxy_insight.probe_coordinator.ProbeRunner.scan",
            new_callable=AsyncMock,
            return_value={3: failed, 4: ok},
        ) as scan,
        patch(
            "custom_components.nginx_proxy_insight.history_store.time",
            return_value=start,
        ) as clock,
    ):
        await setup_entry(hass, entry)
        switch_id = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
        other_switch = entity_id(hass, entry, "switch", "proxy_host:4:maintenance")
        health = entity_id(hass, entry, "sensor", "proxy_host:3:host_health")
        other_health = entity_id(hass, entry, "sensor", "proxy_host:4:host_health")
        raw = entity_id(
            hass, entry, "binary_sensor", "proxy_host:3:proxy_http_reachable"
        )
        other_raw = entity_id(
            hass, entry, "binary_sensor", "proxy_host:4:proxy_http_reachable"
        )
        problem = entity_id(hass, entry, "binary_sensor", "proxy_host:3:host_problem")
        central = entity_id(hass, entry, "sensor", "instance:network_health")
        overview = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
        coordinator = entry.runtime_data
        probes = coordinator.probes
        clock.return_value = start + 60
        await probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(problem).state == STATE_UNKNOWN
        first_before = probes.history.view(first)
        generation = probes.sample_generation
        api_calls = api.proxy_hosts.await_count
        probe_calls = scan.await_count

        await set_maintenance(hass, switch_id, True)
        await hass.async_block_till_done()
        assert entry.runtime_data is coordinator
        assert api.proxy_hosts.await_count == api_calls
        api.set_proxy_enabled.assert_not_awaited()
        api.proxy_host_control.assert_not_awaited()
        assert scan.await_count == probe_calls
        assert probes.sample_generation == generation
        assert hass.states.get(switch_id).state == STATE_ON
        assert hass.states.get(other_switch).state == STATE_OFF
        assert hass.states.get(health).state == "maintenance"
        assert hass.states.get(other_health).state == "healthy"
        assert hass.states.get(raw).state == STATE_UNKNOWN
        assert hass.states.get(other_raw).state == STATE_ON
        assert hass.states.get(central).attributes["maintenance_hosts"] == 1
        view = hass.states.get(overview).attributes["overview"]["hosts"][0]
        assert view["monitoring_mode"] == "maintenance"
        assert view["response_ms"] is None
        assert view["statistics"] == first_before
        assert entry.options[CONF_HOST_SETTINGS]["3"][CONF_FAILURE_COUNT] == 3
        assert entry.options[CONF_HOST_SETTINGS]["3"][CONF_SLOW_RESPONSE_MS] == 500
        assert entry.options[CONF_HOST_SETTINGS]["4"] == {CONF_FAILURE_COUNT: 1}

        # The options flow retains overrides but cannot control the pause.
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"next_step_id": "select_host"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"host_id": "3"}
        )
        defaults = result["data_schema"]({})
        assert CONF_MAINTENANCE not in defaults
        assert defaults[CONF_FAILURE_COUNT] == 3

        clock.return_value = start + 120
        await probes.async_refresh()
        await hass.async_block_till_done()
        assert set(scan.call_args.args[0]) == {4}
        assert probes.history.view(first)["periods"] == first_before["periods"]
        assert probes.history.view(second)["periods"]["24h"]["observed_seconds"] == 120

        await set_maintenance(hass, switch_id, False)
        await hass.async_block_till_done()
        assert hass.states.get(health).state == "unverified"
        assert hass.states.get(raw).state == STATE_UNKNOWN
        assert hass.states.get(other_raw).state == STATE_ON
        clock.return_value = start + 180
        await probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(raw).state == STATE_OFF
        assert hass.states.get(problem).state == STATE_UNKNOWN
        assert probes.history.view(first)["periods"]["24h"]["observed_seconds"] == 60
        assert probes.history.view(second)["periods"]["24h"]["observed_seconds"] == 180

        await set_maintenance(hass, switch_id, True)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entity_id(hass, entry, "switch", "proxy_host:3:maintenance") == switch_id
        assert hass.states.get(switch_id).state == STATE_ON
        assert hass.states.get(health).state == "maintenance"
        assert set(scan.call_args.args[0]) == {4}


@pytest.mark.asyncio
async def test_maintenance_switch_discards_inflight_result(hass, entry, api):
    """Even a quick pause/resume cannot accept a result from before the pause."""
    first, second = host(), host(4, "second.example.test")
    api.proxy_hosts.return_value = (first, second)
    hass.config_entries.async_update_entry(entry, options={CONF_ACTIVE_PROBES: True})
    ok = {
        item.id: HostObservation(
            ProbeTarget.from_host(item), HttpResult(True, 200, 30), True
        )
        for item in (first, second)
    }
    started = asyncio.Event()
    release = asyncio.Event()

    async def delayed_scan(hosts):
        started.set()
        await release.wait()
        return ok

    with patch(
        "custom_components.nginx_proxy_insight.probe_coordinator.ProbeRunner.scan",
        new_callable=AsyncMock,
        return_value=ok,
    ) as scan:
        await setup_entry(hass, entry)
        switch_id = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
        health = entity_id(hass, entry, "sensor", "proxy_host:3:host_health")
        other_health = entity_id(hass, entry, "sensor", "proxy_host:4:host_health")
        probes = entry.runtime_data.probes
        scan.side_effect = delayed_scan
        task = asyncio.create_task(probes.async_refresh())
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            await set_maintenance(hass, switch_id, True)
            await set_maintenance(hass, switch_id, False)
            assert hass.states.get(health).state == "unverified"
        finally:
            release.set()
            await task
        await hass.async_block_till_done()
        assert set(probes.data) == {4}
        assert hass.states.get(health).state == "unverified"
        assert hass.states.get(other_health).state == "healthy"
        scan.side_effect = None
        await probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(health).state == "healthy"


@pytest.mark.asyncio
async def test_maintenance_switch_without_probes_and_new_host(hass, entry, api):
    """Keep one switch per resource even when active checks are disabled."""
    await setup_entry(hass, entry)
    switch_id = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
    health = entity_id(hass, entry, "sensor", "proxy_host:3:host_health")
    assert hass.states.get(switch_id).state == STATE_OFF
    coordinator = entry.runtime_data
    await set_maintenance(hass, switch_id, True)
    await hass.async_block_till_done()
    assert entry.runtime_data is coordinator
    assert hass.states.get(health).state == "maintenance"
    assert hass.states.get(switch_id).state == STATE_ON

    api.proxy_hosts.return_value = (host(name="renamed.example.test"), host(4))
    await refresh(hass, entry)
    assert entity_id(hass, entry, "switch", "proxy_host:3:maintenance") == switch_id
    new_id = entity_id(hass, entry, "switch", "proxy_host:4:maintenance")
    assert hass.states.get(new_id).state == STATE_OFF
    assert hass.states.get(switch_id).state == STATE_ON
    await set_maintenance(hass, switch_id, False)
    await hass.async_block_till_done()
    assert "3" not in entry.options[CONF_HOST_SETTINGS]
    assert hass.states.get(health).state == "monitoring_disabled"
    assert hass.states.get(switch_id).state == STATE_OFF
    api.proxy_hosts.return_value = (host(4),)
    await refresh(hass, entry)
    assert hass.states.get(switch_id).state == STATE_UNAVAILABLE


def coupled_npm(hass, entry, api, *, enabled=True):
    """Emulate actual server-side activation, independent of HA state."""
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_HOST_SETTINGS: {"3": {CONF_MAINTENANCE_NPM: True}},
        },
    )
    state = {"enabled": enabled, "revision": 0}

    def inventory():
        # Real NPM 2.17.1 can retain meta.nginx_online=true even when disabled.
        return host(enabled=state["enabled"], online=True)

    async def read(host_id):
        assert host_id == 3
        return ProxyHostControl(
            inventory(), "a" * 64, f"2026-01-01T00:00:{state['revision']:02d}"
        )

    async def write(host_id, enabled):
        assert host_id == 3
        state["enabled"] = enabled
        state["revision"] += 1
        api.proxy_hosts.return_value = (inventory(),)

    api.proxy_hosts.return_value = (inventory(),)
    api.proxy_host_control.side_effect = read
    api.set_proxy_enabled.side_effect = write
    return state, write


@pytest.mark.asyncio
async def test_coupled_maintenance_real_sensor_and_reload(hass, entry, api):
    state, _ = coupled_npm(hass, entry, api)
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
    enabled = entity_id(hass, entry, "binary_sensor", "proxy_host:3:enabled")
    health = entity_id(hass, entry, "sensor", "proxy_host:3:host_health")
    overall = entity_id(hass, entry, "sensor", "instance:network_health")
    count = entity_id(hass, entry, "sensor", "instance:nginx_online_count")
    overview = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
    assert hass.states.get(count).state == "1"
    api.set_proxy_enabled.assert_not_awaited()
    await set_maintenance(hass, switch, True)
    await hass.async_block_till_done()
    assert state["enabled"] is False
    assert hass.states.get(enabled).state == STATE_OFF
    assert hass.states.get(switch).state == STATE_ON
    assert hass.states.get(health).state == "maintenance"
    assert hass.states.get(overall).attributes["maintenance_hosts"] == 1
    assert hass.states.get(overall).attributes["disabled_hosts"] == 0
    assert hass.states.get(count).state == "0"
    view = hass.states.get(overview).attributes["overview"]
    assert view["counts"]["nginx_online_count"] == 0
    assert view["hosts"][0]["nginx_online"] is True
    api.set_proxy_enabled.assert_awaited_once_with(3, False)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == STATE_ON
    assert hass.states.get(enabled).state == STATE_OFF
    api.set_proxy_enabled.assert_awaited_once_with(3, False)
    await set_maintenance(hass, switch, False)
    await hass.async_block_till_done()
    assert state["enabled"] is True
    assert hass.states.get(enabled).state == STATE_ON
    assert hass.states.get(switch).state == STATE_OFF
    assert hass.states.get(count).state == "1"
    view = hass.states.get(overview).attributes["overview"]
    assert view["counts"]["nginx_online_count"] == 1
    assert api.set_proxy_enabled.await_count == 2
    api.set_proxy_enabled.assert_awaited_with(3, True)


@pytest.mark.asyncio
async def test_coupled_maintenance_keeps_preexisting_disabled(hass, entry, api):
    state, _ = coupled_npm(hass, entry, api, enabled=False)
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
    await set_maintenance(hass, switch, True)
    await set_maintenance(hass, switch, False)
    assert state["enabled"] is False
    api.set_proxy_enabled.assert_not_awaited()


@pytest.mark.asyncio
async def test_coupled_maintenance_restore_failure_remains_paused(hass, entry, api):
    state, write = coupled_npm(hass, entry, api)
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
    enabled = entity_id(hass, entry, "binary_sensor", "proxy_host:3:enabled")
    await set_maintenance(hass, switch, True)
    await hass.async_block_till_done()
    api.set_proxy_enabled.side_effect = PermissionDenied("Denied")
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, False)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == STATE_ON
    assert hass.states.get(enabled).state == STATE_OFF
    assert state["enabled"] is False
    api.set_proxy_enabled.side_effect = write
    await set_maintenance(hass, switch, False)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == STATE_OFF
    assert hass.states.get(enabled).state == STATE_ON


@pytest.mark.asyncio
async def test_coupled_maintenance_ambiguous_disable_no_auto_enable(hass, entry, api):
    state, write = coupled_npm(hass, entry, api)

    async def ambiguous(host_id, enabled):
        await write(host_id, enabled)
        raise ConnectionFailed("Response lost")

    api.set_proxy_enabled.side_effect = ambiguous
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
    enabled = entity_id(hass, entry, "binary_sensor", "proxy_host:3:enabled")
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, True)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == STATE_ON
    assert hass.states.get(enabled).state == STATE_OFF
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, False)
    api.set_proxy_enabled.assert_awaited_once_with(3, False)
    await write(3, True)  # Manually verified external restoration.
    await set_maintenance(hass, switch, False)
    await hass.async_block_till_done()
    assert state["enabled"] is True
    assert hass.states.get(switch).state == STATE_OFF
    api.set_proxy_enabled.assert_awaited_once_with(3, False)


@pytest.mark.asyncio
async def test_coupled_maintenance_external_revision_and_version_guard(
    hass, entry, api
):
    state, _ = coupled_npm(hass, entry, api)
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
    api.health.return_value = Health("OK", True, "2.18.0")
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, True)
    api.set_proxy_enabled.assert_not_awaited()
    api.health.return_value = Health("OK", True, "2.17.1")
    await set_maintenance(hass, switch, True)
    state["revision"] += 1
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, False)
    api.set_proxy_enabled.assert_awaited_once_with(3, False)
    assert entry.runtime_data.monitoring.host(3).maintenance


@pytest.mark.asyncio
async def test_redirection_devices_inventory_and_permission_isolation(hass, entry, api):
    redirect = RedirectionHost.from_json(
        {
            "id": 3,
            "domain_names": ["redirect.example.test"],
            "forward_domain_name": "target.example.test",
            "forward_http_code": 301,
            "forward_scheme": "https",
            "preserve_path": True,
            "certificate_id": 0,
            "enabled": True,
            "meta": {"nginx_online": True},
        }
    )
    api.redirection_hosts.return_value = (redirect,)
    await setup_entry(hass, entry)
    central = entity_id(hass, entry, "sensor", "instance:redirection_host_count")
    proxy = entity_id(hass, entry, "sensor", "proxy_host:3:primary_domain")
    domain = entity_id(hass, entry, "sensor", "redirection_host:3:primary_domain")
    target = entity_id(hass, entry, "sensor", "redirection_host:3:forward_domain_name")
    assert proxy != domain
    assert hass.states.get(central).state == "1"
    assert hass.states.get(target).state == "target.example.test"
    assert entry.runtime_data.redirection_probes is None
    registry = dr.async_get(hass)
    assert (
        registry.async_get_device_by_identifier(
            (DOMAIN, f"{entry.entry_id}:redirection_host:3"), entry.entry_id
        ).id
        != registry.async_get_device_by_identifier(
            (DOMAIN, f"{entry.entry_id}:proxy_host:3"), entry.entry_id
        ).id
    )
    api.redirection_hosts.side_effect = PermissionDenied("synthetic")
    await refresh(hass, entry)
    assert hass.states.get(central).state == STATE_UNAVAILABLE
    assert hass.states.get(target).state == STATE_UNAVAILABLE
    assert hass.states.get(proxy).state == "app.example.test"
    assert entry.runtime_data.last_update_success
    api.redirection_hosts.side_effect = None
    api.redirection_hosts.return_value = ()
    await refresh(hass, entry)
    assert hass.states.get(central).state == "0"
    assert hass.states.get(target).state == STATE_UNAVAILABLE
    assert er.async_get(hass).async_get(target) is not None
    api.redirection_hosts.return_value = (redirect,)
    await refresh(hass, entry)
    assert hass.states.get(target).state == "target.example.test"
    assert (
        entity_id(hass, entry, "sensor", "redirection_host:3:primary_domain") == domain
    )


@pytest.mark.asyncio
async def test_redirection_independent_active_observations(hass, entry, api):
    redirect = RedirectionHost.from_json(
        {
            "id": 3,
            "domain_names": ["redirect.example.test"],
            "forward_domain_name": "destination.example.test",
            "forward_http_code": 301,
            "forward_scheme": "http",
            "preserve_path": True,
            "certificate_id": 0,
            "enabled": True,
            "meta": {"nginx_online": True},
        }
    )
    api.redirection_hosts.return_value = (redirect,)
    target = RedirectionTarget.from_host(redirect)
    observation = RedirectionObservation(target, True, 301, 12.3)
    hass.config_entries.async_update_entry(
        entry, options={CONF_REDIRECTION_PROBES: True}
    )
    with patch(
        "custom_components.nginx_proxy_insight.redirection_coordinator.RedirectionRunner.scan",
        new_callable=AsyncMock,
        return_value={3: observation},
    ) as scan:
        await setup_entry(hass, entry)
        assert entry.runtime_data.probes is None
        probe = entry.runtime_data.redirection_probes
        result = entity_id(
            hass, entry, "binary_sensor", "redirection_host:3:redirection_matches"
        )
        status = entity_id(
            hass, entry, "sensor", "redirection_host:3:redirection_http_status"
        )
        count = entity_id(hass, entry, "sensor", "instance:redirection_match_count")
        overview = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
        assert hass.states.get(result).state == STATE_ON
        assert hass.states.get(status).state == "301"
        assert hass.states.get(count).state == "1"
        view = hass.states.get(overview).attributes["overview"]
        assert view["redirections"]["counts"]["redirection_match_count"] == 1
        assert view["counts"]["proxy_reachable_count"] is None
        scan.return_value = {3: RedirectionObservation(target, False, 302, 2.0)}
        await probe.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(result).state == STATE_OFF
        assert hass.states.get(count).state == "0"
        api.redirection_hosts.return_value = ()
        await refresh(hass, entry)
        api.redirection_hosts.return_value = (redirect,)
        await refresh(hass, entry)
        assert hass.states.get(result).state == STATE_UNKNOWN
        assert hass.states.get(status).state == STATE_UNKNOWN
        assert hass.states.get(count).state == "0"
        api.redirection_hosts.side_effect = PermissionDenied("synthetic")
        await refresh(hass, entry)
        assert hass.states.get(result).state == STATE_UNAVAILABLE
        assert entry.runtime_data.last_update_success


def redirection(host_id=3, *, enabled=True, domain="redirect.example.test"):
    return RedirectionHost.from_json(
        {
            "id": host_id,
            "domain_names": [domain],
            "forward_domain_name": "target.example.test",
            "forward_http_code": 301,
            "forward_scheme": "http",
            "preserve_path": True,
            "certificate_id": 0,
            "enabled": enabled,
            "meta": {"nginx_online": True},
        }
    )


@pytest.mark.asyncio
async def test_redirection_local_maintenance_isolated_and_inflight(hass, entry, api):
    first, second = redirection(), redirection(4, domain="second.example.test")
    api.redirection_hosts.return_value = (first, second)
    hass.config_entries.async_update_entry(
        entry, options={CONF_REDIRECTION_PROBES: True}
    )
    results = {
        item.id: RedirectionObservation(
            RedirectionTarget.from_host(item), True, 301, 10.1
        )
        for item in (first, second)
    }
    started, release = asyncio.Event(), asyncio.Event()

    async def normal_scan(targets):
        return {key: results[key] for key in targets}

    async def delayed_scan(targets):
        started.set()
        await release.wait()
        return await normal_scan(targets)

    with patch(
        "custom_components.nginx_proxy_insight.redirection_coordinator.RedirectionRunner.scan",
        new_callable=AsyncMock,
        side_effect=normal_scan,
    ) as scan:
        await setup_entry(hass, entry)
        switch = entity_id(hass, entry, "switch", "redirection_host:3:maintenance")
        proxy_switch = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
        other = entity_id(
            hass, entry, "binary_sensor", "redirection_host:4:redirection_matches"
        )
        raw = entity_id(
            hass, entry, "binary_sensor", "redirection_host:3:redirection_matches"
        )
        count = entity_id(
            hass, entry, "sensor", "instance:redirection_maintenance_count"
        )
        overview = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
        coordinator = entry.runtime_data
        probes = coordinator.redirection_probes
        scan.side_effect = delayed_scan
        task = asyncio.create_task(probes.async_refresh())
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            await set_maintenance(hass, switch, True)
            assert hass.states.get(switch).state == STATE_ON
            assert hass.states.get(proxy_switch).state == STATE_OFF
            assert hass.states.get(raw).state == STATE_UNKNOWN
            assert hass.states.get(other).state == STATE_ON
            assert hass.states.get(count).state == "1"
            view = hass.states.get(overview).attributes["overview"]["redirections"]
            assert view["hosts"][0]["maintenance"]
            assert view["counts"]["redirection_unverified_count"] == 0
            assert view["counts"]["redirection_enabled_count"] == 2
            await set_maintenance(hass, switch, False)
            assert hass.states.get(raw).state == STATE_UNKNOWN
        finally:
            release.set()
            await task
        await hass.async_block_till_done()
        assert set(probes.data) == {4}
        assert hass.states.get(other).state == STATE_ON
        scan.side_effect = normal_scan
        await probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(raw).state == STATE_ON
        await set_maintenance(hass, switch, True)
        assert entry.runtime_data is coordinator
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(switch).state == STATE_ON
        assert set(scan.call_args.args[0]) == {4}
        api.set_redirection_enabled.assert_not_awaited()
        api.redirection_host_control.assert_not_awaited()
        api.set_proxy_enabled.assert_not_awaited()


@pytest.mark.asyncio
async def test_redirection_maintenance_options_no_probes(hass, entry, api):
    api.redirection_hosts.return_value = (redirection(),)
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "redirection_host:3:maintenance")
    count = entity_id(hass, entry, "sensor", "instance:redirection_maintenance_count")
    await set_maintenance(hass, switch, True)
    assert hass.states.get(count).state == "1"
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"next_step_id": "select_redirection_host"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"host_id": "3"}
    )
    assert result["step_id"] == "redirection_host_settings"
    defaults = result["data_schema"]({})
    assert CONF_MAINTENANCE not in defaults
    assert defaults[CONF_MAINTENANCE_NPM] is False
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={CONF_MAINTENANCE_NPM: True},
    )
    assert result["errors"]["base"] == "maintenance_coupling_locked"
    await set_maintenance(hass, switch, False)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={CONF_MAINTENANCE_NPM: True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_REDIRECTION_SETTINGS]["3"][CONF_MAINTENANCE_NPM] is True
    assert CONF_HOST_SETTINGS not in entry.options
    api.set_redirection_enabled.assert_not_awaited()


def coupled_redirection(hass, entry, api, *, enabled=True):
    hass.config_entries.async_update_entry(
        entry, options={CONF_REDIRECTION_SETTINGS: {"3": {CONF_MAINTENANCE_NPM: True}}}
    )
    state = {"enabled": enabled, "revision": 0}

    def inventory():
        return redirection(enabled=state["enabled"])

    async def read(host_id):
        assert host_id == 3
        return RedirectionHostControl(
            inventory(), "b" * 64, f"2026-01-01T00:00:{state['revision']:02d}"
        )

    async def write(host_id, enabled):
        assert host_id == 3
        state["enabled"] = enabled
        state["revision"] += 1
        api.redirection_hosts.return_value = (inventory(),)

    api.redirection_hosts.return_value = (inventory(),)
    api.redirection_host_control.side_effect = read
    api.set_redirection_enabled.side_effect = write
    return state, write


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_coupled_redirection_restores_only_owned_activation(
    hass, entry, api, enabled
):
    state, _ = coupled_redirection(hass, entry, api, enabled=enabled)
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "redirection_host:3:maintenance")
    proxy = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
    raw = entity_id(hass, entry, "binary_sensor", "redirection_host:3:enabled")
    count = entity_id(hass, entry, "sensor", "instance:redirection_online_count")
    await set_maintenance(hass, switch, True)
    assert hass.states.get(switch).state == STATE_ON
    assert hass.states.get(proxy).state == STATE_OFF
    assert hass.states.get(raw).state == STATE_OFF
    assert hass.states.get(count).state == "0"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == STATE_ON
    assert api.set_redirection_enabled.await_count == int(enabled)
    await set_maintenance(hass, switch, False)
    assert state["enabled"] is enabled
    assert hass.states.get(raw).state == (STATE_ON if enabled else STATE_OFF)
    assert hass.states.get(switch).state == STATE_OFF
    assert api.set_redirection_enabled.await_count == 2 * int(enabled)
    api.set_proxy_enabled.assert_not_awaited()


@pytest.mark.asyncio
async def test_coupled_redirection_ambiguous_disable_and_revision_guard(
    hass, entry, api
):
    state, write = coupled_redirection(hass, entry, api)
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "redirection_host:3:maintenance")
    api.health.return_value = Health("OK", True, "2.18.0")
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, True)
    api.set_redirection_enabled.assert_not_awaited()
    api.health.return_value = Health("OK", True, "2.17.1")

    async def ambiguous(host_id, enabled):
        await write(host_id, enabled)
        raise ConnectionFailed("Response lost")

    api.set_redirection_enabled.side_effect = ambiguous
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, True)
    assert hass.states.get(switch).state == STATE_ON
    assert state["enabled"] is False
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, False)
    api.set_redirection_enabled.assert_awaited_once_with(3, False)
    # Manual verified restoration is not repeated by HA.
    await write(3, True)
    await set_maintenance(hass, switch, False)
    assert hass.states.get(switch).state == STATE_OFF
    api.set_redirection_enabled.side_effect = write
    await set_maintenance(hass, switch, True)
    state["revision"] += 1
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, False)
    assert hass.states.get(switch).state == STATE_ON
    assert api.set_redirection_enabled.await_count == 2
    api.set_proxy_enabled.assert_not_awaited()


@pytest.mark.asyncio
async def test_redirection_history_statistics_gaps_and_reload(hass, entry, api):
    """Correctness, not target reachability; isolate same-ID proxy history."""
    redirect = redirection()
    api.redirection_hosts.return_value = (redirect,)
    target = RedirectionTarget.from_host(redirect)
    ok = RedirectionObservation(target, True, 301, 12.0)
    wrong = RedirectionObservation(target, False, 302, 6.0)
    failed = RedirectionObservation(target, False)
    proxy_ok = HostObservation(
        ProbeTarget.from_host(host()), HttpResult(True, 200, 30.0), True
    )
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_ACTIVE_PROBES: True,
            CONF_REDIRECTION_PROBES: True,
            CONF_PROBE_INTERVAL: 60,
        },
    )
    start = 1_800_000_000
    with (
        patch(
            "custom_components.nginx_proxy_insight.probe_coordinator.ProbeRunner.scan",
            new_callable=AsyncMock,
            return_value={3: proxy_ok},
        ),
        patch(
            "custom_components.nginx_proxy_insight.redirection_coordinator.RedirectionRunner.scan",
            new_callable=AsyncMock,
            return_value={3: ok},
        ) as scan,
        patch(
            "custom_components.nginx_proxy_insight.history_store.time",
            return_value=start,
        ) as clock,
    ):
        await setup_entry(hass, entry)
        probes = entry.runtime_data.redirection_probes
        uptime = entity_id(hass, entry, "sensor", "redirection_host:3:availability_24h")
        downtime = entity_id(hass, entry, "sensor", "redirection_host:3:downtime_24h")
        count = entity_id(hass, entry, "sensor", "redirection_host:3:outages_24h")
        last = entity_id(hass, entry, "sensor", "redirection_host:3:last_outage")
        switch = entity_id(hass, entry, "switch", "redirection_host:3:maintenance")
        overview = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
        proxy_uptime = entity_id(hass, entry, "sensor", "proxy_host:3:availability_24h")
        assert uptime != proxy_uptime
        assert hass.states.get(uptime).state == STATE_UNKNOWN

        async def sample(offset, results):
            clock.return_value = start + offset
            scan.return_value = results
            await entry.runtime_data.redirection_probes.async_refresh()
            await hass.async_block_till_done()

        await sample(60, {3: wrong})
        await sample(120, {3: failed})
        await sample(180, {3: ok})
        assert float(hass.states.get(uptime).state) == 33.33
        assert float(hass.states.get(downtime).state) == 120
        assert hass.states.get(count).state == "1"
        assert hass.states.get(last).state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)
        for period in ("7d", "30d"):
            sensor = entity_id(
                hass, entry, "sensor", f"redirection_host:3:availability_{period}"
            )
            assert float(hass.states.get(sensor).state) == 33.33
        view = hass.states.get(overview).attributes["overview"]
        stats = view["redirections"]["hosts"][0]["statistics"]
        assert stats["periods"]["24h"]["checks"] == 4
        assert stats["latency"][-1]["response_ms"] == 10.0
        assert stats["latency"][-1]["failed_checks"] == 2
        assert stats["last_outage_seconds"] == 120
        assert view["hosts"][0]["statistics"]["periods"]["24h"]["checks"] == 1

        # A local pause breaks continuity even when no scheduled round runs.
        clock.return_value = start + 190
        await set_maintenance(hass, switch, True)
        await set_maintenance(hass, switch, False)
        await sample(240, {3: ok})
        assert hass.states.get(uptime).attributes["observed_seconds"] == 180
        # A missed result and temporary loss of the optional inventory are gaps.
        await sample(300, {})
        await sample(360, {3: ok})
        api.redirection_hosts.side_effect = PermissionDenied("synthetic")
        await refresh(hass, entry)
        assert hass.states.get(uptime).state == STATE_UNAVAILABLE
        api.redirection_hosts.side_effect = None
        await refresh(hass, entry)
        await sample(420, {3: ok})
        assert hass.states.get(uptime).attributes["observed_seconds"] == 180

        # Reload persists aggregates and does not bridge the unobserved time.
        clock.return_value = start + 450
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert (
            entity_id(hass, entry, "sensor", "redirection_host:3:availability_24h")
            == uptime
        )
        assert hass.states.get(uptime).attributes["observed_seconds"] == 180
        assert float(hass.states.get(downtime).state) == 120
        assert hass.states.get(count).state == "1"
        assert hass.states.get(proxy_uptime).state == STATE_UNKNOWN

        # Same numeric ID with a changed expected code starts a new series.
        changed = replace(redirect, forward_http_code=302)
        api.redirection_hosts.return_value = (changed,)
        await refresh(hass, entry)
        assert hass.states.get(uptime).state == STATE_UNKNOWN
        await sample(
            510,
            {
                3: RedirectionObservation(
                    RedirectionTarget.from_host(changed), True, 302, 7.0
                )
            },
        )
        stats = hass.states.get(overview).attributes["overview"]["redirections"][
            "hosts"
        ][0]["statistics"]
        assert stats["periods"]["24h"]["checks"] == 1
        assert stats["periods"]["24h"]["observed_seconds"] == 0
        assert stats["last_outage"] is None
        assert hass.states.get(count).state == "0"
        assert probes is not entry.runtime_data.redirection_probes
        api.set_redirection_enabled.assert_not_awaited()


def stream(host_id=3, *, enabled=True, tcp=True, udp=False):
    return Stream.from_json(
        {
            "id": host_id,
            "enabled": enabled,
            "incoming_port": 12000 + host_id,
            "forwarding_host": "upstream.example.test",
            "forwarding_port": 8080,
            "tcp_forwarding": tcp,
            "udp_forwarding": udp,
            "certificate_id": 0,
            "meta": {"nginx_online": True},
        }
    )


@pytest.mark.asyncio
async def test_stream_inventory_independent_tcp_history_and_maintenance(
    hass, entry, api
):
    tcp, udp = stream(), stream(4, tcp=False, udp=True)
    api.streams.return_value = (tcp, udp)
    target = StreamTarget.from_host(tcp, "listener.example.test")
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_STREAM_PROBES: True,
            CONF_STREAM_PROBE_HOST: "listener.example.test",
            CONF_PROBE_INTERVAL: 60,
        },
    )
    ok = StreamObservation(target, True, 12.0, False)
    start = 1_800_000_000
    with (
        patch(
            "custom_components.nginx_proxy_insight.stream_coordinator.StreamRunner.scan",
            new_callable=AsyncMock,
            return_value={3: ok},
        ) as scan,
        patch(
            "custom_components.nginx_proxy_insight.history_store.time",
            return_value=start,
        ) as clock,
    ):
        await setup_entry(hass, entry)
        probes = entry.runtime_data.stream_probes
        assert set(scan.call_args.args[0]) == {3}
        incoming = entity_id(hass, entry, "sensor", "stream:3:stream_incoming_port")
        count = entity_id(hass, entry, "sensor", "instance:stream_count")
        reachable = entity_id(
            hass, entry, "binary_sensor", "stream:3:stream_tcp_reachable"
        )
        target_tcp = entity_id(
            hass, entry, "binary_sensor", "stream:3:stream_target_tcp_reachable"
        )
        udp_tcp = entity_id(
            hass, entry, "binary_sensor", "stream:4:stream_tcp_reachable"
        )
        uptime = entity_id(hass, entry, "sensor", "stream:3:availability_24h")
        downtime = entity_id(hass, entry, "sensor", "stream:3:downtime_24h")
        switch = entity_id(hass, entry, "switch", "stream:3:maintenance")
        proxy_switch = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
        overview = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
        assert hass.states.get(incoming).state == "12003"
        assert hass.states.get(count).state == "2"
        assert hass.states.get(reachable).state == STATE_ON
        assert hass.states.get(target_tcp).state == STATE_OFF
        assert hass.states.get(udp_tcp).state == STATE_UNKNOWN
        assert hass.states.get(uptime).state == STATE_UNKNOWN
        clock.return_value = start + 60
        scan.return_value = {3: StreamObservation(target, False, None, True)}
        await probes.async_refresh()
        clock.return_value = start + 120
        scan.return_value = {3: ok}
        await probes.async_refresh()
        await hass.async_block_till_done()
        assert float(hass.states.get(uptime).state) == 50
        assert float(hass.states.get(downtime).state) == 60
        await set_maintenance(hass, switch, True)
        assert hass.states.get(proxy_switch).state == STATE_OFF
        assert hass.states.get(reachable).state == STATE_UNKNOWN
        await set_maintenance(hass, switch, False)
        clock.return_value = start + 180
        await probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(uptime).attributes["observed_seconds"] == 120
        view = hass.states.get(overview).attributes["overview"]["streams"]
        assert view["counts"]["stream_unverified_count"] == 1
        assert view["hosts"][1]["statistics"] is None
        api.streams.side_effect = PermissionDenied("synthetic")
        await refresh(hass, entry)
        assert hass.states.get(count).state == STATE_UNAVAILABLE
        assert entry.runtime_data.last_update_success
        api.streams.side_effect = None
        await refresh(hass, entry)
        clock.return_value = start + 240
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(uptime).attributes["observed_seconds"] == 120
        api.set_stream_enabled.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_stream_coupled_maintenance_ownership(hass, entry, api, enabled):
    state = {"enabled": enabled, "revision": 0}

    def inventory():
        return stream(enabled=state["enabled"])

    async def read(_id):
        return StreamControl(inventory(), "a" * 64, f"rev-{state['revision']}")

    async def write(_id, active):
        state["enabled"] = active
        state["revision"] += 1
        api.streams.return_value = (inventory(),)

    api.streams.return_value = (inventory(),)
    api.stream_control.side_effect = read
    api.set_stream_enabled.side_effect = write
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_STREAM_SETTINGS: {"3": {CONF_MAINTENANCE_NPM: True}},
        },
    )
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "stream:3:maintenance")
    raw = entity_id(hass, entry, "binary_sensor", "stream:3:enabled")
    await set_maintenance(hass, switch, True)
    assert hass.states.get(raw).state == STATE_OFF
    assert api.set_stream_enabled.await_count == int(enabled)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == STATE_ON
    await set_maintenance(hass, switch, False)
    assert state["enabled"] is enabled
    assert api.set_stream_enabled.await_count == 2 * int(enabled)
    api.set_proxy_enabled.assert_not_awaited()
    api.set_redirection_enabled.assert_not_awaited()


def dead_host(host_id=3, *, enabled=True, domain="404.example.test"):
    return DeadHost.from_json(
        {
            "id": host_id,
            "domain_names": [domain],
            "ssl_forced": False,
            "certificate_id": 0,
            "enabled": enabled,
            "meta": {"nginx_online": True},
        }
    )


@pytest.mark.asyncio
async def test_dead_host_local_maintenance_isolated_and_inflight(hass, entry, api):
    first, second = dead_host(), dead_host(4, domain="second.example.test")
    api.dead_hosts.return_value = (first, second)
    hass.config_entries.async_update_entry(entry, options={CONF_DEAD_HOST_PROBES: True})
    results = {
        item.id: DeadHostObservation(DeadHostTarget.from_host(item), True, 404, 10.1)
        for item in (first, second)
    }
    started, release = asyncio.Event(), asyncio.Event()

    async def normal_scan(targets):
        return {key: results[key] for key in targets}

    async def delayed_scan(targets):
        started.set()
        await release.wait()
        return await normal_scan(targets)

    with patch(
        "custom_components.nginx_proxy_insight.dead_host_coordinator.DeadHostRunner.scan",
        new_callable=AsyncMock,
        side_effect=normal_scan,
    ) as scan:
        await setup_entry(hass, entry)
        switch = entity_id(hass, entry, "switch", "dead_host:3:maintenance")
        proxy_switch = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
        other = entity_id(hass, entry, "binary_sensor", "dead_host:4:dead_host_matches")
        raw = entity_id(hass, entry, "binary_sensor", "dead_host:3:dead_host_matches")
        count = entity_id(hass, entry, "sensor", "instance:dead_host_maintenance_count")
        overview = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
        coordinator = entry.runtime_data
        probes = coordinator.dead_host_probes
        scan.side_effect = delayed_scan
        task = asyncio.create_task(probes.async_refresh())
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            await set_maintenance(hass, switch, True)
            assert hass.states.get(switch).state == STATE_ON
            assert hass.states.get(proxy_switch).state == STATE_OFF
            assert hass.states.get(raw).state == STATE_UNKNOWN
            assert hass.states.get(other).state == STATE_ON
            assert hass.states.get(count).state == "1"
            view = hass.states.get(overview).attributes["overview"]["dead_hosts"]
            assert view["hosts"][0]["maintenance"]
            assert view["counts"]["dead_host_unverified_count"] == 0
            assert view["counts"]["dead_host_enabled_count"] == 2
            await set_maintenance(hass, switch, False)
            assert hass.states.get(raw).state == STATE_UNKNOWN
        finally:
            release.set()
            await task
        await hass.async_block_till_done()
        assert set(probes.data) == {4}
        assert hass.states.get(other).state == STATE_ON
        scan.side_effect = normal_scan
        await probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(raw).state == STATE_ON
        await set_maintenance(hass, switch, True)
        assert entry.runtime_data is coordinator
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(switch).state == STATE_ON
        assert set(scan.call_args.args[0]) == {4}
        api.set_dead_host_enabled.assert_not_awaited()
        api.dead_host_control.assert_not_awaited()
        api.set_proxy_enabled.assert_not_awaited()


@pytest.mark.asyncio
async def test_dead_host_maintenance_options_no_probes(hass, entry, api):
    api.dead_hosts.return_value = (dead_host(),)
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "dead_host:3:maintenance")
    count = entity_id(hass, entry, "sensor", "instance:dead_host_maintenance_count")
    await set_maintenance(hass, switch, True)
    assert hass.states.get(count).state == "1"
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"next_step_id": "select_dead_host"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"host_id": "3"}
    )
    assert result["step_id"] == "dead_host_settings"
    defaults = result["data_schema"]({})
    assert CONF_MAINTENANCE not in defaults
    assert defaults[CONF_MAINTENANCE_NPM] is False
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={CONF_MAINTENANCE_NPM: True},
    )
    assert result["errors"]["base"] == "maintenance_coupling_locked"
    await set_maintenance(hass, switch, False)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={CONF_MAINTENANCE_NPM: True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_DEAD_HOST_SETTINGS]["3"][CONF_MAINTENANCE_NPM] is True
    assert CONF_HOST_SETTINGS not in entry.options
    api.set_dead_host_enabled.assert_not_awaited()


def coupled_dead_host(hass, entry, api, *, enabled=True):
    hass.config_entries.async_update_entry(
        entry, options={CONF_DEAD_HOST_SETTINGS: {"3": {CONF_MAINTENANCE_NPM: True}}}
    )
    state = {"enabled": enabled, "revision": 0}

    def inventory():
        return dead_host(enabled=state["enabled"])

    async def read(host_id):
        assert host_id == 3
        return DeadHostControl(
            inventory(), "b" * 64, f"2026-01-01T00:00:{state['revision']:02d}"
        )

    async def write(host_id, enabled):
        assert host_id == 3
        state["enabled"] = enabled
        state["revision"] += 1
        api.dead_hosts.return_value = (inventory(),)

    api.dead_hosts.return_value = (inventory(),)
    api.dead_host_control.side_effect = read
    api.set_dead_host_enabled.side_effect = write
    return state, write


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_coupled_dead_host_restores_only_owned_activation(
    hass, entry, api, enabled
):
    state, _ = coupled_dead_host(hass, entry, api, enabled=enabled)
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "dead_host:3:maintenance")
    proxy = entity_id(hass, entry, "switch", "proxy_host:3:maintenance")
    raw = entity_id(hass, entry, "binary_sensor", "dead_host:3:enabled")
    count = entity_id(hass, entry, "sensor", "instance:dead_host_online_count")
    await set_maintenance(hass, switch, True)
    assert hass.states.get(switch).state == STATE_ON
    assert hass.states.get(proxy).state == STATE_OFF
    assert hass.states.get(raw).state == STATE_OFF
    assert hass.states.get(count).state == "0"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == STATE_ON
    assert api.set_dead_host_enabled.await_count == int(enabled)
    await set_maintenance(hass, switch, False)
    assert state["enabled"] is enabled
    assert hass.states.get(raw).state == (STATE_ON if enabled else STATE_OFF)
    assert hass.states.get(switch).state == STATE_OFF
    assert api.set_dead_host_enabled.await_count == 2 * int(enabled)
    api.set_proxy_enabled.assert_not_awaited()


@pytest.mark.asyncio
async def test_coupled_dead_host_ambiguous_disable_and_revision_guard(hass, entry, api):
    state, write = coupled_dead_host(hass, entry, api)
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", "dead_host:3:maintenance")
    api.health.return_value = Health("OK", True, "2.18.0")
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, True)
    api.set_dead_host_enabled.assert_not_awaited()
    api.health.return_value = Health("OK", True, "2.17.1")

    async def ambiguous(host_id, enabled):
        await write(host_id, enabled)
        raise ConnectionFailed("Response lost")

    api.set_dead_host_enabled.side_effect = ambiguous
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, True)
    assert hass.states.get(switch).state == STATE_ON
    assert state["enabled"] is False
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, False)
    api.set_dead_host_enabled.assert_awaited_once_with(3, False)
    # Manual verified restoration is not repeated by HA.
    await write(3, True)
    await set_maintenance(hass, switch, False)
    assert hass.states.get(switch).state == STATE_OFF
    api.set_dead_host_enabled.side_effect = write
    await set_maintenance(hass, switch, True)
    state["revision"] += 1
    with pytest.raises(HomeAssistantError):
        await set_maintenance(hass, switch, False)
    assert hass.states.get(switch).state == STATE_ON
    assert api.set_dead_host_enabled.await_count == 2
    api.set_proxy_enabled.assert_not_awaited()


@pytest.mark.asyncio
async def test_dead_host_history_statistics_gaps_and_reload(hass, entry, api):
    """Correctness, not target reachability; isolate same-ID proxy history."""
    redirect = dead_host()
    api.dead_hosts.return_value = (redirect,)
    target = DeadHostTarget.from_host(redirect)
    ok = DeadHostObservation(target, True, 404, 12.0)
    wrong = DeadHostObservation(target, False, 302, 6.0)
    failed = DeadHostObservation(target, False)
    proxy_ok = HostObservation(
        ProbeTarget.from_host(host()), HttpResult(True, 200, 30.0), True
    )
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_ACTIVE_PROBES: True,
            CONF_DEAD_HOST_PROBES: True,
            CONF_PROBE_INTERVAL: 60,
        },
    )
    start = 1_800_000_000
    with (
        patch(
            "custom_components.nginx_proxy_insight.probe_coordinator.ProbeRunner.scan",
            new_callable=AsyncMock,
            return_value={3: proxy_ok},
        ),
        patch(
            "custom_components.nginx_proxy_insight.dead_host_coordinator.DeadHostRunner.scan",
            new_callable=AsyncMock,
            return_value={3: ok},
        ) as scan,
        patch(
            "custom_components.nginx_proxy_insight.history_store.time",
            return_value=start,
        ) as clock,
    ):
        await setup_entry(hass, entry)
        probes = entry.runtime_data.dead_host_probes
        uptime = entity_id(hass, entry, "sensor", "dead_host:3:availability_24h")
        downtime = entity_id(hass, entry, "sensor", "dead_host:3:downtime_24h")
        count = entity_id(hass, entry, "sensor", "dead_host:3:outages_24h")
        last = entity_id(hass, entry, "sensor", "dead_host:3:last_outage")
        switch = entity_id(hass, entry, "switch", "dead_host:3:maintenance")
        overview = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
        proxy_uptime = entity_id(hass, entry, "sensor", "proxy_host:3:availability_24h")
        assert uptime != proxy_uptime
        assert hass.states.get(uptime).state == STATE_UNKNOWN

        async def sample(offset, results):
            clock.return_value = start + offset
            scan.return_value = results
            await entry.runtime_data.dead_host_probes.async_refresh()
            await hass.async_block_till_done()

        await sample(60, {3: wrong})
        await sample(120, {3: failed})
        await sample(180, {3: ok})
        assert float(hass.states.get(uptime).state) == 33.33
        assert float(hass.states.get(downtime).state) == 120
        assert hass.states.get(count).state == "1"
        assert hass.states.get(last).state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)
        for period in ("7d", "30d"):
            sensor = entity_id(
                hass, entry, "sensor", f"dead_host:3:availability_{period}"
            )
            assert float(hass.states.get(sensor).state) == 33.33
        view = hass.states.get(overview).attributes["overview"]
        stats = view["dead_hosts"]["hosts"][0]["statistics"]
        assert stats["periods"]["24h"]["checks"] == 4
        assert stats["latency"][-1]["response_ms"] == 10.0
        assert stats["latency"][-1]["failed_checks"] == 2
        assert stats["last_outage_seconds"] == 120
        assert view["hosts"][0]["statistics"]["periods"]["24h"]["checks"] == 1

        # A local pause breaks continuity even when no scheduled round runs.
        clock.return_value = start + 190
        await set_maintenance(hass, switch, True)
        await set_maintenance(hass, switch, False)
        await sample(240, {3: ok})
        assert hass.states.get(uptime).attributes["observed_seconds"] == 180
        # A missed result and temporary loss of the optional inventory are gaps.
        await sample(300, {})
        await sample(360, {3: ok})
        api.dead_hosts.side_effect = PermissionDenied("synthetic")
        await refresh(hass, entry)
        assert hass.states.get(uptime).state == STATE_UNAVAILABLE
        api.dead_hosts.side_effect = None
        await refresh(hass, entry)
        await sample(420, {3: ok})
        assert hass.states.get(uptime).attributes["observed_seconds"] == 180

        # Reload persists aggregates and does not bridge the unobserved time.
        clock.return_value = start + 450
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert (
            entity_id(hass, entry, "sensor", "dead_host:3:availability_24h") == uptime
        )
        assert hass.states.get(uptime).attributes["observed_seconds"] == 180
        assert float(hass.states.get(downtime).state) == 120
        assert hass.states.get(count).state == "1"
        assert hass.states.get(proxy_uptime).state == STATE_UNKNOWN

        # Same numeric ID with a changed domain starts a new series.
        changed = replace(redirect, domain_names=("changed.example.test",))
        api.dead_hosts.return_value = (changed,)
        await refresh(hass, entry)
        assert hass.states.get(uptime).state == STATE_UNKNOWN
        await sample(
            510,
            {3: DeadHostObservation(DeadHostTarget.from_host(changed), True, 404, 7.0)},
        )
        stats = hass.states.get(overview).attributes["overview"]["dead_hosts"]["hosts"][
            0
        ]["statistics"]
        assert stats["periods"]["24h"]["checks"] == 1
        assert stats["periods"]["24h"]["observed_seconds"] == 0
        assert stats["last_outage"] is None
        assert hass.states.get(count).state == "0"
        assert probes is not entry.runtime_data.dead_host_probes
        api.set_dead_host_enabled.assert_not_awaited()


@pytest.mark.asyncio
async def test_dead_host_optional_inventory_and_stable_entities(hass, entry, api):
    api.dead_hosts.return_value = (dead_host(),)
    await setup_entry(hass, entry)
    count = entity_id(hass, entry, "sensor", "instance:dead_host_count")
    domain = entity_id(hass, entry, "sensor", "dead_host:3:primary_domain")
    expected = entity_id(hass, entry, "sensor", "dead_host:3:dead_host_expected_status")
    assert hass.states.get(count).state == "1"
    assert hass.states.get(expected).state == "404"
    assert entry.runtime_data.dead_host_probes is None
    api.dead_hosts.side_effect = PermissionDenied("synthetic")
    await refresh(hass, entry)
    assert hass.states.get(count).state == STATE_UNAVAILABLE
    assert hass.states.get(domain).state == STATE_UNAVAILABLE
    assert entry.runtime_data.last_update_success
    api.dead_hosts.side_effect = None
    api.dead_hosts.return_value = ()
    await refresh(hass, entry)
    assert hass.states.get(count).state == "0"
    assert hass.states.get(domain).state == STATE_UNAVAILABLE
    api.dead_hosts.return_value = (dead_host(domain="new-404.example.test"),)
    await refresh(hass, entry)
    assert hass.states.get(count).state == "1"
    assert entity_id(hass, entry, "sensor", "dead_host:3:primary_domain") == domain
    assert hass.states.get(domain).state == "new-404.example.test"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("resource", "select_step", "settings_key"),
    [
        ("proxy_host", "select_host", CONF_HOST_SETTINGS),
        ("redirection_host", "select_redirection_host", CONF_REDIRECTION_SETTINGS),
        ("stream", "select_stream", CONF_STREAM_SETTINGS),
        ("dead_host", "select_dead_host", CONF_DEAD_HOST_SETTINGS),
    ],
)
async def test_device_switch_exclusively_owns_maintenance_state(
    hass, entry, api, resource, select_step, settings_key
):
    """Options must not overwrite live switch changes or send NPM writes."""
    api.redirection_hosts.return_value = (redirection(),)
    api.streams.return_value = (stream(),)
    api.dead_hosts.return_value = (dead_host(),)
    await setup_entry(hass, entry)
    switch = entity_id(hass, entry, "switch", f"{resource}:3:maintenance")
    assert hass.states.get(switch).state == STATE_OFF

    async def open_settings():
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"next_step_id": select_step}
        )
        return await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"host_id": "3"}
        )

    form = await open_settings()
    defaults = form["data_schema"]({})
    expected = {CONF_MAINTENANCE_NPM}
    if resource == "proxy_host":
        expected |= {CONF_SLOW_RESPONSE_MS, CONF_FAILURE_COUNT}
    assert set(defaults) == expected
    assert defaults[CONF_MAINTENANCE_NPM] is False

    # Toggle after opening the settings: submitting that older form must
    # preserve the current stored state, not the state when it was opened.
    await set_maintenance(hass, switch, True)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], user_input=defaults
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == STATE_ON
    assert entry.options[settings_key]["3"][CONF_MAINTENANCE] is True

    form = await open_settings()
    requested = {**form["data_schema"]({}), CONF_MAINTENANCE_NPM: True}
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], user_input=requested
    )
    assert result["errors"]["base"] == "maintenance_coupling_locked"
    assert hass.states.get(switch).state == STATE_ON

    # Stop via the actual device switch. Saving the still-open form is
    # now allowed and must not re-enter maintenance or activate NPM.
    await set_maintenance(hass, switch, False)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], user_input=requested
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == STATE_OFF
    assert entry.options[settings_key]["3"][CONF_MAINTENANCE] is False
    assert entry.options[settings_key]["3"][CONF_MAINTENANCE_NPM] is True
    api.set_proxy_enabled.assert_not_awaited()
    api.set_redirection_enabled.assert_not_awaited()
    api.set_stream_enabled.assert_not_awaited()
    api.set_dead_host_enabled.assert_not_awaited()


@pytest.mark.asyncio
async def test_npmplus_config_and_local_maintenance(hass, api):
    api.health.return_value = Health(
        "OK", True, "2026-12-19-r1-2587d0b-2.15.1", NPMPLUS, True
    )
    api.redirection_hosts.return_value = (redirection(),)
    api.streams.return_value = (stream(),)
    api.dead_hosts.return_value = (dead_host(),)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}, data=DATA
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_SERVER_PRODUCT] == NPMPLUS
    assert entry.title.startswith("NPMplus (")
    assert entry.runtime_data.data.health.product_name == "NPMplus"

    for resource, select_step in (
        ("proxy_host", "select_host"),
        ("redirection_host", "select_redirection_host"),
        ("stream", "select_stream"),
        ("dead_host", "select_dead_host"),
    ):
        switch = entity_id(hass, entry, "switch", f"{resource}:3:maintenance")
        await set_maintenance(hass, switch, True)
        await hass.async_block_till_done()
        assert hass.states.get(switch).state == STATE_ON
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"next_step_id": select_step}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"host_id": "3"}
        )
        if resource == "proxy_host":
            defaults = result["data_schema"]({})
            assert set(defaults) == {CONF_SLOW_RESPONSE_MS, CONF_FAILURE_COUNT}
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], user_input=defaults
            )
            assert result["type"] is FlowResultType.CREATE_ENTRY
        else:
            assert result["type"] is FlowResultType.ABORT
            assert result["reason"] == "npmplus_local_maintenance"
        await hass.async_block_till_done()
        await set_maintenance(hass, switch, False)
        await hass.async_block_till_done()
        assert hass.states.get(switch).state == STATE_OFF

    api.set_proxy_enabled.assert_not_awaited()
    api.set_redirection_enabled.assert_not_awaited()
    api.set_stream_enabled.assert_not_awaited()
    api.set_dead_host_enabled.assert_not_awaited()
    api.account_scope.assert_not_awaited()


@pytest.mark.asyncio
async def test_npmplus_rejects_automatic_cleanup(hass, api):
    api.health.return_value = Health(
        "OK", True, "2026-12-19-r1-2587d0b-2.15.1", NPMPLUS, True
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}, data={**DATA, CONF_AUTO_CLEANUP: True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "npmplus_cleanup_unsupported"}


@pytest.mark.asyncio
async def test_temporary_api_isolated_cookie_session(hass):
    """Use HA's real connector but never its shared cookie jar."""
    with temporary_api(hass, DATA) as client:
        session = client._session
        assert isinstance(session.cookie_jar, DummyCookieJar)
        assert not session.closed
    assert session.closed


@pytest.mark.asyncio
async def test_central_health_all_resource_types(hass, entry, api):
    """The central sensor and native alarms react to independent probe updates."""
    redirect, tcp, dead = redirection(), stream(), dead_host()
    api.redirection_hosts.return_value = (redirect,)
    api.streams.return_value = (tcp,)
    api.dead_hosts.return_value = (dead,)
    proxies = tuple(host(i, name=f"host-{i}.example.test") for i in range(3, 8))
    api.proxy_hosts.return_value = proxies
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_ACTIVE_PROBES: True,
            CONF_REDIRECTION_PROBES: True,
            CONF_STREAM_PROBES: True,
            CONF_DEAD_HOST_PROBES: True,
            CONF_STREAM_PROBE_HOST: "listener.example.test",
        },
    )
    target = StreamTarget.from_host(tcp, "listener.example.test")
    with (
        patch(
            "custom_components.nginx_proxy_insight.probe_coordinator.ProbeRunner.scan",
            new_callable=AsyncMock,
            return_value={
                item.id: HostObservation(
                    ProbeTarget.from_host(item), HttpResult(True, 200, 15), True
                )
                for item in proxies
            },
        ),
        patch(
            "custom_components.nginx_proxy_insight.redirection_coordinator."
            "RedirectionRunner.scan",
            new_callable=AsyncMock,
            return_value={
                3: RedirectionObservation(
                    RedirectionTarget.from_host(redirect), True, 301, 8
                )
            },
        ),
        patch(
            "custom_components.nginx_proxy_insight.stream_coordinator."
            "StreamRunner.scan",
            new_callable=AsyncMock,
            return_value={3: StreamObservation(target, False, None, True)},
        ) as stream_scan,
        patch(
            "custom_components.nginx_proxy_insight.dead_host_coordinator."
            "DeadHostRunner.scan",
            new_callable=AsyncMock,
            return_value={
                3: DeadHostObservation(DeadHostTarget.from_host(dead), True, 404, 5)
            },
        ),
    ):
        await setup_entry(hass, entry)
        central = entity_id(hass, entry, "sensor", "instance:network_health")
        stream_health = entity_id(hass, entry, "sensor", "stream:3:host_health")
        stream_alarm = entity_id(hass, entry, "binary_sensor", "stream:3:host_problem")
        for kind in ("proxy_host", "redirection_host", "dead_host"):
            health = entity_id(hass, entry, "sensor", f"{kind}:3:host_health")
            alarm = entity_id(hass, entry, "binary_sensor", f"{kind}:3:host_problem")
            assert hass.states.get(health).state == "healthy"
            assert hass.states.get(alarm).state == STATE_OFF
        state = hass.states.get(central)
        assert state.state == "problem"
        assert state.attributes["healthy_hosts"] == 7
        assert state.attributes["problem_hosts"] == 1
        assert hass.states.get(stream_health).state == "problem"
        assert hass.states.get(stream_alarm).state == STATE_ON

        switch = entity_id(hass, entry, "switch", "stream:3:maintenance")
        await set_maintenance(hass, switch, True)
        await hass.async_block_till_done()
        assert hass.states.get(central).state == "healthy"
        assert hass.states.get(central).attributes["maintenance_hosts"] == 1
        assert hass.states.get(stream_health).state == "maintenance"

        await set_maintenance(hass, switch, False)
        await hass.async_block_till_done()
        assert hass.states.get(central).state == "unverified"
        stream_scan.return_value = {3: StreamObservation(target, True, 12, True)}
        await entry.runtime_data.stream_probes.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(central).state == "healthy"
        assert hass.states.get(central).attributes["healthy_hosts"] == 8
        assert hass.states.get(stream_alarm).state == STATE_OFF


@pytest.mark.asyncio
async def test_custom_certificate_detected_after_import(hass, entry, api):
    """Discover a newly imported, unused certificate without changing any hosts."""
    api.certificates.return_value = ()
    await setup_entry(hass, entry)
    overview_id = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
    count = entity_id(hass, entry, "sensor", "instance:certificate_count")
    assert hass.states.get(count).state == "0"

    cert = Certificate.from_json(
        {
            "id": 1,
            "nice_name": "Local test wildcard",
            "domain_names": ["mkcert"],
            "provider": "other",
            "expires_on": "2029-03-31 09:26:16",
        }
    )
    api.certificates.return_value = (cert,)
    await refresh(hass, entry)
    expiry = entity_id(hass, entry, "sensor", "certificate:1:expires_on")
    assert hass.states.get(count).state == "1"
    assert datetime.fromisoformat(hass.states.get(expiry).state) == datetime(
        2029, 3, 31, 9, 26, 16, tzinfo=UTC
    )
    view = hass.states.get(overview_id).attributes["overview"]
    assert view["certificates"] == [
        {
            "id": 1,
            "name": "Local test wildcard",
            "domain_names": ["mkcert"],
            "provider": "other",
            "expires_on": "2029-03-31T09:26:16+00:00",
        }
    ]
    api.set_proxy_enabled.assert_not_awaited()


@pytest.mark.asyncio
async def test_manual_certificate_renewal_options_admin_and_readback(
    hass, entry, api, hass_admin_user, hass_read_only_user
):
    """No mutation without opt-in, admin context and current confirmation."""
    await setup_entry(hass, entry)
    overview_id = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
    cert = certificate()
    assert (
        "renewal"
        not in hass.states.get(overview_id).attributes["overview"]["certificates"][0]
    )
    payload = {
        "entry_id": entry.entry_id,
        "certificate_id": cert.id,
        "confirmation_token": cert.renewal_token,
        "confirm": True,
    }

    async def call(data=None, user=hass_admin_user):
        await hass.services.async_call(
            DOMAIN,
            "renew_certificate",
            data or payload,
            blocking=True,
            context=Context(user_id=user.id if user else None),
        )

    with pytest.raises(ServiceValidationError):
        await call()
    api.renew_certificate.assert_not_awaited()

    menu = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], user_input={"next_step_id": "certificate_renewal"}
    )
    assert form["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], user_input={CONF_CERTIFICATE_RENEWAL: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_CERTIFICATE_RENEWAL] is True

    with pytest.raises(Unauthorized):
        await call(user=hass_read_only_user)
    with pytest.raises(ServiceValidationError):
        await call(user=None)
    with pytest.raises(ServiceValidationError):
        await call({**payload, "confirmation_token": "0" * 64})
    api.renew_certificate.assert_not_awaited()

    renewed = replace(cert, expires_on=datetime(2029, 1, 1, tzinfo=UTC))

    async def renew(expected, *, acknowledge_revocation):
        assert expected == cert
        assert acknowledge_revocation is False
        api.certificates.return_value = (renewed,)
        return renewed

    api.renew_certificate.side_effect = renew
    await call()
    assert api.renew_certificate.await_count == 1
    observed = hass.states.get(overview_id).attributes["overview"]["certificates"][0]
    assert observed["expires_on"] == renewed.expires_on.isoformat()
    assert observed["renewal"]["status"] == "renewed"
    assert observed["renewal"]["confirmation_token"] == renewed.renewal_token
    assert observed["renewal"]["busy"] is False
    # The old card confirmation cannot repeat a write.
    with pytest.raises(ServiceValidationError):
        await call()
    assert api.renew_certificate.await_count == 1


@pytest.mark.asyncio
async def test_npmplus_renewal_options_require_verified_build(hass, entry, api):
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_SERVER_PRODUCT: NPMPLUS}
    )
    api.health.return_value = Health(
        "OK", True, "2026-12-19-r1-0000000-2.15.1", NPMPLUS, True
    )
    await setup_entry(hass, entry)
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], user_input={"next_step_id": "certificate_renewal"}
    )
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], user_input={CONF_CERTIFICATE_RENEWAL: True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_CERTIFICATE_RENEWAL: "renewal_unavailable"}
    assert not entry.options.get(CONF_CERTIFICATE_RENEWAL)

    api.health.return_value = Health(
        "OK", True, "2026-12-19-r1-2587d0b-2.15.1", NPMPLUS, True
    )
    await refresh(hass, entry)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], user_input={CONF_CERTIFICATE_RENEWAL: True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {
        CONF_CERTIFICATE_RENEWAL: "certificate_timezone_required"
    }
    overview_id = entity_id(hass, entry, "sensor", "instance:dashboard_overview")
    assert hass.states.get(overview_id).attributes["overview"][
        "certificate_timezone_required"
    ]
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    tz_form = await hass.config_entries.options.async_configure(
        menu["flow_id"], user_input={"next_step_id": "certificate_timezone"}
    )
    schema = tz_form["data_schema"]
    assert schema({}) == {CONF_CERTIFICATE_TIMEZONE: "not_configured"}
    field = next(iter(schema.schema.values()))
    assert isinstance(field, SelectSelector)
    assert field.config["mode"] == "dropdown"
    assert field.config["custom_value"] is False
    assert field.config["translation_key"] == "certificate_timezone"
    choices = field.config["options"]
    assert choices[0] == "not_configured"
    assert choices[1:] == sorted(set(choices[1:]))
    assert {"Europe/Berlin", "America/New_York", "Asia/Tokyo", "UTC"} <= set(choices)
    with pytest.raises(vol.Invalid):
        schema({CONF_CERTIFICATE_TIMEZONE: "No/SuchZone"})
    result = await hass.config_entries.options.async_configure(
        tz_form["flow_id"], user_input={CONF_CERTIFICATE_TIMEZONE: "Europe/Berlin"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_CERTIFICATE_TIMEZONE] == "Europe/Berlin"
    assert entry.runtime_data.certificate_timezone.key == "Europe/Berlin"
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], user_input={"next_step_id": "certificate_renewal"}
    )
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], user_input={CONF_CERTIFICATE_RENEWAL: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_CERTIFICATE_RENEWAL] is True
    overview = hass.states.get(overview_id).attributes["overview"]
    assert not overview["certificate_timezone_required"]
    assert overview["certificates"][0]["renewal"]["experimental"] is True

    # Removing the zone disables renewal but retains the certificate registry.
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    tz_form = await hass.config_entries.options.async_configure(
        menu["flow_id"], user_input={"next_step_id": "certificate_timezone"}
    )
    # The previously confirmed value is selected on reopening.
    assert tz_form["data_schema"]({}) == {CONF_CERTIFICATE_TIMEZONE: "Europe/Berlin"}
    result = await hass.config_entries.options.async_configure(
        tz_form["flow_id"], user_input={CONF_CERTIFICATE_TIMEZONE: "not_configured"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert not entry.options.get(CONF_CERTIFICATE_RENEWAL)
    assert CONF_CERTIFICATE_TIMEZONE not in entry.options
    overview = hass.states.get(overview_id).attributes["overview"]
    assert overview["certificate_timezone_required"]
    assert "renewal" not in overview["certificates"][0]
    assert entity_id(
        hass, entry, "sensor", f"certificate:{certificate().id}:expires_on"
    )
    api.renew_certificate.assert_not_awaited()


@pytest.mark.asyncio
async def test_certificate_renewal_busy_plus_warning_and_unconfirmed(
    hass, entry, api, hass_admin_user
):
    """Same-instance concurrency, plus acknowledgement and no ambiguous retry."""
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_SERVER_PRODUCT: NPMPLUS},
        options={
            CONF_CERTIFICATE_RENEWAL: True,
            CONF_CERTIFICATE_TIMEZONE: "Europe/Berlin",
        },
    )
    api.health.return_value = Health(
        "OK", True, "2026-12-19-r1-2587d0b-2.15.1", NPMPLUS, True
    )
    await setup_entry(hass, entry)
    cert = certificate()
    payload = {
        "entry_id": entry.entry_id,
        "certificate_id": cert.id,
        "confirmation_token": cert.renewal_token,
        "confirm": True,
    }

    async def call(data):
        await hass.services.async_call(
            DOMAIN,
            "renew_certificate",
            data,
            blocking=True,
            context=Context(user_id=hass_admin_user.id),
        )

    with pytest.raises(ServiceValidationError):
        await call(payload)
    api.renew_certificate.assert_not_awaited()
    started = asyncio.Event()
    release = asyncio.Event()

    async def unconfirmed(expected, *, acknowledge_revocation):
        assert expected == cert and acknowledge_revocation
        started.set()
        await release.wait()
        raise RenewalUnconfirmed("Unconfirmed mock")

    api.renew_certificate.side_effect = unconfirmed
    confirmed = {**payload, "acknowledge_revocation": True}
    task = asyncio.create_task(call(confirmed))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        assert entry.runtime_data.certificate_renewal.view(cert)["busy"] is True
        with pytest.raises(ServiceValidationError):
            await call(confirmed)
    finally:
        release.set()
        with pytest.raises(ServiceValidationError):
            await task
    action = entry.runtime_data.certificate_renewal.view(cert)
    assert action["status"] == "unconfirmed"
    assert action["busy"] is False
    assert api.renew_certificate.await_count == 1
