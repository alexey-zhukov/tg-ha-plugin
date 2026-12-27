"""Tests for entity serialization, read-only detection and area resolution."""

from __future__ import annotations

import sys
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.tg_ha_tunnel import serializer  # noqa: E402
from custom_components.tg_ha_tunnel.serializer import (  # noqa: E402
    build_entity_payload,
    collect_entities,
    compact_attributes,
    format_timestamp,
    is_read_only,
    serialize_entity,
)
from tests.fakes import FakeHass, FakeState, FakeStates  # noqa: E402


class CompactAttributesTests(unittest.TestCase):
    def test_keeps_only_allowlisted_present_non_none_values(self):
        attributes = {
            "friendly_name": "Люстра",
            "entity_picture": "/api/camera_proxy/camera.x",
            "forecast": [{"temperature": 20}] * 100,
            "access_token": "secret",
            "brightness": 204,
            "brightness_pct": None,
            "supported_color_modes": ["color_temp", "rgb"],
            "is_volume_muted": False,
            "temperature": 21.5,
            "available_modes": ["auto", "low"],
            "battery_level": 42,
            "action": "humidifying",
            "oscillating": False,
            "direction": "forward",
            "message": "Встреча",
            "start_time": "10:00",
            "all_day": False,
            "wind_speed": 5.2,
            "wind_speed_unit": "km/h",
            "pressure": 1012,
            "pressure_unit": "hPa",
            "unknown_custom": "x",
        }
        self.assertEqual(
            compact_attributes(attributes),
            {
                "supported_color_modes": ["color_temp", "rgb"],
                "brightness": 204,
                "is_volume_muted": False,
                "temperature": 21.5,
                "oscillating": False,
                "direction": "forward",
                "available_modes": ["auto", "low"],
                "action": "humidifying",
                "battery_level": 42,
                "message": "Встреча",
                "start_time": "10:00",
                "all_day": False,
                "wind_speed": 5.2,
                "wind_speed_unit": "km/h",
                "pressure": 1012,
                "pressure_unit": "hPa",
            },
        )

    def test_empty_and_none(self):
        self.assertEqual(compact_attributes(None), {})
        self.assertEqual(compact_attributes({}), {})
        self.assertEqual(compact_attributes({"brightness": 0}), {"brightness": 0})


class ReadOnlyTests(unittest.TestCase):
    def test_explicit_list_and_sensor_domains(self):
        self.assertTrue(is_read_only("light.kitchen", ["light.kitchen"]))
        self.assertFalse(is_read_only("light.kitchen", []))
        for entity_id in (
            "sensor.temperature",
            "binary_sensor.door",
            "weather.home",
            "sun.sun",
            "person.alex",
            "device_tracker.phone",
            "event.doorbell",
            "calendar.family",
            "air_quality.kitchen",
        ):
            with self.subTest(entity_id=entity_id):
                self.assertTrue(is_read_only(entity_id, []))
                self.assertTrue(is_read_only(entity_id, [entity_id]))
        self.assertFalse(is_read_only("switch.kettle", []))
        self.assertFalse(is_read_only("climate.living_room", []))


class TimestampTests(unittest.TestCase):
    def test_utc_and_naive_timestamps(self):
        aware = datetime(2026, 12, 27, 13, 58, 10, 123000, tzinfo=timezone.utc)
        self.assertEqual(format_timestamp(aware), "2026-12-27T13:58:10.123000Z")
        naive = datetime(2026, 12, 27, 13, 58, 10)
        self.assertEqual(format_timestamp(naive), "2026-12-27T13:58:10Z")
        self.assertIsNone(format_timestamp(None))


