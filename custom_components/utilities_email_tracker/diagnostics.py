"""Diagnostics support for Utilities Email Tracker."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_EMAIL, CONF_PASSWORD
from .coordinator import UtilitiesEmailTrackerConfigEntry

# Bills come from personal mail: keep amounts, dates and providers (what a
# parser bug report needs) but drop anything that identifies the account.
TO_REDACT = {
    CONF_EMAIL,
    CONF_PASSWORD,
    "account_number",
    "customer_name",
    "from",
    "from_address",
    "id",
    "service_address",
    "snippet",
    "subject",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: UtilitiesEmailTrackerConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    return {
        "entry": {
            "data": async_redact_data(entry.data, TO_REDACT),
            "options": dict(entry.options),
        },
        "last_update_success": coordinator.last_update_success,
        "data": async_redact_data(coordinator.data or {}, TO_REDACT),
    }
