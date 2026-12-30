"""Constants for the Nginx Proxy Insight integration."""

from datetime import timedelta

from homeassistant.const import Platform

DOMAIN = "nginx_proxy_insight"
PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR)
CONF_ALLOW_HTTP = "allow_http"
CONF_CERTIFICATES = "monitor_certificates"
CONF_AUTO_CLEANUP = "auto_cleanup"
UPDATE_INTERVAL = timedelta(seconds=60)
CONF_ACTIVE_PROBES = "active_probes"
CONF_PROBE_INTERVAL = "probe_interval"
CONF_SLOW_RESPONSE_MS = "slow_response_ms"
DEFAULT_SLOW_RESPONSE_MS = 1000
MAX_SLOW_RESPONSE_MS = 60000
DEFAULT_PROBE_INTERVAL = 60
MIN_PROBE_INTERVAL = 30
MAX_PROBE_INTERVAL = 3600