class BuildEntityPayloadTests(unittest.TestCase):
    def make_hass(self):
        states = FakeStates(
            {
                "light.living_room": FakeState(
                    "light.living_room",
                    "on",
                    {
                        "friendly_name": "Люстра в гостиной",
                        "brightness": 204,
                        "supported_color_modes": ["color_temp", "rgb"],
                        "entity_picture": "/local/light.png",
                        "forecast": [1, 2, 3],
                    },
                    last_changed=datetime(2026, 12, 27, 11, 58, 10, tzinfo=timezone.utc),
                    name="Люстра в гостиной",
                ),
                "sensor.temperature": FakeState(
                    "sensor.temperature",
                    "21.5",
                    {"unit_of_measurement": "°C", "device_class": "temperature"},
                ),
            }
        )
        return FakeHass(states)

    def test_light_payload_shape(self):
        hass = self.make_hass()
        payload = serialize_entity(hass, "light.living_room", [])
        self.assertEqual(
            set(payload.keys()),
            {"entityId", "domain", "name", "areaName", "state", "readOnly", "lastChanged", "attributes"},
        )
        self.assertEqual(payload["entityId"], "light.living_room")
        self.assertEqual(payload["domain"], "light")
        self.assertEqual(payload["name"], "Люстра в гостиной")
        self.assertIsNone(payload["areaName"])
        self.assertEqual(payload["state"], "on")
        self.assertFalse(payload["readOnly"])
        self.assertEqual(payload["lastChanged"], "2026-12-27T11:58:10Z")
        self.assertEqual(payload["attributes"], {"supported_color_modes": ["color_temp", "rgb"], "brightness": 204})
        self.assertNotIn("entity_picture", payload["attributes"])
        self.assertNotIn("forecast", payload["attributes"])

    def test_name_fallbacks(self):
        state = FakeState("switch.kettle", "off", {"friendly_name": "Чайник"})
        payload = build_entity_payload(FakeHass(), "switch.kettle", state, [])
        self.assertEqual(payload["name"], "Чайник")

        state_without_name = FakeState("switch.kettle", "off", {})
        payload = build_entity_payload(FakeHass(), "switch.kettle", state_without_name, [])
        self.assertEqual(payload["name"], "switch.kettle")

    def test_collect_entities_preserves_order_and_keeps_missing_as_unavailable(self):
        hass = self.make_hass()
        entities = collect_entities(
            hass,
            ["sensor.temperature", "light.missing", "light.living_room"],
            ["sensor.temperature"],
        )
        self.assertEqual(
            [e["entityId"] for e in entities],
            ["sensor.temperature", "light.missing", "light.living_room"],
        )
        self.assertTrue(entities[0]["readOnly"])
        self.assertEqual(entities[0]["state"], "21.5")
        self.assertEqual(entities[0]["attributes"], {"device_class": "temperature", "unit_of_measurement": "°C"})
        missing = entities[1]
        self.assertEqual(missing["state"], "unavailable")
        self.assertEqual(missing["domain"], "light")
        self.assertEqual(missing["name"], "light.missing")
        self.assertIsNone(missing["areaName"])
        self.assertIsNone(missing["lastChanged"])
        self.assertFalse(missing["readOnly"])
        self.assertEqual(missing["attributes"], {})
        self.assertFalse(entities[2]["readOnly"])
        self.assertIsNone(serialize_entity(hass, "light.missing", []))


