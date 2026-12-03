"""Config flow for Utilities Email Tracker integration."""
from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import TYPE_CHECKING, Any

from aioimaplib import AioImapException

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
import homeassistant.helpers.config_validation as cv

from .const import (
    DOMAIN,
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_IMAP_SERVER,
    CONF_IMAP_PORT,
    CONF_USE_SSL,
    CONF_EMAIL_FOLDER,
    CONF_DAYS_OLD,
    CONF_SCAN_INTERVAL,
    CONF_MAX_MESSAGES,
    DEFAULT_IMAP_SERVER,
    DEFAULT_IMAP_PORT,
    DEFAULT_USE_SSL,
    DEFAULT_FOLDER,
    DEFAULT_DAYS_OLD,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_MAX_MESSAGES,
)
from .coordinator import (
    FolderNotFoundError,
    ImapCommandError,
    LoginRejectedError,
    UtilitiesEmailTrackerConfigEntry,
    async_connect,
    async_disconnect,
)

if TYPE_CHECKING:
    # Home Assistant 2026.10+ validates with probatio and aliases voluptuous
    # to it at runtime; type against probatio, import voluptuous so older
    # releases keep working.
    import probatio as vol
else:
    import voluptuous as vol

_LOGGER = logging.getLogger(__name__)


async def validate_imap_connection(
    hass: HomeAssistant, data: Mapping[str, Any], folder: str = DEFAULT_FOLDER
) -> dict[str, Any]:
    """Validate IMAP connection credentials against the folder that gets polled."""
    try:
        client = await async_connect(data, folder)
    except LoginRejectedError as err:
        raise InvalidAuth from err
    except (
        FolderNotFoundError,
        ImapCommandError,
        AioImapException,
        OSError,
    ) as err:
        raise CannotConnect from err
    await async_disconnect(client)

    return {"title": data[CONF_EMAIL]}


async def _async_validate(
    hass: HomeAssistant, data: Mapping[str, Any], folder: str = DEFAULT_FOLDER
) -> tuple[dict[str, str], dict[str, Any] | None]:
    """Run the connection test and map failures to form errors."""
    errors: dict[str, str] = {}
    try:
        info = await validate_imap_connection(hass, data, folder)
    except CannotConnect:
        errors["base"] = "cannot_connect"
    except InvalidAuth:
        errors["base"] = "invalid_auth"
    except Exception:  # pylint: disable=broad-except
        _LOGGER.exception("Unexpected exception")
        errors["base"] = "unknown"
    else:
        return errors, info
    return errors, None


def _polled_folder(entry: UtilitiesEmailTrackerConfigEntry) -> str:
    """Return the folder the coordinator polls for this entry."""
    return str(entry.options.get(CONF_EMAIL_FOLDER, DEFAULT_FOLDER))


class UtilitiesEmailTrackerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Utilities Email Tracker."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_EMAIL].lower())
            self._abort_if_unique_id_configured()

            user_input.setdefault(CONF_IMAP_SERVER, DEFAULT_IMAP_SERVER)
            user_input.setdefault(CONF_IMAP_PORT, DEFAULT_IMAP_PORT)
            user_input.setdefault(CONF_USE_SSL, DEFAULT_USE_SSL)
            # Days old isn't needed to connect, so it goes in the options with
            # the folder. Older entries have both in data, which still works.
            days_old = user_input.pop(CONF_DAYS_OLD, DEFAULT_DAYS_OLD)

            errors, info = await _async_validate(self.hass, user_input)
            if info is not None:
                return self.async_create_entry(
                    title=info["title"],
                    data=user_input,
                    options={CONF_DAYS_OLD: days_old},
                )

        data_schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): cv.string,
                vol.Required(CONF_PASSWORD): cv.string,
                vol.Optional(
                    CONF_IMAP_SERVER, default=DEFAULT_IMAP_SERVER
                ): cv.string,
                vol.Optional(
                    CONF_IMAP_PORT, default=DEFAULT_IMAP_PORT
                ): cv.positive_int,
                vol.Optional(
                    CONF_USE_SSL, default=DEFAULT_USE_SSL
                ): cv.boolean,
                vol.Optional(
                    CONF_DAYS_OLD, default=DEFAULT_DAYS_OLD
                ): vol.All(cv.positive_int, vol.Range(min=1, max=90)),
            }
        )

        return self.async_show_form(
            step_id="user", data_schema=data_schema, errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication after the mailbox rejected the password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new password and test it."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            errors, info = await _async_validate(
                self.hass, data, _polled_folder(entry)
            )
            if info is not None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): cv.string}),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the IMAP server settings of an existing entry."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            data = {**entry.data, **user_input}
            errors, info = await _async_validate(
                self.hass, data, _polled_folder(entry)
            )
            if info is not None:
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )

        current = {**entry.data, **(user_input or {})}
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_IMAP_SERVER,
                    default=current.get(CONF_IMAP_SERVER, DEFAULT_IMAP_SERVER),
                ): cv.string,
                vol.Required(
                    CONF_IMAP_PORT,
                    default=current.get(CONF_IMAP_PORT, DEFAULT_IMAP_PORT),
                ): cv.positive_int,
                vol.Required(
                    CONF_USE_SSL,
                    default=current.get(CONF_USE_SSL, DEFAULT_USE_SSL),
                ): cv.boolean,
            }
        )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=data_schema,
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: UtilitiesEmailTrackerConfigEntry,
    ) -> UtilitiesEmailTrackerOptionsFlowHandler:
        """Return the options flow handler."""
        return UtilitiesEmailTrackerOptionsFlowHandler()


class UtilitiesEmailTrackerOptionsFlowHandler(OptionsFlowWithReload):
    """Handle options flow for Utilities Email Tracker."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the scan options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        options = self.config_entry.options

        days_old_default = options.get(
            CONF_DAYS_OLD,
            self.config_entry.data.get(CONF_DAYS_OLD, DEFAULT_DAYS_OLD),
        )

        data_schema = vol.Schema(
            {
                vol.Optional(
                    CONF_DAYS_OLD, default=days_old_default
                ): vol.All(cv.positive_int, vol.Range(min=1, max=90)),
                vol.Optional(
                    CONF_EMAIL_FOLDER,
                    default=options.get(CONF_EMAIL_FOLDER, DEFAULT_FOLDER),
                ): cv.string,
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): vol.All(cv.positive_int, vol.Range(min=5, max=1440)),
                vol.Optional(
                    CONF_MAX_MESSAGES,
                    default=options.get(CONF_MAX_MESSAGES, DEFAULT_MAX_MESSAGES),
                ): vol.All(cv.positive_int, vol.Range(min=10, max=500)),
            }
        )

        return self.async_show_form(step_id="init", data_schema=data_schema)


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class InvalidAuth(HomeAssistantError):
    """Error to indicate there is invalid auth."""
