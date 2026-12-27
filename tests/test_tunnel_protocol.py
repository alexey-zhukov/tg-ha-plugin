"""Protocol helpers and live TunnelClient tests against a local aiohttp WebSocket server."""

from __future__ import annotations

import asyncio
import json
import socket
import sys
import time
import unittest
from contextlib import suppress
from pathlib import Path
from unittest import mock

import aiohttp
from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.tg_ha_tunnel import const  # noqa: E402
from custom_components.tg_ha_tunnel.tunnel import (  # noqa: E402
    TunnelClient,
    build_hello_message,
    build_ping_message,
    build_response_message,
    build_ws_url,
    compute_backoff,
    normalize_proxy_url,
)
from tests.fakes import FakeEntry, FakeHass, FakeServices, FakeState, FakeStates  # noqa: E402


class FakeRng:
    def __init__(self, value: float) -> None:
        self.value = value

    def uniform(self, low: float, high: float) -> float:
        return self.value


class ProtocolHelperTests(unittest.TestCase):
    def test_normalize_proxy_url(self):
        self.assertEqual(
            normalize_proxy_url("https://tg-ha-miniapp.a.2na.am/"), "https://tg-ha-miniapp.a.2na.am"
        )
        self.assertEqual(
            normalize_proxy_url("  https://tg-ha-miniapp.a.2na.am///  "), "https://tg-ha-miniapp.a.2na.am"
        )
        self.assertEqual(normalize_proxy_url("wss://tg-ha-miniapp.a.2na.am/"), "https://tg-ha-miniapp.a.2na.am")
        self.assertEqual(normalize_proxy_url("ws://127.0.0.1:30005"), "http://127.0.0.1:30005")
        self.assertEqual(normalize_proxy_url("http://localhost:30005/"), "http://localhost:30005")
        for bad in ("", "   ", "tg-ha-miniapp.a.2na.am", "ftp://example.com", "https://"):
            with self.subTest(url=bad), self.assertRaises(ValueError):
                normalize_proxy_url(bad)

    def test_build_ws_url(self):
        self.assertEqual(
            build_ws_url("https://tg-ha-miniapp.a.2na.am/"),
            "wss://tg-ha-miniapp.a.2na.am/ws/tunnel",
        )
        self.assertEqual(build_ws_url("http://localhost:30005"), "ws://localhost:30005/ws/tunnel")
        self.assertEqual(build_ws_url("wss://tg-ha-miniapp.a.2na.am"), "wss://tg-ha-miniapp.a.2na.am/ws/tunnel")
        with self.assertRaises(ValueError):
            build_ws_url("")

    def test_message_builders(self):
        self.assertEqual(
            build_hello_message(14, "2026.12.1"),
            {"type": "hello", "protocolVersion": 1, "haVersion": "2026.12.1", "exposedCount": 14},
        )
        self.assertEqual(build_ping_message(1798368000), {"type": "ping", "ts": 1798368000})
        self.assertEqual(
            build_response_message("req-1", ok=True, data={"entities": []}),
            {"type": "response", "requestId": "req-1", "ok": True, "data": {"entities": []}},
        )
        self.assertEqual(
            build_response_message("req-2", ok=True),
            {"type": "response", "requestId": "req-2", "ok": True, "data": {}},
        )
        self.assertEqual(
            build_response_message("req-3", ok=False, error="ENTITY_NOT_ALLOWED", message="nope"),
            {
                "type": "response",
                "requestId": "req-3",
                "ok": False,
                "error": "ENTITY_NOT_ALLOWED",
                "message": "nope",
            },
        )
        self.assertEqual(
            build_response_message("req-4", ok=False),
            {"type": "response", "requestId": "req-4", "ok": False, "error": "INTERNAL_ERROR", "message": "Unknown error"},
        )

    def test_backoff_sequence_and_jitter(self):
        no_jitter = [compute_backoff(i, FakeRng(0.0)) for i in range(7)]
        self.assertEqual(no_jitter, [1.0, 2.0, 5.0, 10.0, 30.0, 30.0, 30.0])

        upper = [compute_backoff(i, FakeRng(0.2)) for i in range(6)]
        for actual, expected in zip(upper, [1.2, 2.4, 6.0, 12.0, 36.0, 36.0]):
            self.assertAlmostEqual(actual, expected)

        lower = [compute_backoff(i, FakeRng(-0.2)) for i in range(5)]
        for actual, expected in zip(lower, [0.8, 1.6, 4.0, 8.0, 24.0]):
            self.assertAlmostEqual(actual, expected)

        self.assertAlmostEqual(compute_backoff(-5, FakeRng(0.0)), 1.0)


