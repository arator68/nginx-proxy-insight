"""Ensure config flow and every exposed state/name are translated."""

import json
from pathlib import Path

from custom_components.nginx_proxy_insight.sensor import (
    CERTIFICATE_COUNT,
    CERTIFICATE_SENSORS,
    INSTANCE_SENSORS,
    PROBE_COUNT_SENSORS,
    PROBE_HOST_SENSORS,
    PROXY_SENSORS,
)

ROOT = Path(__file__).parents[1] / "custom_components/nginx_proxy_insight"


def leaves(value, prefix=()):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from leaves(child, (*prefix, key))
    else:
        yield prefix


def test_native_translation_key_parity():
    source = json.loads((ROOT / "strings.json").read_text())
    for locale in ("en", "de"):
        translated = json.loads((ROOT / "translations" / f"{locale}.json").read_text())
        assert set(leaves(source)) == set(leaves(translated))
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
        ):
            assert sensors[description.key]["name"]
            if description.options:
                assert set(description.options) == set(
                    sensors[description.key]["state"]
                )
        assert set(translated["entity"]["binary_sensor"]) == {
            "enabled",
            "nginx_online",
            "proxy_http_reachable",
            "target_tcp_reachable",
        }
        assert set(translated["options"]["step"]["init"]["data"]) == {
            "active_probes",
            "probe_interval",
        }
