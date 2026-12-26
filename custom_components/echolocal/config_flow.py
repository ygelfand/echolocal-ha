"""Config flow for EchoLocal."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_CLOUDFLARE,
    CONF_CREDENTIAL,
    CONF_KEY_ID,
    CONF_PANEL_USERS,
    CONF_SECRET,
    CONF_SIDEBAR,
    CONF_TURN,
    CONF_URLS,
    CONF_USERNAME,
    DOMAIN,
    PANEL_TITLE,
)
from .relay import UNREACHABLE, RefusedKey, cloudflare_servers, turn_error

SCHEMA = vol.Schema({vol.Required(CONF_SIDEBAR, default=True): bool})
CLOUDFLARE_TURN = "https://dash.cloudflare.com/?to=/:account/realtime/turn"
PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def kept(name: str, values: Mapping[str, Any]) -> vol.Optional:
    """Return a field that shows its saved value and can be cleared."""
    return vol.Optional(name, description={"suggested_value": values.get(name)})


class EchoLocalConfigFlow(ConfigFlow, domain=DOMAIN):
    """One instance: this configures the frontend, not a device."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask the one thing there is to ask."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=SCHEMA)

        return self.async_create_entry(title=PANEL_TITLE, data={}, options=user_input)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> OptionsFlow:
        """Return the options flow."""
        return EchoLocalOptionsFlow()


class EchoLocalOptionsFlow(OptionsFlow):
    """Turning the dashboard on and off after the fact."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the settings, defaulted to what they are now."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if error := await self._relay_error(user_input):
                errors["base"] = error
            else:
                return self.async_create_entry(data=user_input)

        users = {
            u.id: u.name or u.id
            for u in await self.hass.auth.async_get_users()
            if u.is_active and not u.system_generated
        }
        options = self.config_entry.options if user_input is None else user_input
        chosen = [u for u in options.get(CONF_PANEL_USERS, []) if u in users]
        turn = options.get(CONF_TURN, {})
        cloudflare = options.get(CONF_CLOUDFLARE, {})
        return self.async_show_form(
            step_id="init",
            errors=errors,
            description_placeholders={"cloudflare_turn": CLOUDFLARE_TURN},
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SIDEBAR, default=options.get(CONF_SIDEBAR, True)): bool,
                    vol.Optional(CONF_PANEL_USERS, default=chosen): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=uid, label=name)
                                for uid, name in sorted(users.items(), key=lambda u: u[1].lower())
                            ],
                            multiple=True,
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Required(CONF_TURN): section(
                        vol.Schema(
                            {
                                kept(CONF_URLS, turn): TextSelector(
                                    TextSelectorConfig(multiple=True)
                                ),
                                kept(CONF_USERNAME, turn): TextSelector(),
                                kept(CONF_CREDENTIAL, turn): PASSWORD,
                            }
                        ),
                        {"collapsed": not any(turn.values())},
                    ),
                    vol.Required(CONF_CLOUDFLARE): section(
                        vol.Schema(
                            {
                                kept(CONF_KEY_ID, cloudflare): TextSelector(),
                                kept(CONF_SECRET, cloudflare): PASSWORD,
                            }
                        ),
                        {"collapsed": not any(cloudflare.values())},
                    ),
                }
            ),
        )

    async def _relay_error(self, options: dict[str, Any]) -> str | None:
        if error := turn_error(options.get(CONF_TURN, {})):
            return error
        cloudflare = options.get(CONF_CLOUDFLARE, {})
        key, secret = cloudflare.get(CONF_KEY_ID), cloudflare.get(CONF_SECRET)
        if not key and not secret:
            return None
        if not key or not secret:
            return "cloudflare_missing"
        if cloudflare == self.config_entry.options.get(CONF_CLOUDFLARE):
            return None
        try:
            await cloudflare_servers(self.hass, key, secret)
        except RefusedKey:
            return "cloudflare_refused"
        except UNREACHABLE:
            return "cloudflare_unreachable"
        return None