class AreaResolutionTests(unittest.TestCase):
    def make_registry_modules(self, entities, devices, areas):
        class Registry:
            def __init__(self, mapping):
                self.mapping = mapping

            def async_get(self, key):
                return self.mapping.get(key)

            def async_get_area(self, key):
                return self.mapping.get(key)

        def make_module(name):
            return types.ModuleType(name)

        ha = make_module("homeassistant")
        helpers = make_module("homeassistant.helpers")
        ha.helpers = helpers
        entity_registry = make_module("homeassistant.helpers.entity_registry")
        device_registry = make_module("homeassistant.helpers.device_registry")
        area_registry = make_module("homeassistant.helpers.area_registry")
        helpers.entity_registry = entity_registry
        helpers.device_registry = device_registry
        helpers.area_registry = area_registry

        for module, mapping in (
            (entity_registry, entities),
            (device_registry, devices),
            (area_registry, areas),
        ):
            registry = Registry(mapping)
            module.async_get = lambda hass, _registry=registry: _registry
        return {
            "homeassistant": ha,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.entity_registry": entity_registry,
            "homeassistant.helpers.device_registry": device_registry,
            "homeassistant.helpers.area_registry": area_registry,
        }

    def test_area_from_entity_registry_then_device_registry(self):
        entities = {
            "light.direct": SimpleNamespace(area_id="living", device_id="dev-1"),
            "light.via_device": SimpleNamespace(area_id=None, device_id="dev-2"),
            "light.no_device": SimpleNamespace(area_id=None, device_id=None),
            "light.orphan_device": SimpleNamespace(area_id=None, device_id="dev-missing"),
            "light.unknown_area": SimpleNamespace(area_id="area-missing", device_id=None),
        }
        devices = {
            "dev-1": SimpleNamespace(area_id="bedroom"),
            "dev-2": SimpleNamespace(area_id="bedroom"),
        }
        areas = {
            "living": SimpleNamespace(name="Гостиная"),
            "bedroom": SimpleNamespace(name="Спальня"),
        }
        modules = self.make_registry_modules(entities, devices, areas)
        with patch.dict(sys.modules, modules):
            payload = build_entity_payload(
                FakeHass(), "light.direct", FakeState("light.direct", "on"), []
            )
            self.assertEqual(payload["areaName"], "Гостиная")
            payload = build_entity_payload(
                FakeHass(), "light.via_device", FakeState("light.via_device", "on"), []
            )
            self.assertEqual(payload["areaName"], "Спальня")
            for entity_id in ("light.no_device", "light.orphan_device", "light.unknown_area", "light.unregistered"):
                with self.subTest(entity_id=entity_id):
                    payload = build_entity_payload(
                        FakeHass(), entity_id, FakeState(entity_id, "on"), []
                    )
                    self.assertIsNone(payload["areaName"])

    def test_unavailable_entity_takes_name_and_area_from_registries(self):
        entities = {
            "light.registered": SimpleNamespace(
                area_id="living", device_id=None, name="Лампа в ремонте", original_name="Ceiling light"
            ),
            "light.original_only": SimpleNamespace(
                area_id=None, device_id="dev-2", name=None, original_name="Настенная лампа"
            ),
        }
        devices = {"dev-2": SimpleNamespace(area_id="bedroom")}
        areas = {
            "living": SimpleNamespace(name="Гостиная"),
            "bedroom": SimpleNamespace(name="Спальня"),
        }
        modules = self.make_registry_modules(entities, devices, areas)
        with patch.dict(sys.modules, modules):
            registered = serializer.unavailable_entity(
                FakeHass(), "light.registered", ["light.registered"]
            )
            self.assertEqual(registered["name"], "Лампа в ремонте")
            self.assertEqual(registered["areaName"], "Гостиная")
            self.assertEqual(registered["state"], "unavailable")
            self.assertTrue(registered["readOnly"])
            self.assertEqual(registered["attributes"], {})

            original_only = serializer.unavailable_entity(FakeHass(), "light.original_only", [])
            self.assertEqual(original_only["name"], "Настенная лампа")
            self.assertEqual(original_only["areaName"], "Спальня")
            self.assertFalse(original_only["readOnly"])

            unregistered = serializer.unavailable_entity(FakeHass(), "light.unregistered", [])
            self.assertEqual(unregistered["name"], "light.unregistered")
            self.assertIsNone(unregistered["areaName"])

    def test_registry_failure_falls_back_to_none(self):
        # Without Home Assistant installed the lazy import fails and areaName stays empty.
        self.assertIsNone(serializer._resolve_area_name(FakeHass(), "light.kitchen"))


if __name__ == "__main__":
    unittest.main()
