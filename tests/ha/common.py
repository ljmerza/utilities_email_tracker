"""Test helpers from whichever Home Assistant test plugin is installed.

The latest Home Assistant is tested with pytest-homeassistant (core's plugin,
HA 2026.11+). The minimum one in hacs.json is tested with
pytest-homeassistant-custom-component, whose last release is HA 2026.10.4.
Only one of the two is ever installed.
"""
from __future__ import annotations

try:
    from pytest_homeassistant.common import MockConfigEntry
    from pytest_homeassistant.components.diagnostics import (
        get_diagnostics_for_config_entry,
    )
    from pytest_homeassistant.typing import ClientSessionGenerator
except ImportError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from pytest_homeassistant_custom_component.components.diagnostics import (
        get_diagnostics_for_config_entry,
    )
    from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

__all__ = [
    "ClientSessionGenerator",
    "MockConfigEntry",
    "get_diagnostics_for_config_entry",
]
