"""Five-step validation and execution of service calls coming from the Telegram Mini App."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .const import (
    ALLOWED_SERVICES,
    FORBIDDEN_SERVICE_DATA_KEYS,
    GENERIC_SERVICES,
    READ_ONLY_DOMAINS,
)
from .serializer import entity_domain, is_read_only, serialize_entity, unavailable_entity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


class CommandError(Exception):
    """Structured error returned to the proxy as a JSON-RPC error response."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CleanCommand:
    """Validated command ready to be passed to hass.services.async_call."""

    entity_id: str
    domain: str
    service: str
    service_data: dict[str, Any]


def sanitize_service_data(service_data: Any) -> dict[str, Any]:
    """Strip target-selection keys so a command can only ever affect its own entity."""
    if service_data is None:
        return {}
    if not isinstance(service_data, Mapping):
        raise CommandError("INVALID_PAYLOAD", "serviceData must be an object")
    return {key: value for key, value in service_data.items() if key not in FORBIDDEN_SERVICE_DATA_KEYS}


def validate_command(
    payload: Mapping[str, Any] | Any,
    exposed_entities: Iterable[str],
    read_only_entities: Iterable[str],
    has_service: Callable[[str, str], bool] | None = None,
) -> CleanCommand:
    """Apply the allowlist, read-only, domain, service and serviceData checks."""
    if not isinstance(payload, Mapping):
        raise CommandError("INVALID_PAYLOAD", "Command payload must be an object")

    entity_id = payload.get("entityId")
    exposed = set(exposed_entities)
    read_only = set(read_only_entities)

    # 1. Entity must be a non-empty allowlisted string.
    if not isinstance(entity_id, str) or not entity_id or entity_id not in exposed:
        raise CommandError("ENTITY_NOT_ALLOWED", f"Entity {entity_id} is not in the allowlist")

    # 2. Explicitly read-only entities and sensor-like domains can never be controlled.
    if is_read_only(entity_id, read_only):
        raise CommandError("ENTITY_READ_ONLY", f"Entity {entity_id} is read-only")

    domain = payload.get("domain")
    service = payload.get("service")
    if not isinstance(domain, str) or not domain or not isinstance(service, str) or not service:
        raise CommandError("SERVICE_NOT_ALLOWED", f"Service {domain}.{service} is not allowed")

    # 3. Domain must match the entity's own domain (no homeassistant.restart and friends).
    entity_own_domain = entity_domain(entity_id)
    if entity_own_domain in READ_ONLY_DOMAINS:
        raise CommandError("ENTITY_READ_ONLY", f"Entity {entity_id} is read-only")
    if domain != entity_own_domain:
        raise CommandError(
            "SERVICE_NOT_ALLOWED",
            f"Service {domain}.{service} is not allowed for {entity_id}",
        )

    # 4. Per-domain service allowlist; exotic domains may only toggle if the service exists.
    allowed = ALLOWED_SERVICES.get(domain)
    if allowed is not None:
        if service not in allowed:
            raise CommandError("SERVICE_NOT_ALLOWED", f"Service {domain}.{service} is not allowed")
    else:
        if service not in GENERIC_SERVICES:
            raise CommandError("SERVICE_NOT_ALLOWED", f"Service {domain}.{service} is not allowed")
        if has_service is not None and not has_service(domain, service):
            raise CommandError("SERVICE_NOT_ALLOWED", f"Service {domain}.{service} is not available")

    # 5. Sanitize serviceData so it cannot retarget another entity, area, device or label.
    service_data = sanitize_service_data(payload.get("serviceData"))
    return CleanCommand(entity_id=entity_id, domain=domain, service=service, service_data=service_data)


async def execute_command(
    hass: "HomeAssistant",
    payload: Mapping[str, Any] | Any,
    exposed_entities: Iterable[str],
    read_only_entities: Iterable[str],
) -> dict[str, Any]:
    """Validate, execute on exactly one entity and return its refreshed serialized state."""
    exposed = list(exposed_entities)
    read_only = list(read_only_entities)
    has_service = getattr(getattr(hass, "services", None), "has_service", None)
    command = validate_command(payload, exposed, read_only, has_service=has_service)

    call_data: dict[str, Any] = {**command.service_data, "entity_id": command.entity_id}
    try:
        await hass.services.async_call(
            command.domain,
            command.service,
            call_data,
            blocking=True,
        )
    except Exception as err:  # noqa: BLE001 - surface service failures to the proxy
        raise CommandError(
            "SERVICE_CALL_FAILED",
            f"Failed to call {command.domain}.{command.service}: {err}",
        ) from err

    entity = serialize_entity(hass, command.entity_id, read_only)
    if entity is None:
        entity = unavailable_entity(hass, command.entity_id, read_only)
    return {"entity": entity}
