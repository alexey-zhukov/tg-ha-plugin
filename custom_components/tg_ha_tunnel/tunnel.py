"""Outbound WebSocket tunnel client for the Telegram HA Tunnel proxy."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import random
import time
from contextlib import suppress
from typing import Any, Callable
from urllib.parse import urlsplit

import aiohttp

from . import const
from .executor import CommandError, execute_command
from .serializer import collect_entities

_LOGGER = logging.getLogger(__name__)


class TunnelAuthError(Exception):
    """The proxy rejected the tunnel token (HTTP 401/403)."""


class TunnelConnectionError(Exception):
    """The proxy is unreachable or returned an unexpected response."""


def normalize_proxy_url(proxy_url: str) -> str:
    """Normalize a proxy address to an https/http URL without a trailing slash."""
    if not isinstance(proxy_url, str) or not proxy_url.strip():
        raise ValueError("Proxy URL is empty")
    url = proxy_url.strip()
    lowered = url.lower()
    if lowered.startswith("wss://"):
        url = "https://" + url[6:]
    elif lowered.startswith("ws://"):
        url = "http://" + url[5:]
    url = url.rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("Proxy URL must start with https:// or http://")
    if parts.query or parts.fragment:
        raise ValueError("Proxy URL must not contain a query string or fragment")
    return f"{parts.scheme}://{parts.netloc.lower()}{parts.path.rstrip('/')}"


def build_ws_url(proxy_url: str) -> str:
    """Convert the proxy base URL into the tunnel WebSocket endpoint."""
    base = normalize_proxy_url(proxy_url)
    if base.startswith("https://"):
        return "wss://" + base[len("https://") :] + "/ws/tunnel"
    return "ws://" + base[len("http://") :] + "/ws/tunnel"


def build_hello_message(exposed_count: int, ha_version: str) -> dict[str, Any]:
    """Build the hello frame sent right after every successful connection."""
    return {
        "type": "hello",
        "protocolVersion": const.PROTOCOL_VERSION,
        "haVersion": ha_version,
        "exposedCount": int(exposed_count),
    }


def build_ping_message(timestamp: int) -> dict[str, Any]:
    """Build the heartbeat ping frame."""
    return {"type": "ping", "ts": int(timestamp)}


def build_response_message(
    request_id: str,
    *,
    ok: bool,
    data: Any = None,
    error: str | None = None,
    message: str | None = None,
) -> dict[str, Any]:
    """Build a JSON-RPC style response frame for the proxy."""
    if ok:
        return {"type": "response", "requestId": request_id, "ok": True, "data": data or {}}
    return {
        "type": "response",
        "requestId": request_id,
        "ok": False,
        "error": error or "INTERNAL_ERROR",
        "message": message or "Unknown error",
    }


def compute_backoff(attempt: int, rng: Any = None) -> float:
    """Reconnect delay: 1s, 2s, 5s, 10s, 30s (capped) with ±20% jitter."""
    delays = const.BACKOFF_DELAYS
    base = delays[min(max(attempt, 0), len(delays) - 1)]
    uniform = rng.uniform if rng is not None else random.uniform
    return float(base) * (1.0 + uniform(-const.BACKOFF_JITTER, const.BACKOFF_JITTER))


def _default_session(hass: Any) -> aiohttp.ClientSession:
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    return async_get_clientsession(hass)


async def verify_tunnel_token(
    hass: Any,
    proxy_url: str,
    token: str,
    *,
    session: aiohttp.ClientSession | None = None,
) -> dict[str, Any]:
    """Check the tunnel token via GET /api/tunnel/verify (10s timeout)."""
    base = normalize_proxy_url(proxy_url)
    token = (token or "").strip()
    if not token:
        raise TunnelAuthError("Tunnel token is empty")
    http = session if session is not None else _default_session(hass)
    timeout = aiohttp.ClientTimeout(total=const.REQUEST_TIMEOUT)
    try:
        async with http.get(
            f"{base}/api/tunnel/verify",
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
        ) as response:
            if response.status in (401, 403):
                raise TunnelAuthError("Invalid tunnel token")
            if response.status != 200:
                raise TunnelConnectionError(f"Unexpected HTTP status {response.status}")
            try:
                data = await response.json(content_type=None)
            except ValueError as err:
                raise TunnelConnectionError("Invalid verify response") from err
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
        raise TunnelConnectionError(str(err)) from err
    if not isinstance(data, dict) or not data.get("homeId"):
        raise TunnelConnectionError("Invalid verify response")
    return data


class TunnelClient:
    """Maintains the outbound WSS tunnel and serves JSON-RPC requests from the proxy."""

    def __init__(
        self,
        hass: Any,
        entry: Any,
        *,
        session: aiohttp.ClientSession | None = None,
        ha_version: str | None = None,
        backoff: Callable[[int], float] | None = None,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.task: asyncio.Task[None] | None = None
        self._session = session
        self._ha_version = ha_version
        self._backoff = backoff or (lambda attempt: compute_backoff(attempt))
        self._stop_event = asyncio.Event()
        self._send_lock = asyncio.Lock()
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._request_tasks: set[asyncio.Task[None]] = set()
        self._last_pong = 0.0
        self._reauth_started = False

    # ------------------------------------------------------------------ entry points

    async def run(self) -> None:
        """Forever reconnect with backoff until stopped or reauth is required."""
        attempt = 0
        while not self._stop_event.is_set():
            try:
                url = build_ws_url(self.entry.data[const.CONF_PROXY_URL])
                token = str(self.entry.data[const.CONF_TUNNEL_TOKEN]).strip()
            except (KeyError, TypeError, ValueError) as err:
                _LOGGER.error("Invalid tunnel configuration: %s", err)
                return

            ws: aiohttp.ClientWebSocketResponse | None = None
            try:
                http = self._session or _default_session(self.hass)
                ws = await http.ws_connect(
                    url,
                    headers={"Authorization": f"Bearer {token}"},
                    heartbeat=const.WS_HEARTBEAT,
                )
            except aiohttp.WSServerHandshakeError as err:
                if err.status in (401, 403):
                    await self._request_reauth()
                    return
                _LOGGER.warning("Tunnel handshake failed (HTTP %s): %s", err.status, err)
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
                _LOGGER.warning("Cannot connect tunnel to %s: %s", url, err)
            else:
                _LOGGER.info("Tunnel connected to %s", url)
                attempt = 0
                if await self._serve(ws):
                    await self._request_reauth()
                    return

            if self._stop_event.is_set():
                break
            delay = max(0.0, float(self._backoff(attempt)))
            attempt += 1
            _LOGGER.debug("Tunnel reconnect attempt %s in %.2fs", attempt, delay)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
                break
            except asyncio.TimeoutError:
                continue

    async def stop(self) -> None:
        """Stop reconnecting and close the active socket; safe to call repeatedly."""
        self._stop_event.set()
        ws = self._ws
        if ws is not None and not ws.closed:
            with suppress(Exception):
                await ws.close()
        for task in list(self._request_tasks):
            task.cancel()

    async def send_hello(self) -> None:
        """Send a fresh hello frame (used after the allowlist changes in Options Flow)."""
        ws = self._ws
        if ws is None or ws.closed:
            return
        with suppress(ConnectionError, aiohttp.ClientError, RuntimeError):
            await self._send_json(ws, build_hello_message(self.exposed_count, self._get_ha_version()))

    # ------------------------------------------------------------------ helpers

    async def _send_json(self, ws: aiohttp.ClientWebSocketResponse, payload: dict[str, Any]) -> None:
        """Send one frame at a time: aiohttp forbids concurrent drain() calls on a socket."""
        async with self._send_lock:
            if ws.closed:
                return
            await ws.send_json(payload)

    @property
    def exposed_count(self) -> int:
        return len(self.entry.options.get(const.CONF_EXPOSED_ENTITIES, []))

    def _get_ha_version(self) -> str:
        if self._ha_version is None:
            try:
                from homeassistant.const import __version__

                self._ha_version = __version__
            except Exception:  # noqa: BLE001 - version is informational only
                self._ha_version = "unknown"
        return self._ha_version

    async def _request_reauth(self) -> None:
        if self._reauth_started:
            return
        self._reauth_started = True
        _LOGGER.warning("Tunnel token was rejected or rotated; starting reauth flow")
        try:
            result = self.entry.async_start_reauth(self.hass)
            if inspect.isawaitable(result):
                await result
        except Exception as err:  # noqa: BLE001 - reauth is best effort
            _LOGGER.warning("Failed to start reauth flow: %s", err)

    # ------------------------------------------------------------------ protocol

    async def _serve(self, ws: aiohttp.ClientWebSocketResponse) -> bool:
        """Serve one connection; returns True when the proxy reported a rotated token."""
        self._ws = ws
        self._last_pong = time.monotonic()
        ping_task = asyncio.create_task(self._ping_loop(ws))
        try:
            await self._send_json(ws, build_hello_message(self.exposed_count, self._get_ha_version()))
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    await self._on_text(ws, msg.data)
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    break
        except (aiohttp.ClientError, ConnectionError, OSError, asyncio.TimeoutError) as err:
            _LOGGER.debug("Tunnel connection error: %s", err)
        finally:
            ping_task.cancel()
            with suppress(asyncio.CancelledError):
                await ping_task
            for task in list(self._request_tasks):
                task.cancel()
            if self._ws is ws:
                self._ws = None
            if not ws.closed:
                with suppress(Exception):
                    await ws.close()
        return ws.close_code == const.CLOSE_TOKEN_ROTATED

    async def _on_text(self, ws: aiohttp.ClientWebSocketResponse, raw: str) -> None:
        try:
            message = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(message, dict):
            return
        msg_type = message.get("type")
        if msg_type == "pong":
            self._last_pong = time.monotonic()
        elif msg_type == "ping":
            if not ws.closed:
                payload = {"type": "pong", "ts": message.get("ts", int(time.time()))}
                with suppress(ConnectionError, aiohttp.ClientError, RuntimeError):
                    await self._send_json(ws, payload)
        elif msg_type == "request":
            task = asyncio.create_task(self._handle_request(ws, message))
            self._request_tasks.add(task)
            task.add_done_callback(self._request_tasks.discard)

    async def _handle_request(
        self,
        ws: aiohttp.ClientWebSocketResponse,
        message: dict[str, Any],
    ) -> None:
        request_id = message.get("requestId")
        if not isinstance(request_id, str) or not request_id:
            return
        action = message.get("action")
        payload = message.get("payload")
        if payload is None:
            payload = {}
        exposed = list(self.entry.options.get(const.CONF_EXPOSED_ENTITIES, []))
        read_only = list(self.entry.options.get(const.CONF_READ_ONLY_ENTITIES, []))
        try:
            if action == "get_entities":
                data: dict[str, Any] = {
                    "entities": collect_entities(self.hass, exposed, read_only),
                }
            elif action == "call_service":
                data = await execute_command(self.hass, payload, exposed, read_only)
            else:
                await self._send_response(
                    ws,
                    request_id,
                    ok=False,
                    error="UNKNOWN_ACTION",
                    message=f"Unknown action: {action}",
                )
                return
        except CommandError as err:
            await self._send_response(ws, request_id, ok=False, error=err.code, message=err.message)
        except Exception:  # noqa: BLE001 - never kill the tunnel because of one request
            _LOGGER.exception("Unexpected error while handling tunnel request %s", request_id)
            await self._send_response(
                ws,
                request_id,
                ok=False,
                error="INTERNAL_ERROR",
                message="Internal plugin error",
            )
        else:
            await self._send_response(ws, request_id, ok=True, data=data)

    async def _send_response(
        self,
        ws: aiohttp.ClientWebSocketResponse,
        request_id: str,
        *,
        ok: bool,
        data: Any = None,
        error: str | None = None,
        message: str | None = None,
    ) -> None:
        if ws.closed:
            return
        try:
            await self._send_json(
                ws, build_response_message(request_id, ok=ok, data=data, error=error, message=message)
            )
        except (ConnectionError, aiohttp.ClientError, RuntimeError) as err:
            _LOGGER.debug("Failed to send response %s: %s", request_id, err)

    async def _ping_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """Send ping every PING_INTERVAL and require a pong within PONG_TIMEOUT."""
        try:
            while not ws.closed and not self._stop_event.is_set():
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=const.PING_INTERVAL)
                    break
                except asyncio.TimeoutError:
                    pass
                if ws.closed or self._stop_event.is_set():
                    break
                sent_at = time.monotonic()
                await self._send_json(ws, build_ping_message(int(time.time())))
                deadline = sent_at + const.PONG_TIMEOUT
                received = False
                while time.monotonic() < deadline:
                    if self._last_pong >= sent_at:
                        received = True
                        break
                    if ws.closed or self._stop_event.is_set():
                        return
                    await asyncio.sleep(min(0.25, max(0.01, deadline - time.monotonic())))
                if not received and self._last_pong < sent_at:
                    _LOGGER.warning(
                        "No pong from proxy within %ss; closing tunnel for reconnect",
                        const.PONG_TIMEOUT,
                    )
                    with suppress(Exception):
                        await ws.close()
                    return
        except asyncio.CancelledError:
            raise
        except (aiohttp.ClientError, ConnectionError, OSError) as err:
            _LOGGER.debug("Ping loop stopped: %s", err)
