"""Small Home Assistant fakes used by the unit tests (no HA install required)."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@dataclass
class FakeState:
    entity_id: str
    state: str
    attributes: dict[str, Any] = field(default_factory=dict)
    last_changed: datetime = field(
        default_factory=lambda: datetime(2026, 12, 27, 11, 58, 10, tzinfo=timezone.utc)
    )
    name: str | None = None

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]


class FakeStates:
    def __init__(self, states: dict[str, FakeState] | None = None) -> None:
        self._states: dict[str, FakeState] = dict(states or {})

    def get(self, entity_id: str) -> FakeState | None:
        return self._states.get(entity_id)

    def set(self, entity_id: str, state: FakeState) -> None:
        self._states[entity_id] = state


class FakeServices:
    def __init__(
        self,
        states: FakeStates | None = None,
        available: set[tuple[str, str]] | None = None,
        *,
        update_states: bool = True,
    ) -> None:
        self.states = states
        self.available = set(available or set())
        self.update_states = update_states
        self.calls: list[tuple[str, str, dict[str, Any], bool]] = []
        self.fail_with: Exception | None = None

    def has_service(self, domain: str, service: str) -> bool:
        return (domain, service) in self.available

    async def async_call(
        self,
        domain: str,
        service: str,
        data: dict[str, Any],
        blocking: bool = False,
    ) -> None:
        self.calls.append((domain, service, dict(data), blocking))
        if self.fail_with is not None:
            raise self.fail_with
        entity_id = data.get("entity_id")
        if self.update_states and self.states is not None and isinstance(entity_id, str):
            old = self.states.get(entity_id)
            attributes = dict(old.attributes) if old is not None else {}
            if service in ("turn_off", "close_cover", "close_valve", "lock"):
                new_state = "off" if service == "turn_off" else "closed"
                if service == "lock":
                    new_state = "locked"
            elif service == "unlock":
                new_state = "unlocked"
            else:
                new_state = "on"
            self.states.set(entity_id, FakeState(entity_id, new_state, attributes, name=old.name if old else None))


class FakeHass:
    def __init__(self, states: FakeStates | None = None, services: FakeServices | None = None) -> None:
        self.states = states or FakeStates()
        self.services = services or FakeServices(self.states)
        self.data: dict[str, Any] = {}


class FakeEntry:
    def __init__(
        self,
        proxy_url: str,
        tunnel_token: str,
        *,
        options: dict[str, Any] | None = None,
    ) -> None:
        self.data = {"proxy_url": proxy_url, "tunnel_token": tunnel_token}
        self.options = dict(options or {})
        self.reauth_calls: list[Any] = []

    def async_start_reauth(self, hass: Any) -> None:
        self.reauth_calls.append(hass)
