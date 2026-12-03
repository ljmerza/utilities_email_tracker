"""Utilities Email Tracker integration setup."""
from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .coordinator import (
    UtilitiesEmailTrackerConfigEntry,
    UtilitiesEmailTrackerCoordinator,
    folder_issue_id,
)

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(
    hass: HomeAssistant, entry: UtilitiesEmailTrackerConfigEntry
) -> bool:
    """Set up Utilities Email Tracker from a config entry."""
    coordinator = UtilitiesEmailTrackerCoordinator(hass, entry)

    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: UtilitiesEmailTrackerConfigEntry
) -> bool:
    """Unload a Utilities Email Tracker config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        # Nothing polls the folder while the entry is unloaded or disabled,
        # so don't leave its repair behind. Setup raises it again if needed.
        ir.async_delete_issue(hass, DOMAIN, folder_issue_id(entry.entry_id))
    return unloaded


async def async_remove_entry(
    hass: HomeAssistant, entry: UtilitiesEmailTrackerConfigEntry
) -> None:
    """Clean up the missing-folder repair issue when an entry is deleted."""
    ir.async_delete_issue(hass, DOMAIN, folder_issue_id(entry.entry_id))
