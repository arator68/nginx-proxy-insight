"""Serve and register the read-only dashboard card and its locale modules."""

import logging
from pathlib import Path
from urllib.parse import urlsplit

from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
LANGUAGES = ("de", "en", "nl", "it", "fr", "pl", "es")
CARD_FILE = "nginx-proxy-insight-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILE}"
ASSETS = (
    CARD_FILE,
    "localize.js",
    *(f"translations/{language}.js" for language in LANGUAGES),
)


def _path(url: str) -> str:
    """Ignore local cache-busting parameters without equating external URLs."""
    parts = urlsplit(url)
    return parts.path if not parts.scheme and not parts.netloc else ""


async def async_setup_card(hass: HomeAssistant) -> None:
    """Publish the explicitly listed static files once per integration setup."""
    root = Path(__file__).parent / "www"
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(f"/{DOMAIN}/{asset}", str(root / asset), False)
            for asset in ASSETS
        ]
    )
    await async_register_card_resource(hass)


async def async_register_card_resource(hass: HomeAssistant) -> None:
    """Add the resource in storage mode, preserving all user-managed entries."""
    try:
        from homeassistant.components.lovelace.const import LOVELACE_DATA
        from homeassistant.components.lovelace.resources import (
            ResourceStorageCollection,
        )

        data = hass.data.get(LOVELACE_DATA)
        resources = getattr(data, "resources", None)
        if not isinstance(resources, ResourceStorageCollection):
            return
        await resources.async_get_info()
        if any(
            _path(item["url"]) == CARD_URL and item.get("type") == "module"
            for item in resources.async_items()
        ):
            return
        store = Store(hass, 1, f"{DOMAIN}.card_resources")
        resource = {"url": CARD_URL, "res_type": "module"}
        item = await resources.async_create_item(resource)
        await store.async_save({"resource_id": item["id"]})
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Could not register the Lovelace card resource", exc_info=True)


async def async_remove_card_resource(hass: HomeAssistant) -> None:
    """Remove only the resource owned by this integration on final removal."""
    try:
        from homeassistant.components.lovelace.const import LOVELACE_DATA
        from homeassistant.components.lovelace.resources import (
            ResourceStorageCollection,
        )

        data = hass.data.get(LOVELACE_DATA)
        resources = getattr(data, "resources", None)
        if not isinstance(resources, ResourceStorageCollection):
            return
        await resources.async_get_info()
        store = Store(hass, 1, f"{DOMAIN}.card_resources")
        owned = await store.async_load() or {}
        for item in resources.async_items():
            if (
                item["id"] == owned.get("resource_id")
                and _path(item["url"]) == CARD_URL
                and item.get("type") == "module"
            ):
                await resources.async_delete_item(item["id"])
                break
        await store.async_remove()
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Could not remove the Lovelace card resource", exc_info=True)
