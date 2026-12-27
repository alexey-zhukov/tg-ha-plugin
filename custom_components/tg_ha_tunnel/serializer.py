"""Serialize allowlisted Home Assistant entities into compact JSON payloads."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from .const import READ_ONLY_DOMAINS, UI_ATTRIBUTE_WHITELIST

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, State


def entity_domain(entity_id: str) -> str:
    """Return the Home Assistant domain part of an entity id."""
    return entity_id.split(".", 1)[0]


def is_read_only(entity_id: str, read_only_entities: Iterable[str]) -> bool:
    """Entities are read-only when explicitly marked or belonging to a sensor-like domain."""
    return entity_id in set(read_only_entities) or entity_domain(entity_id) in READ_ONLY_DOMAINS


def compact_attributes(attributes: Mapping[str, Any] | None) -> dict[str, Any]:
    """Keep only safe, UI-relevant attributes, dropping missing and None values."""
    if not attributes:
        return {}
    result: dict[str, Any] = {}
    for key in UI_ATTRIBUTE_WHITELIST:
        if key in attributes:
            value = attributes[key]
            if value is not None:
                result[key] = value
    return result


def format_timestamp(value: datetime | None) -> str | None:
    """Format a datetime as an ISO-8601 UTC string with a trailing Z."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _registry_entry(hass: "HomeAssistant", entity_id: str) -> Any | None:
    """Return the entity registry entry when Home Assistant registries are available."""
    try:
        import homeassistant.helpers.entity_registry as er

        return er.async_get(hass).async_get(entity_id)
    except Exception:  # noqa: BLE001 - registry data is optional for serialization
        return None


def _registered_name(entity_entry: Any | None, entity_id: str) -> str:
    if entity_entry is not None:
        for attribute in ("name", "original_name"):
            value = getattr(entity_entry, attribute, None)
            if isinstance(value, str) and value.strip():
                return value
    return entity_id


def _resolve_area_name(
    hass: "HomeAssistant",
    entity_id: str,
    entity_entry: Any | None = None,
) -> str | None:
    """Resolve the room name via the entity registry and, as a fallback, the device registry."""
    try:
        import homeassistant.helpers.area_registry as ar
        import homeassistant.helpers.device_registry as dr

        if entity_entry is None:
            entity_entry = _registry_entry(hass, entity_id)
        area_id = entity_entry.area_id if entity_entry is not None else None
        if area_id is None and entity_entry is not None and entity_entry.device_id:
            device_registry = dr.async_get(hass)
            device = device_registry.async_get(entity_entry.device_id)
            if device is not None:
                area_id = device.area_id
        if area_id is None:
            return None
        area_registry = ar.async_get(hass)
        area = area_registry.async_get_area(area_id)
        return area.name if area is not None else None
    except Exception:  # noqa: BLE001 - registry data is optional for serialization
        return None


def build_entity_payload(
    hass: "HomeAssistant",
    entity_id: str,
    state: "State",
    read_only_entities: Iterable[str],
) -> dict[str, Any]:
    """Build the compact entity object sent to the Telegram Mini App."""
    attributes = getattr(state, "attributes", None) or {}
    entity_entry = _registry_entry(hass, entity_id)
    name = getattr(state, "name", None) or attributes.get("friendly_name") or entity_id
    return {
        "entityId": entity_id,
        "domain": entity_domain(entity_id),
        "name": name,
        "areaName": _resolve_area_name(hass, entity_id, entity_entry),
        "state": state.state,
        "readOnly": is_read_only(entity_id, read_only_entities),
        "lastChanged": format_timestamp(getattr(state, "last_changed", None)),
        "attributes": compact_attributes(attributes),
    }


def unavailable_entity(
    hass: "HomeAssistant",
    entity_id: str,
    read_only_entities: Iterable[str],
) -> dict[str, Any]:
    """Entity payload for an allowlisted entity that currently has no State object."""
    entity_entry = _registry_entry(hass, entity_id)
    return {
        "entityId": entity_id,
        "domain": entity_domain(entity_id),
        "name": _registered_name(entity_entry, entity_id),
        "areaName": _resolve_area_name(hass, entity_id, entity_entry),
        "state": "unavailable",
        "readOnly": is_read_only(entity_id, read_only_entities),
        "lastChanged": None,
        "attributes": {},
    }


def serialize_entity(
    hass: "HomeAssistant",
    entity_id: str,
    read_only_entities: Iterable[str],
) -> dict[str, Any] | None:
    """Serialize a single entity, returning None when its state is not available."""
    state = hass.states.get(entity_id)
    if state is None:
        return None
    return build_entity_payload(hass, entity_id, state, read_only_entities)


def collect_entities(
    hass: "HomeAssistant",
    exposed_entities: Iterable[str],
    read_only_entities: Iterable[str],
) -> list[dict[str, Any]]:
    """Serialize allowlisted entities in the user's order, keeping temporarily missing ones."""
    read_only = set(read_only_entities)
    result: list[dict[str, Any]] = []
    for entity_id in exposed_entities:
        payload = serialize_entity(hass, entity_id, read_only)
        if payload is None:
            payload = unavailable_entity(hass, entity_id, read_only)
        result.append(payload)
    return result
