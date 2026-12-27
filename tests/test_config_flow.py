"""Tests for config_flow, reauth and options flow using lightweight Home Assistant stubs."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_UNSET = object()


def _install_fake_homeassistant():
    ha = types.ModuleType("homeassistant")
    ha.__path__ = []
    config_entries = types.ModuleType("homeassistant.config_entries")
    core = types.ModuleType("homeassistant.core")
    data_entry_flow = types.ModuleType("homeassistant.data_entry_flow")
    helpers = types.ModuleType("homeassistant.helpers")
    helpers.__path__ = []
    selector = types.ModuleType("homeassistant.helpers.selector")
    voluptuous = types.ModuleType("voluptuous")

    entries: dict = {}
    existing_unique_ids: set = set()

    class AbortFlow(Exception):
        def __init__(self, reason: str) -> None:
            super().__init__(reason)
            self.reason = reason

    class ConfigEntry:
        def __init__(self, entry_id, unique_id, data=None, options=None, title=""):
            self.entry_id = entry_id
            self.unique_id = unique_id
            self.data = dict(data or {})
            self.options = dict(options or {})
            self.title = title

    class FakeConfigEntriesManager:
        def async_get_entry(self, entry_id):
            return entries.get(entry_id)

    class FakeHass:
        def __init__(self):
            self.config_entries = FakeConfigEntriesManager()

    def show_form(*, step_id, data_schema=None, errors=None, description_placeholders=None):
        return {
            "type": "form",
            "step_id": step_id,
            "data_schema": data_schema,
            "errors": dict(errors or {}),
            "description_placeholders": dict(description_placeholders or {}),
        }

    class ConfigFlow:
        def __init_subclass__(cls, domain=None, **kwargs):
            super().__init_subclass__(**kwargs)
            cls.domain = domain

        @property
        def hass(self):
            if not hasattr(self, "_fake_hass"):
                self._fake_hass = FakeHass()
            return self._fake_hass

        async def async_set_unique_id(self, unique_id):
            self._unique_id = unique_id

        def _abort_if_unique_id_configured(self):
            if self._unique_id in existing_unique_ids:
                raise AbortFlow("already_configured")

        def async_show_form(self, *, step_id, data_schema=None, errors=None, description_placeholders=None):
            return show_form(
                step_id=step_id,
                data_schema=data_schema,
                errors=errors,
                description_placeholders=description_placeholders,
            )

        def async_create_entry(self, *, title, data=None, options=None):
            return {"type": "create_entry", "title": title, "data": data, "options": options}

        def async_abort(self, reason):
            return {"type": "abort", "reason": reason}

        def async_update_reload_and_abort(self, entry, *, data=None, **kwargs):
            return {"type": "abort", "reason": "reauth_successful", "entry": entry, "data": data}

    class OptionsFlow:
        def __init__(self):
            self._config_entry = None

        @property
        def hass(self):
            if not hasattr(self, "_fake_hass"):
                self._fake_hass = FakeHass()
            return self._fake_hass

        @property
        def config_entry(self):
            return self._config_entry

        def async_show_form(self, *, step_id, data_schema=None, errors=None, description_placeholders=None):
            return show_form(
                step_id=step_id,
                data_schema=data_schema,
                errors=errors,
                description_placeholders=description_placeholders,
            )

        def async_create_entry(self, *, title, data=None):
            return {"type": "create_entry", "title": title, "data": data}

    class EntitySelectorConfig:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class EntitySelector:
        def __init__(self, config=None):
            self.config = config

    class TextSelectorType:
        URL = "url"
        PASSWORD = "password"

    class TextSelectorConfig:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class TextSelector:
        def __init__(self, config=None):
            self.config = config

    class _Marker:
        def __init__(self, key, default=_UNSET):
            self.key = key
            self.default = default
            self.has_default = default is not _UNSET

    class Schema:
        def __init__(self, schema):
            self.schema = dict(schema)

    def required(key, default=_UNSET):
        return _Marker(key, default)

    config_entries.ConfigEntry = ConfigEntry
    config_entries.ConfigFlow = ConfigFlow
    config_entries.OptionsFlow = OptionsFlow
    config_entries.AbortFlow = AbortFlow
    config_entries.entries = entries
    config_entries.existing_unique_ids = existing_unique_ids
    core.callback = lambda func: func
    data_entry_flow.FlowResult = dict
    selector.EntitySelector = EntitySelector
    selector.EntitySelectorConfig = EntitySelectorConfig
    selector.TextSelector = TextSelector
    selector.TextSelectorConfig = TextSelectorConfig
    selector.TextSelectorType = TextSelectorType
    voluptuous.Schema = Schema
    voluptuous.Required = required
    voluptuous.Optional = required

    ha.config_entries = config_entries
    ha.core = core
    ha.data_entry_flow = data_entry_flow
    ha.helpers = helpers
    helpers.selector = selector

    modules = {
        "homeassistant": ha,
        "homeassistant.config_entries": config_entries,
        "homeassistant.core": core,
        "homeassistant.data_entry_flow": data_entry_flow,
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.selector": selector,
        "voluptuous": voluptuous,
    }
    handles = SimpleNamespace(
        entries=entries,
        existing_unique_ids=existing_unique_ids,
        ConfigEntry=ConfigEntry,
        AbortFlow=AbortFlow,
        EntitySelector=EntitySelector,
        EntitySelectorConfig=EntitySelectorConfig,
        TextSelector=TextSelector,
        TextSelectorConfig=TextSelectorConfig,
        TextSelectorType=TextSelectorType,
        Schema=Schema,
    )
    return modules, handles


_FAKE_MODULES, FAKE = _install_fake_homeassistant()
_ORIGINAL_MODULES = {name: sys.modules.get(name) for name in _FAKE_MODULES}
sys.modules.update(_FAKE_MODULES)
try:
    from custom_components.tg_ha_tunnel import config_flow
    from custom_components.tg_ha_tunnel.tunnel import TunnelAuthError, TunnelConnectionError
finally:
    for _name, _original in _ORIGINAL_MODULES.items():
        if _original is None:
            sys.modules.pop(_name, None)
        else:
            sys.modules[_name] = _original


def schema_fields(data_schema):
    return {marker.key: (marker, field) for marker, field in data_schema.schema.items()}


class ConfigFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FAKE.entries.clear()
        FAKE.existing_unique_ids.clear()
        patcher = patch.object(
            config_flow,
            "verify_tunnel_token",
            new=AsyncMock(return_value={"homeId": "home-1", "homeName": "Квартира"}),
        )
        self.verify = patcher.start()
        self.addCleanup(patcher.stop)

    def make_entry(self, **overrides):
        values = {
            "entry_id": "entry-1",
            "unique_id": "home-1",
            "data": {"proxy_url": "https://old.example.com", "tunnel_token": "hat_old"},
            "options": {"exposed_entities": ["light.keep"], "read_only_entities": []},
            "title": "Квартира",
        }
        values.update(overrides)
        return FAKE.ConfigEntry(**values)

    def test_normalize_options_deduplicates_and_limits_read_only_to_exposed(self):
        result = config_flow.normalize_options(
            {
                "exposed_entities": ["light.a", "light.a", "sensor.b", "", None, "light.c"],
                "read_only_entities": ["sensor.b", "light.not_exposed", "sensor.b", "light.c"],
            }
        )
        self.assertEqual(
            result,
            {
                "exposed_entities": ["light.a", "sensor.b", "light.c"],
                "read_only_entities": ["sensor.b", "light.c"],
            },
        )
        self.assertEqual(
            config_flow.normalize_options({}),
            {"exposed_entities": [], "read_only_entities": []},
        )

    async def test_user_flow_verifies_token_then_creates_entry_with_allowlist(self):
        flow = config_flow.TgHaTunnelConfigFlow()
        form = await flow.async_step_user()
        self.assertEqual(form["type"], "form")
        self.assertEqual(form["step_id"], "user")
        fields = schema_fields(form["data_schema"])
        self.assertEqual(set(fields), {"proxy_url", "tunnel_token"})
        proxy_marker, proxy_selector = fields["proxy_url"]
        self.assertEqual(proxy_marker.default, config_flow.DEFAULT_PROXY_URL)
        self.assertIsInstance(proxy_selector, FAKE.TextSelector)
        self.assertEqual(proxy_selector.config.kwargs["type"], FAKE.TextSelectorType.URL)
        token_selector = fields["tunnel_token"][1]
        self.assertEqual(token_selector.config.kwargs["type"], FAKE.TextSelectorType.PASSWORD)

        entities_form = await flow.async_step_user(
            {"proxy_url": "https://Proxy.Example.com/", "tunnel_token": "  hat_secret  "}
        )
        self.verify.assert_awaited_once_with(flow.hass, "https://proxy.example.com", "hat_secret")
        self.assertEqual(flow._unique_id, "home-1")
        self.assertEqual(entities_form["type"], "form")
        self.assertEqual(entities_form["step_id"], "entities")
        self.assertEqual(entities_form["description_placeholders"], {"home_name": "Квартира"})
        fields = schema_fields(entities_form["data_schema"])
        self.assertEqual(set(fields), {"exposed_entities", "read_only_entities"})
        for key in ("exposed_entities", "read_only_entities"):
            marker, selector = fields[key]
            self.assertEqual(marker.default, [])
            self.assertIsInstance(selector, FAKE.EntitySelector)
            self.assertTrue(selector.config.kwargs["multiple"])

        entry = await flow.async_step_entities(
            {
                "exposed_entities": ["light.a", "sensor.b", "light.a"],
                "read_only_entities": ["sensor.b", "sensor.b", "light.unknown"],
            }
        )
        self.assertEqual(entry["type"], "create_entry")
        self.assertEqual(entry["title"], "Квартира")
        self.assertEqual(
            entry["data"],
            {"proxy_url": "https://proxy.example.com", "tunnel_token": "hat_secret"},
        )
        self.assertEqual(
            entry["options"],
            {"exposed_entities": ["light.a", "sensor.b"], "read_only_entities": ["sensor.b"]},
        )

    async def test_user_flow_reports_auth_connection_and_validation_errors(self):
        flow = config_flow.TgHaTunnelConfigFlow()
        self.verify.side_effect = TunnelAuthError("bad token")
        form = await flow.async_step_user(
            {"proxy_url": "https://proxy.example.com", "tunnel_token": "hat_bad"}
        )
        self.assertEqual(form["errors"], {"base": "invalid_auth"})

        self.verify.side_effect = TunnelConnectionError("down")
        form = await flow.async_step_user(
            {"proxy_url": "https://proxy.example.com", "tunnel_token": "hat_any"}
        )
        self.assertEqual(form["errors"], {"base": "cannot_connect"})

        awaits_before = self.verify.await_count
        form = await flow.async_step_user(
            {"proxy_url": "not-a-url", "tunnel_token": "hat_any"}
        )
        self.assertEqual(form["errors"], {"base": "cannot_connect"})
        self.assertEqual(self.verify.await_count, awaits_before)

    async def test_user_flow_aborts_for_already_configured_home(self):
        FAKE.existing_unique_ids.add("home-dup")
        self.verify.return_value = {"homeId": "home-dup", "homeName": "Дубликат"}
        flow = config_flow.TgHaTunnelConfigFlow()

        with self.assertRaises(FAKE.AbortFlow) as ctx:
            await flow.async_step_user(
                {"proxy_url": "https://proxy.example.com", "tunnel_token": "hat_dup"}
            )
        self.assertEqual(ctx.exception.reason, "already_configured")

    async def test_reauth_allows_changing_proxy_url_and_reports_wrong_home(self):
        entry = self.make_entry()
        FAKE.entries[entry.entry_id] = entry
        flow = config_flow.TgHaTunnelConfigFlow()
        flow.context = {"entry_id": entry.entry_id}

        form = await flow.async_step_reauth(entry.data)
        self.assertEqual(form["step_id"], "reauth_confirm")
        fields = schema_fields(form["data_schema"])
        self.assertEqual(set(fields), {"proxy_url", "tunnel_token"})
        self.assertEqual(fields["proxy_url"][0].default, "https://old.example.com")
        self.assertEqual(form["description_placeholders"], {"proxy_url": "https://old.example.com"})

        # Token for another home must produce a dedicated error instead of invalid_auth.
        self.verify.return_value = {"homeId": "home-other", "homeName": "Другой дом"}
        form = await flow.async_step_reauth_confirm(
            {"proxy_url": "https://new.example.com/", "tunnel_token": "hat_other_home"}
        )
        self.assertEqual(form["errors"], {"base": "wrong_home"})
        self.verify.assert_awaited_with(flow.hass, "https://new.example.com", "hat_other_home")

        self.verify.side_effect = TunnelAuthError("bad")
        form = await flow.async_step_reauth_confirm(
            {"proxy_url": "https://new.example.com", "tunnel_token": "hat_bad"}
        )
        self.assertEqual(form["errors"], {"base": "invalid_auth"})

        self.verify.side_effect = TunnelConnectionError("down")
        form = await flow.async_step_reauth_confirm(
            {"proxy_url": "https://new.example.com", "tunnel_token": "hat_new"}
        )
        self.assertEqual(form["errors"], {"base": "cannot_connect"})

        awaits_before = self.verify.await_count
        form = await flow.async_step_reauth_confirm(
            {"proxy_url": "not-a-url", "tunnel_token": "hat_new"}
        )
        self.assertEqual(form["errors"], {"base": "cannot_connect"})
        self.assertEqual(self.verify.await_count, awaits_before)

        self.verify.side_effect = None
        self.verify.return_value = {"homeId": "home-1", "homeName": "Квартира"}
        result = await flow.async_step_reauth_confirm(
            {"proxy_url": "https://New.Example.com/", "tunnel_token": "  hat_new  "}
        )
        self.assertEqual(result["type"], "abort")
        self.assertEqual(result["reason"], "reauth_successful")
        self.assertIs(result["entry"], entry)
        self.assertEqual(
            result["data"],
            {"proxy_url": "https://new.example.com", "tunnel_token": "hat_new"},
        )
        self.assertEqual(result["entry"].options, entry.options)

    async def test_reauth_without_entry_aborts(self):
        flow = config_flow.TgHaTunnelConfigFlow()
        flow.context = {"entry_id": "missing"}
        result = await flow.async_step_reauth({})
        self.assertEqual(result, {"type": "abort", "reason": "reauth_failed"})

        result = await flow.async_step_reauth_confirm({"tunnel_token": "hat_x"})
        self.assertEqual(result, {"type": "abort", "reason": "reauth_failed"})

    async def test_options_flow_edits_allowlist_in_place(self):
        entry = self.make_entry(options={"exposed_entities": ["light.keep"], "read_only_entities": ["light.keep"]})
        flow = config_flow.TgHaTunnelConfigFlow.async_get_options_flow(entry)
        self.assertIsInstance(flow, config_flow.TgHaTunnelOptionsFlow)
        flow._config_entry = entry

        form = await flow.async_step_init()
        self.assertEqual(form["step_id"], "init")
        fields = schema_fields(form["data_schema"])
        self.assertEqual(fields["exposed_entities"][0].default, ["light.keep"])
        self.assertEqual(fields["read_only_entities"][0].default, ["light.keep"])
        self.assertTrue(fields["exposed_entities"][1].config.kwargs["multiple"])

        result = await flow.async_step_init(
            {
                "exposed_entities": ["light.keep", "sensor.temp", "light.keep"],
                "read_only_entities": ["sensor.temp", "light.missing"],
            }
        )
        self.assertEqual(result["type"], "create_entry")
        self.assertEqual(
            result["data"],
            {"exposed_entities": ["light.keep", "sensor.temp"], "read_only_entities": ["sensor.temp"]},
        )
        # The listener gets a fresh options dict; the config entry itself is not mutated by the flow.
        self.assertEqual(entry.options, {"exposed_entities": ["light.keep"], "read_only_entities": ["light.keep"]})


if __name__ == "__main__":
    unittest.main()
