"""Telegram HA Tunnel: outbound tunnel from Home Assistant to the VPS proxy."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import TYPE_CHECKING

from .tunnel import TunnelClient

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


async def async_setup_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Start the background tunnel task for a configured home."""
    client = TunnelClient(hass, entry)
    entry.runtime_data = client
    client.task = entry.async_create_background_task(hass, client.run(), "tg_ha_tunnel_ws")
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: "HomeAssistant", entry: "ConfigEntry") -> None:
    """Push a new hello frame right away when the allowlist changes."""
    client = getattr(entry, "runtime_data", None)
    if client is not None:
        await client.send_hello()


async def async_unload_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Stop the tunnel task and close the WebSocket cleanly."""
    client = getattr(entry, "runtime_data", None)
    if client is None:
        return True
    await client.stop()
    if client.task is not None:
        client.task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await client.task
    return True
