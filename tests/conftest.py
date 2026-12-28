"""Loads the integration from this repository."""

import pytest


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations, tmp_path, hass):
    # Blueprints are written to a folder of the test's own.
    hass.config.config_dir = str(tmp_path)
