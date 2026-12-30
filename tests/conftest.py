"""Enable the custom component in the real Home Assistant test harness."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Allow HA to load this repository's custom integration."""
