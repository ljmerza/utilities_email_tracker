"""Utilities Email Tracker integration setup."""
from __future__ import annotations

import logging

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import CONF_SCAN_INTERVAL, DOMAIN
from .coordinator import (
    UtilitiesEmailTrackerConfigEntry,
    UtilitiesEmailTrackerCoordinator,
    folder_issue_id,
)

_LOGGER = logging.getLogger(__name__)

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


async def async_migrate_entry(
    hass: HomeAssistant, entry: UtilitiesEmailTrackerConfigEntry
) -> bool:
    """Migrate an old config entry."""
    if entry.minor_version < 2:
        # 1.2 drops the user-set polling interval. The integration polls every
        # 30 minutes; call homeassistant.update_entity to poll on your own
        # schedule.
        options = {
            key: value
            for key, value in entry.options.items()
            if key != CONF_SCAN_INTERVAL
        }
        hass.config_entries.async_update_entry(
            entry, options=options, minor_version=2
        )

    _LOGGER.debug(
        "Migrated config entry to version %s.%s",
        entry.version,
        entry.minor_version,
    )
    return True


async def async_remove_entry(
    hass: HomeAssistant, entry: UtilitiesEmailTrackerConfigEntry
) -> None:
    """Clean up the missing-folder repair issue when an entry is deleted."""
    ir.async_delete_issue(hass, DOMAIN, folder_issue_id(entry.entry_id))
