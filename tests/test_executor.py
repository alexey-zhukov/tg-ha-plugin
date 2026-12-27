"""Tests for the five-step command validation and sanitization."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.tg_ha_tunnel import executor  # noqa: E402
from custom_components.tg_ha_tunnel.executor import (  # noqa: E402
    CommandError,
    execute_command,
    sanitize_service_data,
    validate_command,
)
from tests.fakes import FakeHass, FakeServices, FakeState, FakeStates  # noqa: E402

EXPOSED = [
    "light.kitchen",
    "switch.kettle",
    "sensor.temperature",
    "lock.front_door",
    "cover.gate",
    "climate.living_room",
    "button.doorbell",
    "exotic.widget",
    "input_boolean.guest_mode",
]
READ_ONLY = ["switch.kettle"]


def command(**overrides):
    payload = {
        "entityId": "light.kitchen",
        "domain": "light",
        "service": "turn_on",
        "serviceData": {"brightness_pct": 80},
    }
    payload.update(overrides)
    return payload


class ValidateCommandTests(unittest.TestCase):
    def assert_error(self, code, payload, exposed=EXPOSED, read_only=READ_ONLY, has_service=None):
        with self.assertRaises(CommandError) as ctx:
            validate_command(payload, exposed, read_only, has_service=has_service)
        self.assertEqual(ctx.exception.code, code)
        self.assertTrue(ctx.exception.message)

    def test_allowed_command_and_service_data_sanitization(self):
        clean = validate_command(
            command(
                serviceData={
                    "brightness_pct": 80,
                    "transition": 2,
                    "entity_id": "lock.front_door",
                    "device_id": "device-1",
                    "area_id": "kitchen",
                    "label_id": "all",
                    "floor_id": "first",
                }
            ),
            EXPOSED,
            READ_ONLY,
        )
        self.assertEqual(clean.entity_id, "light.kitchen")
        self.assertEqual(clean.domain, "light")
        self.assertEqual(clean.service, "turn_on")
        self.assertEqual(clean.service_data, {"brightness_pct": 80, "transition": 2})

    def test_entity_outside_allowlist_is_rejected(self):
        self.assert_error("ENTITY_NOT_ALLOWED", command(entityId="light.other"))
        self.assert_error("ENTITY_NOT_ALLOWED", command(entityId=""))
        self.assert_error("ENTITY_NOT_ALLOWED", command(entityId=None))
        self.assert_error("ENTITY_NOT_ALLOWED", command(entityId=123))
        self.assert_error(
            "ENTITY_NOT_ALLOWED",
            command(entityId="light.kitchen "),
        )

    def test_explicit_read_only_entity_is_rejected(self):
        self.assert_error(
            "ENTITY_READ_ONLY",
            command(entityId="switch.kettle", domain="switch", service="turn_on"),
        )
        self.assert_error(
            "ENTITY_READ_ONLY",
            command(entityId="switch.kettle", domain="switch", service="toggle"),
        )

    def test_sensor_domains_are_always_read_only(self):
        self.assert_error(
            "ENTITY_READ_ONLY",
            command(entityId="sensor.temperature", domain="sensor", service="turn_on"),
            read_only=[],
        )

    def test_cross_domain_escalation_is_rejected(self):
        self.assert_error(
            "SERVICE_NOT_ALLOWED",
            command(entityId="light.kitchen", domain="homeassistant", service="restart"),
        )
        self.assert_error(
            "SERVICE_NOT_ALLOWED",
            command(entityId="light.kitchen", domain="homeassistant", service="stop"),
        )
        self.assert_error(
            "SERVICE_NOT_ALLOWED",
            command(entityId="light.kitchen", domain="lock", service="unlock"),
        )
        self.assert_error(
            "SERVICE_NOT_ALLOWED",
            command(entityId="cover.gate", domain="light", service="turn_on"),
        )

    def test_services_outside_domain_allowlist_are_rejected(self):
        self.assert_error("SERVICE_NOT_ALLOWED", command(service="restart"))
        self.assert_error("SERVICE_NOT_ALLOWED", command(service="set_value"))
        self.assert_error("SERVICE_NOT_ALLOWED", command(service=""))
        self.assert_error("SERVICE_NOT_ALLOWED", command(service=None))
        self.assert_error(
            "SERVICE_NOT_ALLOWED",
            command(entityId="lock.front_door", domain="lock", service="turn_on"),
        )
        self.assert_error(
            "SERVICE_NOT_ALLOWED",
            command(entityId="button.doorbell", domain="button", service="turn_on"),
        )

    def test_domain_specific_services_are_allowed(self):
        cases = [
            ("cover.gate", "cover", "open_cover"),
            ("cover.gate", "cover", "set_cover_position"),
            ("lock.front_door", "lock", "unlock"),
            ("climate.living_room", "climate", "set_temperature"),
            ("button.doorbell", "button", "press"),
            ("input_boolean.guest_mode", "input_boolean", "turn_off"),
        ]
        for entity_id, domain, service in cases:
            with self.subTest(service=f"{domain}.{service}"):
                clean = validate_command(
                    {"entityId": entity_id, "domain": domain, "service": service, "serviceData": {}},
                    EXPOSED,
                    READ_ONLY,
                )
                self.assertEqual((clean.entity_id, clean.domain, clean.service), (entity_id, domain, service))

    def test_exotic_domain_allows_generic_services_only_when_available(self):
        payload = {"entityId": "exotic.widget", "domain": "exotic", "service": "turn_on"}
        clean = validate_command(payload, EXPOSED, READ_ONLY, has_service=lambda d, s: True)
        self.assertEqual(clean.service, "turn_on")

        self.assert_error(
            "SERVICE_NOT_ALLOWED",
            payload,
            has_service=lambda d, s: False,
        )
        self.assert_error(
            "SERVICE_NOT_ALLOWED",
            {"entityId": "exotic.widget", "domain": "exotic", "service": "set_value"},
            has_service=lambda d, s: True,
        )
        # A caller that checks availability must see the exact requested service.
        seen = []

        def has_service(domain, service):
            seen.append((domain, service))
            return True

        validate_command(payload, EXPOSED, READ_ONLY, has_service=has_service)
        self.assertEqual(seen, [("exotic", "turn_on")])

    def test_invalid_payloads_and_service_data(self):
        self.assert_error("INVALID_PAYLOAD", "not-a-dict")
        self.assert_error("INVALID_PAYLOAD", None)
        self.assert_error("INVALID_PAYLOAD", command(serviceData=["brightness"]))
        self.assert_error("INVALID_PAYLOAD", command(serviceData="brightness=80"))
        self.assertEqual(sanitize_service_data(None), {})
        self.assertEqual(
            sanitize_service_data({"entity_id": "x.y", "area_id": "a", "value": 5}),
            {"value": 5},
        )
        with self.assertRaises(CommandError) as ctx:
            sanitize_service_data(42)
        self.assertEqual(ctx.exception.code, "INVALID_PAYLOAD")


class ExecuteCommandTests(unittest.IsolatedAsyncioTestCase):
    def build_hass(self, *, with_states: bool = True, update_states: bool = True):
        states = FakeStates()
        if with_states:
            states.set(
                "light.kitchen",
                FakeState(
                    "light.kitchen",
                    "off",
                    {"friendly_name": "Люстра", "brightness": 204, "entity_picture": "/x.png"},
                    name="Люстра в гостиной",
                ),
            )
            states.set("sensor.temperature", FakeState("sensor.temperature", "21.5", {"unit_of_measurement": "°C"}))
        services = FakeServices(states, {("light", "turn_on")}, update_states=update_states)
        return FakeHass(states, services)

    async def test_service_call_targets_exactly_one_entity_with_sanitized_data(self):
        hass = self.build_hass()
        result = await execute_command(
            hass,
            command(
                serviceData={
                    "brightness_pct": 80,
                    "entity_id": "lock.front_door",
                    "device_id": "dev-1",
                    "area_id": "kitchen",
                }
            ),
            EXPOSED,
            READ_ONLY,
        )
        self.assertEqual(
            hass.services.calls,
            [("light", "turn_on", {"brightness_pct": 80, "entity_id": "light.kitchen"}, True)],
        )
        entity = result["entity"]
        self.assertEqual(entity["entityId"], "light.kitchen")
        self.assertEqual(entity["state"], "on")
        self.assertFalse(entity["readOnly"])
        self.assertEqual(entity["name"], "Люстра в гостиной")
        self.assertEqual(entity["attributes"], {"brightness": 204})
        self.assertNotIn("entity_picture", entity["attributes"])

    async def test_blocked_commands_never_reach_hass_services(self):
        hass = self.build_hass()
        blocked = [
            (command(entityId="light.secret"), "ENTITY_NOT_ALLOWED"),
            (command(entityId="switch.kettle", domain="switch", service="turn_on"), "ENTITY_READ_ONLY"),
            (
                command(entityId="sensor.temperature", domain="sensor", service="turn_on"),
                "ENTITY_READ_ONLY",
            ),
            (
                command(entityId="light.kitchen", domain="homeassistant", service="restart"),
                "SERVICE_NOT_ALLOWED",
            ),
            (
                command(entityId="light.kitchen", domain="light", service="restart"),
                "SERVICE_NOT_ALLOWED",
            ),
        ]
        for payload, expected_code in blocked:
            with self.subTest(payload=payload, expected=expected_code):
                with self.assertRaises(CommandError) as ctx:
                    await execute_command(hass, payload, EXPOSED, READ_ONLY)
                self.assertEqual(ctx.exception.code, expected_code)
        self.assertEqual(hass.services.calls, [])

    async def test_service_failure_becomes_structured_error(self):
        hass = self.build_hass()
        hass.services.fail_with = RuntimeError("device offline")
        with self.assertRaises(CommandError) as ctx:
            await execute_command(hass, command(), EXPOSED, READ_ONLY)
        self.assertEqual(ctx.exception.code, "SERVICE_CALL_FAILED")
        self.assertIn("device offline", ctx.exception.message)

    async def test_missing_state_after_call_yields_unavailable_entity(self):
        hass = self.build_hass(with_states=False, update_states=False)
        result = await execute_command(hass, command(), EXPOSED, READ_ONLY)
        entity = result["entity"]
        self.assertEqual(entity["entityId"], "light.kitchen")
        self.assertEqual(entity["state"], "unavailable")
        self.assertEqual(entity["areaName"], None)
        self.assertEqual(entity["attributes"], {})
        self.assertEqual(len(hass.services.calls), 1)

    def test_module_exports(self):
        self.assertIs(executor.validate_command, validate_command)


if __name__ == "__main__":
    unittest.main()
