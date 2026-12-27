"""Config flow, reauth flow and options flow for Telegram HA Tunnel."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_EXPOSED_ENTITIES,
    CONF_PROXY_URL,
    CONF_READ_ONLY_ENTITIES,
    CONF_TUNNEL_TOKEN,
    DEFAULT_PROXY_URL,
    DOMAIN,
)
from .tunnel import (
    TunnelAuthError,
    TunnelConnectionError,
    normalize_proxy_url,
    verify_tunnel_token,
)

_LOGGER = logging.getLogger(__name__)


def normalize_options(user_input: Mapping[str, Any]) -> dict[str, list[str]]:
    """Deduplicate the allowlists and keep read-only entities inside the allowlist."""
    exposed: list[str] = []
    for entity_id in user_input.get(CONF_EXPOSED_ENTITIES) or []:
        if isinstance(entity_id, str) and entity_id and entity_id not in exposed:
            exposed.append(entity_id)
    read_only: list[str] = []
    for entity_id in user_input.get(CONF_READ_ONLY_ENTITIES) or []:
        if isinstance(entity_id, str) and entity_id in exposed and entity_id not in read_only:
            read_only.append(entity_id)
    return {CONF_EXPOSED_ENTITIES: exposed, CONF_READ_ONLY_ENTITIES: read_only}


def _entities_schema(exposed: list[str], read_only: list[str]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(CONF_EXPOSED_ENTITIES, default=list(exposed)): EntitySelector(
                EntitySelectorConfig(multiple=True)
            ),
            vol.Optional(CONF_READ_ONLY_ENTITIES, default=list(read_only)): EntitySelector(
                EntitySelectorConfig(multiple=True)
            ),
        }
    )


class TgHaTunnelConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Add a home by proxy URL and Tunnel Token, then choose its allowlist."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._home_name = ""
        self._reauth_entry: config_entries.ConfigEntry | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                proxy_url = normalize_proxy_url(user_input[CONF_PROXY_URL])
            except ValueError:
                errors["base"] = "cannot_connect"
            else:
                token = str(user_input[CONF_TUNNEL_TOKEN]).strip()
                try:
                    info = await verify_tunnel_token(self.hass, proxy_url, token)
                except TunnelAuthError:
                    errors["base"] = "invalid_auth"
                except TunnelConnectionError:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected error while verifying the tunnel token")
                    errors["base"] = "unknown"
                else:
                    await self.async_set_unique_id(str(info["homeId"]))
                    self._abort_if_unique_id_configured()
                    self._data = {CONF_PROXY_URL: proxy_url, CONF_TUNNEL_TOKEN: token}
                    self._home_name = str(info.get("homeName") or "Home Assistant")
                    return await self.async_step_entities()

        schema = vol.Schema(
            {
                vol.Required(CONF_PROXY_URL, default=DEFAULT_PROXY_URL): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.URL)
                ),
                vol.Required(CONF_TUNNEL_TOKEN): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_entities(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=self._home_name,
                data=self._data,
                options=normalize_options(user_input),
            )
        return self.async_show_form(
            step_id="entities",
            data_schema=_entities_schema([], []),
            description_placeholders={"home_name": self._home_name},
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> FlowResult:
        entry_id = self.context.get("entry_id")
        self._reauth_entry = self.hass.config_entries.async_get_entry(entry_id) if entry_id else None
        if self._reauth_entry is None:
            return self.async_abort(reason="reauth_failed")
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        entry = self._reauth_entry
        if entry is None:
            return self.async_abort(reason="reauth_failed")
        errors: dict[str, str] = {}
        if user_input is not None:
            token = str(user_input[CONF_TUNNEL_TOKEN]).strip()
            try:
                proxy_url = normalize_proxy_url(
                    user_input.get(CONF_PROXY_URL, entry.data.get(CONF_PROXY_URL, DEFAULT_PROXY_URL))
                )
            except ValueError:
                errors["base"] = "cannot_connect"
            else:
                try:
                    info = await verify_tunnel_token(self.hass, proxy_url, token)
                except TunnelAuthError:
                    errors["base"] = "invalid_auth"
                except TunnelConnectionError:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected error while verifying the new tunnel token")
                    errors["base"] = "unknown"
                else:
                    if str(info.get("homeId")) != str(entry.unique_id):
                        errors["base"] = "wrong_home"
                    else:
                        return self.async_update_reload_and_abort(
                            entry,
                            data={
                                **entry.data,
                                CONF_PROXY_URL: proxy_url,
                                CONF_TUNNEL_TOKEN: token,
                            },
                        )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_PROXY_URL,
                    default=entry.data.get(CONF_PROXY_URL, DEFAULT_PROXY_URL),
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
                vol.Required(CONF_TUNNEL_TOKEN): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "proxy_url": entry.data.get(CONF_PROXY_URL, DEFAULT_PROXY_URL)
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return TgHaTunnelOptionsFlow()


class TgHaTunnelOptionsFlow(config_entries.OptionsFlow):
    """Allowlist editor: exposed entities and optional read-only entities."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=normalize_options(user_input))
        current = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=_entities_schema(
                list(current.get(CONF_EXPOSED_ENTITIES, [])),
                list(current.get(CONF_READ_ONLY_ENTITIES, [])),
            ),
        )