class ServerConnection:
    def __init__(self, ws: web.WebSocketResponse, auth: str | None, index: int) -> None:
        self.ws = ws
        self.auth = auth
        self.index = index
        self.messages: list[dict] = []
        self.queue: asyncio.Queue[dict] = asyncio.Queue()
        self.closed_event = asyncio.Event()
        self.close_code: int | None = None

    async def next_message(self, timeout: float = 3.0) -> dict:
        return await asyncio.wait_for(self.queue.get(), timeout)

    async def send_json(self, payload: dict) -> None:
        await self.ws.send_json(payload)

    async def wait_closed(self, timeout: float = 3.0) -> int | None:
        await asyncio.wait_for(self.closed_event.wait(), timeout)
        return self.close_code


class TunnelTestServer:
    def __init__(self) -> None:
        self.app = web.Application()
        self.app.router.add_get("/ws/tunnel", self._handle)
        self.connections: list[ServerConnection] = []
        self.request_count = 0
        self.auto_pong = True
        self.reject_status: int | None = None
        self.on_connect = None
        self.runner: web.AppRunner | None = None
        self.base_url = ""

    async def start(self) -> None:
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        site = web.TCPSite(self.runner, "127.0.0.1", port)
        await site.start()
        self.base_url = f"http://127.0.0.1:{port}"

    async def stop(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        self.request_count += 1
        if self.reject_status is not None:
            return web.Response(status=self.reject_status)
        ws = web.WebSocketResponse(heartbeat=None)
        await ws.prepare(request)
        index = len(self.connections)
        conn = ServerConnection(ws, request.headers.get("Authorization"), index)
        self.connections.append(conn)
        try:
            if self.on_connect is not None:
                await self.on_connect(conn)
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    conn.messages.append(data)
                    conn.queue.put_nowait(data)
                    if self.auto_pong and data.get("type") == "ping":
                        await ws.send_json({"type": "pong", "ts": data.get("ts")})
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    break
        finally:
            conn.close_code = ws.close_code
            conn.closed_event.set()
        return ws


async def wait_for(predicate, timeout: float = 4.0, interval: float = 0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        await asyncio.sleep(interval)
    raise AssertionError("condition was not met in time")


class TunnelClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.server = TunnelTestServer()
        await self.server.start()
        self.session = aiohttp.ClientSession()
        self.clients: list[TunnelClient] = []
        self.tasks: list[asyncio.Task] = []

    async def asyncTearDown(self) -> None:
        for client in self.clients:
            with suppress(Exception):
                await client.stop()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.session.close()
        await self.server.stop()

    def start_client(self, entry: FakeEntry, hass: FakeHass, **kwargs) -> tuple[TunnelClient, asyncio.Task]:
        kwargs.setdefault("backoff", lambda attempt: 0.02)
        client = TunnelClient(hass, entry, session=self.session, ha_version="2026.12.1", **kwargs)
        task = asyncio.create_task(client.run())
        self.clients.append(client)
        self.tasks.append(task)
        return client, task

    async def test_requests_validation_and_live_options_update(self) -> None:
        states = FakeStates(
            {
                "light.kitchen": FakeState(
                    "light.kitchen",
                    "off",
                    {"friendly_name": "Kitchen light", "brightness": 204, "entity_picture": "/x.png"},
                ),
                "sensor.temp": FakeState(
                    "sensor.temp",
                    "21.5",
                    {"unit_of_measurement": "°C", "forecast": [{"temperature": 20}] * 100},
                ),
                "lock.front_door": FakeState("lock.front_door", "locked", {}),
            }
        )
        services = FakeServices(states, {("light", "turn_on")})
        hass = FakeHass(states, services)
        entry = FakeEntry(
            self.server.base_url,
            "hat_secret",
            options={
                "exposed_entities": ["light.kitchen", "sensor.temp", "lock.front_door", "light.missing_state"],
                "read_only_entities": ["sensor.temp"],
            },
        )
        client, task = self.start_client(entry, hass)
        await wait_for(lambda: len(self.server.connections) == 1)
        conn = self.server.connections[0]
        self.assertEqual(conn.auth, "Bearer hat_secret")

        hello = await conn.next_message()
        self.assertEqual(
            hello,
            {"type": "hello", "protocolVersion": 1, "haVersion": "2026.12.1", "exposedCount": 4},
        )

        await conn.send_json({"type": "request", "requestId": "r1", "action": "get_entities", "payload": {}})
        response = await conn.next_message()
        self.assertEqual(response["type"], "response")
        self.assertEqual(response["requestId"], "r1")
        self.assertTrue(response["ok"])
        entities = response["data"]["entities"]
        self.assertEqual(
            [e["entityId"] for e in entities],
            ["light.kitchen", "sensor.temp", "lock.front_door", "light.missing_state"],
        )
        light = entities[0]
        self.assertEqual(light["domain"], "light")
        self.assertEqual(light["attributes"], {"brightness": 204})
        self.assertFalse(light["readOnly"])
        self.assertIsNone(light["areaName"])
        self.assertEqual(light["lastChanged"], "2026-12-27T11:58:10Z")
        sensor = entities[1]
        self.assertTrue(sensor["readOnly"])
        self.assertEqual(sensor["attributes"], {"unit_of_measurement": "°C"})
        self.assertNotIn("forecast", sensor["attributes"])
        missing = entities[3]
        self.assertEqual(missing["state"], "unavailable")
        self.assertEqual(missing["name"], "light.missing_state")
        self.assertIsNone(missing["areaName"])
        self.assertFalse(missing["readOnly"])

        await conn.send_json(
            {
                "type": "request",
                "requestId": "r2",
                "action": "call_service",
                "payload": {
                    "entityId": "light.kitchen",
                    "domain": "light",
                    "service": "turn_on",
                    "serviceData": {"brightness_pct": 80, "entity_id": "lock.front_door", "area_id": "home"},
                },
            }
        )
        response = await conn.next_message()
        self.assertTrue(response["ok"])
        self.assertEqual(response["requestId"], "r2")
        self.assertEqual(response["data"]["entity"]["entityId"], "light.kitchen")
        self.assertEqual(response["data"]["entity"]["state"], "on")
        self.assertEqual(
            services.calls,
            [("light", "turn_on", {"brightness_pct": 80, "entity_id": "light.kitchen"}, True)],
        )

        blocked_requests = [
            (
                "r3",
                {"entityId": "sensor.temp", "domain": "sensor", "service": "turn_on"},
                "ENTITY_READ_ONLY",
            ),
            (
                "r4",
                {"entityId": "light.kitchen", "domain": "homeassistant", "service": "restart"},
                "SERVICE_NOT_ALLOWED",
            ),
            (
                "r5",
                {"entityId": "light.secret", "domain": "light", "service": "turn_on"},
                "ENTITY_NOT_ALLOWED",
            ),
            (
                "r6",
                {"entityId": "light.kitchen", "domain": "light", "service": "restart"},
                "SERVICE_NOT_ALLOWED",
            ),
        ]
        for request_id, payload, expected_error in blocked_requests:
            with self.subTest(request_id=request_id):
                await conn.send_json(
                    {"type": "request", "requestId": request_id, "action": "call_service", "payload": payload}
                )
                response = await conn.next_message()
                self.assertFalse(response["ok"])
                self.assertEqual(response["requestId"], request_id)
                self.assertEqual(response["error"], expected_error)
                self.assertTrue(response["message"])
        self.assertEqual(len(services.calls), 1)

        await conn.send_json({"type": "request", "requestId": "r7", "action": "reboot_ha", "payload": {}})
        response = await conn.next_message()
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"], "UNKNOWN_ACTION")

        services.fail_with = RuntimeError("device offline")
        await conn.send_json(
            {
                "type": "request",
                "requestId": "r8",
                "action": "call_service",
                "payload": {"entityId": "light.kitchen", "domain": "light", "service": "turn_off"},
            }
        )
        response = await conn.next_message()
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"], "SERVICE_CALL_FAILED")
        services.fail_with = None

        # Options Flow changes are applied without reconnecting and push a new hello frame.
        entry.options["exposed_entities"] = ["light.kitchen"]
        entry.options["read_only_entities"] = []
        await client.send_hello()
        hello = await conn.next_message()
        self.assertEqual(hello["type"], "hello")
        self.assertEqual(hello["exposedCount"], 1)

        await conn.send_json({"type": "request", "requestId": "r9", "action": "get_entities", "payload": {}})
        response = await conn.next_message()
        self.assertTrue(response["ok"])
        self.assertEqual([e["entityId"] for e in response["data"]["entities"]], ["light.kitchen"])
        self.assertFalse(response["data"]["entities"][0]["readOnly"])

        await client.stop()
        await asyncio.wait_for(task, timeout=3)
        self.assertTrue(task.done())

    async def test_outbound_frames_are_serialized_by_send_lock(self) -> None:
        entry = FakeEntry(self.server.base_url, "hat_lock_test")
        client = TunnelClient(FakeHass(), entry, ha_version="2026.12.1")
        active = 0
        max_active = 0
        sent: list[dict] = []

        class SlowSocket:
            closed = False

            async def send_json(self, payload: dict) -> None:
                nonlocal active, max_active
                active += 1
                max_active = max(max_active, active)
                await asyncio.sleep(0.005)
                sent.append(payload)
                active -= 1

        await asyncio.gather(*(client._send_json(SlowSocket(), {"seq": i}) for i in range(12)))

        self.assertEqual(len(sent), 12)
        self.assertEqual(max_active, 1)
        self.assertEqual(sorted(item["seq"] for item in sent), list(range(12)))

    async def test_handshake_401_starts_reauth_without_retry_loop(self) -> None:
        for status in (401, 403):
            with self.subTest(status=status):
                self.server.reject_status = status
                entry = FakeEntry(self.server.base_url, "hat_bad")
                hass = FakeHass()
                client = TunnelClient(hass, entry, session=self.session, ha_version="2026.12.1")
                task = asyncio.create_task(client.run())
                await asyncio.wait_for(task, timeout=3)
                self.assertEqual(entry.reauth_calls, [hass])
        self.assertEqual(self.server.request_count, 2)
        self.assertEqual(len(self.server.connections), 0)

    async def test_close_4001_starts_reauth_without_reconnect(self) -> None:
        async def close_on_hello(conn: ServerConnection) -> None:
            msg = await conn.ws.receive()
            conn.messages.append(json.loads(msg.data))
            await conn.ws.close(code=4001, message=b"TOKEN_ROTATED")

        self.server.on_connect = close_on_hello
        entry = FakeEntry(self.server.base_url, "hat_rotated")
        hass = FakeHass()
        client = TunnelClient(hass, entry, session=self.session, ha_version="2026.12.1")
        task = asyncio.create_task(client.run())
        await asyncio.wait_for(task, timeout=3)
        self.assertEqual(entry.reauth_calls, [hass])
        self.assertEqual(self.server.request_count, 1)
        self.assertEqual(self.server.connections[0].messages[0]["type"], "hello")

    async def test_reconnects_with_backoff_reset_after_successful_connect(self) -> None:
        async def close_first(conn: ServerConnection) -> None:
            if conn.index == 0:
                msg = await conn.ws.receive()
                conn.messages.append(json.loads(msg.data))
                await conn.ws.close(code=1011, message=b"boom")

        self.server.on_connect = close_first
        delays: list[int] = []

        def backoff(attempt: int) -> float:
            delays.append(attempt)
            return 0.02

        entry = FakeEntry(self.server.base_url, "hat_reconnect")
        hass = FakeHass()
        client, task = self.start_client(entry, hass, backoff=backoff)
        await wait_for(lambda: len(self.server.connections) >= 2)
        second = self.server.connections[1]
        hello = await second.next_message()
        self.assertEqual(hello["type"], "hello")
        self.assertEqual(self.server.connections[0].messages[0]["type"], "hello")
        self.assertEqual(delays, [0])
        self.assertFalse(task.done())
        await client.stop()
        await asyncio.wait_for(task, timeout=3)

    async def test_ping_pong_keeps_tunnel_alive(self) -> None:
        entry = FakeEntry(self.server.base_url, "hat_ping")
        with mock.patch.object(const, "PING_INTERVAL", 0.05), mock.patch.object(const, "PONG_TIMEOUT", 0.3):
            client, task = self.start_client(entry, FakeHass())
            await wait_for(lambda: len(self.server.connections) == 1)
            conn = self.server.connections[0]
            await wait_for(lambda: sum(1 for m in conn.messages if m.get("type") == "ping") >= 2, timeout=3)
            await asyncio.sleep(0.5)
            self.assertFalse(conn.closed_event.is_set())
            self.assertFalse(task.done())
            self.assertEqual(self.server.request_count, 1)
            await client.stop()
            await asyncio.wait_for(task, timeout=3)

    async def test_missing_pong_closes_socket_for_reconnect(self) -> None:
        self.server.auto_pong = False
        entry = FakeEntry(self.server.base_url, "hat_no_pong")
        with mock.patch.object(const, "PING_INTERVAL", 0.05), mock.patch.object(const, "PONG_TIMEOUT", 0.2):
            client, task = self.start_client(entry, FakeHass(), backoff=lambda attempt: 60.0)
            await wait_for(lambda: len(self.server.connections) == 1)
            conn = self.server.connections[0]
            await conn.wait_closed(timeout=3)
            self.assertTrue(any(m.get("type") == "ping" for m in conn.messages))
            # The client closed the socket itself and is now waiting for the next backoff attempt.
            self.assertEqual(conn.close_code, 1000)
            self.assertFalse(task.done())
            await client.stop()
            await asyncio.wait_for(task, timeout=3)


if __name__ == "__main__":
    unittest.main()
