"""The card is registered automatically without touching user resources."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.resources import ResourceStorageCollection

from custom_components.nginx_proxy_insight.card_resources import (
    ASSETS,
    CARD_URL,
    LANGUAGES,
    async_register_card_resource,
    async_remove_card_resource,
)


def test_all_frontend_assets_exist():
    root = Path(__file__).parents[1] / "custom_components/nginx_proxy_insight/www"
    assert all(
        (root / name).is_file() and (root / name).stat().st_size for name in ASSETS
    )
    assert {path.stem for path in (root / "translations").glob("*.js")} == set(
        LANGUAGES
    )


@pytest.mark.asyncio
async def test_register_and_remove_only_owned_card_resource(hass):
    resources = MagicMock(spec=ResourceStorageCollection)
    resources.async_get_info = AsyncMock()
    resources.async_create_item = AsyncMock(return_value={"id": "owned"})
    resources.async_delete_item = AsyncMock()
    resources.async_items.return_value = [
        {"id": "external", "type": "module", "url": f"https://example.test{CARD_URL}"},
        {"id": "other", "type": "module", "url": "/local/other.js"},
    ]
    hass.data[LOVELACE_DATA] = MagicMock(resources=resources)
    with patch("custom_components.nginx_proxy_insight.card_resources.Store") as store:
        owned = store.return_value
        owned.async_load = AsyncMock(return_value={"resource_id": "owned"})
        owned.async_save = AsyncMock()
        owned.async_remove = AsyncMock()
        await async_register_card_resource(hass)
        resources.async_create_item.assert_awaited_once_with(
            {"url": CARD_URL, "res_type": "module"}
        )
        owned.async_save.assert_awaited_once_with({"resource_id": "owned"})
        resources.async_items.return_value += [
            {"id": "owned", "type": "module", "url": f"{CARD_URL}?v=3"},
            {"id": "manual", "type": "module", "url": f"{CARD_URL}?manual=1"},
        ]
        await async_register_card_resource(hass)
        resources.async_create_item.assert_awaited_once()
        await async_remove_card_resource(hass)
        resources.async_delete_item.assert_awaited_once_with("owned")
        owned.async_remove.assert_awaited_once()
