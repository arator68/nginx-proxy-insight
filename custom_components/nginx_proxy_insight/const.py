"""Constants for the Nginx Proxy Insight integration."""

from datetime import timedelta

from homeassistant.const import Platform

DOMAIN = "nginx_proxy_insight"
PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR)
CONF_ALLOW_HTTP = "allow_http"
CONF_CERTIFICATES = "monitor_certificates"
CONF_AUTO_CLEANUP = "auto_cleanup"
UPDATE_INTERVAL = timedelta(seconds=60)
