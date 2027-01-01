"""Ensure config flow and every exposed state/name are translated."""

import json
import re
from pathlib import Path

from custom_components.nginx_proxy_insight.dead_host_entity import (
    DEAD_HOST_COUNTS,
    DEAD_HOST_PROBE_SENSORS,
    DEAD_HOST_SENSORS,
)
from custom_components.nginx_proxy_insight.health_sensor import HEALTH_DESCRIPTION
from custom_components.nginx_proxy_insight.history_sensor import HISTORY_SENSORS
from custom_components.nginx_proxy_insight.host_health_entity import (
    HOST_HEALTH_DESCRIPTION,
)
from custom_components.nginx_proxy_insight.overview_sensor import OVERVIEW_DESCRIPTION
from custom_components.nginx_proxy_insight.redirection_entity import (
    REDIRECTION_COUNTS,
    REDIRECTION_PROBE_SENSORS,
    REDIRECTION_SENSORS,
)
from custom_components.nginx_proxy_insight.sensor import (
    CERTIFICATE_COUNT,
    CERTIFICATE_SENSORS,
    INSTANCE_SENSORS,
    PROBE_COUNT_SENSORS,
    PROBE_HOST_SENSORS,
    PROXY_SENSORS,
)
from custom_components.nginx_proxy_insight.stream_entity import (
    STREAM_COUNTS,
    STREAM_SENSORS,
    STREAM_TIME,
)

ROOT = Path(__file__).parents[1] / "custom_components/nginx_proxy_insight"
LANGUAGES = ("de", "en", "nl", "it", "fr", "pl", "es")


def leaves(value, prefix=()):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from leaves(child, (*prefix, key))
    else:
        yield prefix, value


def test_source_references_resolve_to_runtime_english():
    """Source aliases must resolve to literal, unchanged runtime translations."""
    source = dict(leaves(json.loads((ROOT / "strings.json").read_text())))
    english = dict(leaves(json.loads((ROOT / "translations/en.json").read_text())))
    prefix = "[%key:component::nginx_proxy_insight::"
    assert set(source) == set(english)
    for path, value in source.items():
        if value.startswith("[%key:"):
            assert value.startswith(prefix) and value.endswith("%]"), path
            target = tuple(value[len(prefix) : -2].split("::"))
            value = source[target]
            assert "[%key:" not in value, path
        assert value == english[path], path

    # Hassfest reports repeated literal config/options strings as warnings.
    # Group by field role, not by key; entity states may repeat intentionally.
    literals = set()
    for path, value in source.items():
        if path[0] not in ("config", "options") or value.startswith("[%key:"):
            continue
        if path[1] == "step" and path[3] in ("data", "data_description", "description"):
            kind = path[3]
        elif path[1] in ("abort", "error"):
            kind = "message"
        else:
            continue
        assert (kind, value) not in literals, path
        literals.add((kind, value))


