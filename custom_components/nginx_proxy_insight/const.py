"""Constants for the Nginx Proxy Insight integration."""

from datetime import timedelta

from homeassistant.const import Platform

from .monitoring import CONF_SLOW_RESPONSE_MS as CONF_SLOW_RESPONSE_MS
from .monitoring import DEFAULT_SLOW_RESPONSE_MS as DEFAULT_SLOW_RESPONSE_MS
from .monitoring import MAX_SLOW_RESPONSE_MS as MAX_SLOW_RESPONSE_MS

DOMAIN = "nginx_proxy_insight"
PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SWITCH)
CONF_SERVER_PRODUCT = "server_product"
CONF_PROBE_CA_PEM = "probe_ca_pem"
CONF_TLS_FINGERPRINT = "tls_fingerprint"
CONF_ALLOW_HTTP = "allow_http"
CONF_CERTIFICATES = "monitor_certificates"
CONF_CERTIFICATE_RENEWAL = "certificate_renewal"
CONF_CERTIFICATE_TIMEZONE = "certificate_timezone"
CONF_AUTO_CLEANUP = "auto_cleanup"
UPDATE_INTERVAL = timedelta(seconds=60)
CONF_ACTIVE_PROBES = "active_probes"
CONF_DEAD_HOST_PROBES = "active_dead_host_probes"
CONF_REDIRECTION_PROBES = "active_redirection_probes"
CONF_STREAM_PROBES = "active_stream_probes"
CONF_STREAM_PROBE_HOST = "stream_probe_host"
CONF_PROBE_INTERVAL = "probe_interval"
DEFAULT_PROBE_INTERVAL = 60
MIN_PROBE_INTERVAL = 30
MAX_PROBE_INTERVAL = 3600