def test_native_translation_key_parity():
    reference = dict(leaves(json.loads((ROOT / "translations/en.json").read_text())))
    assert {path.stem for path in (ROOT / "translations").glob("*.json")} == set(
        LANGUAGES
    )
    for locale in LANGUAGES:
        translated = json.loads((ROOT / "translations" / f"{locale}.json").read_text())
        actual = dict(leaves(translated))
        assert set(reference) == set(actual)
        for key, value in actual.items():
            assert isinstance(value, str) and value.strip(), (locale, key)
            assert "[%key:" not in value, (locale, key)
            assert sorted(re.findall(r"\{(\w+)\}", value)) == sorted(
                re.findall(r"\{(\w+)\}", reference[key])
            ), (locale, key)
        assert all(
            isinstance(translation, str) and translation.strip()
            for step in translated["config"]["step"].values()
            for translation in step["data"].values()
        )
        sensors = translated["entity"]["sensor"]
        for description in (
            *INSTANCE_SENSORS,
            CERTIFICATE_COUNT,
            *PROXY_SENSORS,
            *CERTIFICATE_SENSORS,
            *PROBE_COUNT_SENSORS,
            *PROBE_HOST_SENSORS,
            *HISTORY_SENSORS,
            *REDIRECTION_COUNTS,
            *REDIRECTION_SENSORS,
            *REDIRECTION_PROBE_SENSORS,
            *DEAD_HOST_COUNTS,
            *DEAD_HOST_SENSORS,
            *DEAD_HOST_PROBE_SENSORS,
            *STREAM_COUNTS,
            *STREAM_SENSORS,
            STREAM_TIME,
            OVERVIEW_DESCRIPTION,
            HEALTH_DESCRIPTION,
            HOST_HEALTH_DESCRIPTION,
        ):
            assert sensors[description.key]["name"]
            if description.options:
                assert set(description.options) == set(
                    sensors[description.key]["state"]
                )
        for description in HISTORY_SENSORS:
            assert sensors[f"stream_{description.key}"]["name"]
        assert set(translated["entity"]["switch"]) == {"maintenance"}
        assert translated["entity"]["switch"]["maintenance"]["name"]
        assert set(translated["entity"]["binary_sensor"]) == {
            "enabled",
            "nginx_online",
            "proxy_http_reachable",
            "target_tcp_reachable",
            "host_warning",
            "host_problem",
            "preserve_path",
            "redirection_matches",
            "tcp_forwarding",
            "udp_forwarding",
            "stream_tcp_reachable",
            "stream_target_tcp_reachable",
            "dead_host_matches",
            "dead_host_ssl_forced",
        }
        assert set(translated["options"]["step"]["init"]["menu_options"]) == {
            "global_settings",
            "tls_settings",
            "certificate_renewal",
            "certificate_timezone",
            "select_host",
            "select_redirection_host",
            "select_stream",
            "select_dead_host",
        }
        assert set(translated["options"]["step"]["global_settings"]["data"]) == {
            "active_probes",
            "active_redirection_probes",
            "active_stream_probes",
            "active_dead_host_probes",
            "stream_probe_host",
            "probe_interval",
            "slow_response_ms",
            "failure_count",
        }
        assert set(translated["options"]["step"]["tls_settings"]["data"]) == {
            "probe_ca_pem",
        }
        assert translated["options"]["error"]["invalid_probe_ca"]
        assert set(translated["options"]["step"]["certificate_renewal"]["data"]) == {
            "certificate_renewal"
        }
        assert translated["options"]["error"]["renewal_unavailable"]
        assert set(translated["options"]["step"]["certificate_timezone"]["data"]) == {
            "certificate_timezone"
        }
        assert translated["options"]["error"]["certificate_timezone_required"]
        assert translated["options"]["error"]["invalid_certificate_timezone"]
        assert translated["selector"]["certificate_timezone"]["options"][
            "not_configured"
        ]
        assert set(translated["services"]["renew_certificate"]["fields"]) == {
            "entry_id",
            "certificate_id",
            "confirmation_token",
            "confirm",
            "acknowledge_revocation",
        }
        assert set(translated["options"]["step"]["host_settings"]["data"]) == {
            "slow_response_ms",
            "failure_count",
            "maintenance_npm",
        }
        assert set(
            translated["options"]["step"]["redirection_host_settings"]["data"]
        ) == {
            "maintenance_npm",
        }
        assert set(translated["options"]["step"]["stream_settings"]["data"]) == {
            "maintenance_npm",
        }
        assert set(translated["options"]["step"]["dead_host_settings"]["data"]) == {
            "maintenance_npm",
        }
        for step in (
            "host_settings",
            "redirection_host_settings",
            "stream_settings",
            "dead_host_settings",
        ):
            settings = translated["options"]["step"][step]
            assert set(settings["data"]) == set(settings["data_description"])
            assert "maintenance" not in settings["data"]
        assert "use_maintenance_switch" not in translated["options"]["error"]
