# tg-ha-plugin

Home Assistant custom integration **Telegram HA Tunnel** (`custom_components/tg_ha_tunnel`). It keeps an outbound
WebSocket tunnel from your Home Assistant to the VPS proxy and answers JSON-RPC requests only for the entities
you explicitly allowlist.

* Python 3.12+, Home Assistant 2024.12+
* HACS-compatible repository layout
* No external pip requirements (`requirements: []`): uses Home Assistant's built-in `aiohttp` session
* UI configuration: Config Flow (proxy URL + Tunnel Token, token check via `GET /api/tunnel/verify`), Reauth Flow
  (after token rotation; also lets you fix the proxy URL and reports `wrong_home` for a token from another home)
  and Options Flow (allowlist editor; requires the `self.config_entry` property added in HA 2024.12)

## Installation

### HACS (custom repository)

1. HACS → Integrations → ⋮ → **Custom repositories** → add this repository URL with category **Integration**.
2. Install **Telegram HA Tunnel** and restart Home Assistant.
3. Settings → Devices & services → **Add integration** → **Telegram HA Tunnel**.

### Manual

Copy `custom_components/tg_ha_tunnel` into your Home Assistant `config/custom_components/` directory and restart.

## Configuration

1. In the proxy web dashboard create a home and copy its **Tunnel Token** (`hat_...`) and proxy URL
   (default `https://tg-ha-miniapp.a.2na.am`).
2. Add the integration and paste both values. The integration verifies the token online; `401` is shown as
   an authentication error, network failures as a connection error.
3. On the second wizard step choose the **allowed entities** (`exposed_entities`) and, optionally, the
   **read-only entities** (`read_only_entities`).
4. After setup the home becomes **Online** in the proxy dashboard.
5. Use **Configure** on the integration card at any time to edit both lists. Changes apply live: the allowlist
   is read on every request and a fresh `hello` frame with the new `exposedCount` is pushed over the open socket.

Sensor-like domains (`sensor`, `binary_sensor`, `weather`, `sun`, `person`, `device_tracker`, `event`,
`calendar`, `air_quality`) are always read-only.

## Tunnel protocol

* Endpoint: `wss://<proxy>/ws/tunnel` with `Authorization: Bearer hat_...`; HTTP is upgraded to `ws://` for local tests.
* `hello` is sent right after connect: `{"type":"hello","protocolVersion":1,"haVersion":"...","exposedCount":N}`.
* Every 25 seconds the plugin sends `{"type":"ping","ts":<unix>}` and expects `{"type":"pong","ts":...}` within
  10 seconds; otherwise the socket is closed and reconnected. `aiohttp` heartbeat is 25 seconds as well.
* Reconnect backoff: 1s → 2s → 5s → 10s → 30s (cap), ±20% jitter; the counter resets after a successful connect.
* HTTP `401`/`403` on the handshake or close code `4001` (`TOKEN_ROTATED`) stops reconnects and starts the
  reauth flow so you can paste the new token.
* Proxy requests: `get_entities` → `{"entities":[...]}` and `call_service` → `{"entity":{...}}`.
* All outbound frames (`hello`, `ping`, `pong`, `response`) go through a single `asyncio.Lock`, so concurrent
  request tasks and the heartbeat never call `drain()` on the same aiohttp socket at once.

## Command security (`executor.py`)

Before any `hass.services.async_call` five checks are enforced:

1. `entityId` is a non-empty string present in `exposed_entities` (`ENTITY_NOT_ALLOWED`).
2. The entity is not in `read_only_entities` and its domain is not a sensor-like domain (`ENTITY_READ_ONLY`).
3. `domain` equals the entity's own domain, so `homeassistant.restart` or cross-domain escalation is rejected
   (`SERVICE_NOT_ALLOWED`).
4. `service` is in the per-domain service allowlist; exotic domains may only use `turn_on` / `turn_off` /
   `toggle` when `hass.services.has_service` confirms the service exists (`SERVICE_NOT_ALLOWED`).
5. `serviceData` is sanitized: `entity_id`, `device_id`, `area_id`, `label_id`, `floor_id` are removed, and
   `entity_id` is forced to the validated entity. The refreshed state is serialized and returned.

## Serialization (`serializer.py`)

Each entity is returned as `{entityId, domain, name, areaName, state, readOnly, lastChanged, attributes}`.
`areaName` is resolved from the entity registry, falling back to the device registry and area registry.
Only compact, UI-safe attributes are included (no `entity_picture`, forecasts, tokens, etc.); the whitelist
covers UI controls such as `supported_color_modes`, `oscillating`, `message`, `wind_speed` and `pressure`.
Allowlisted entities that temporarily have no `hass.states` object (for example while their integration is
still loading) are still returned with `state: "unavailable"` and name/area from the registries, so the Mini App
does not show a misleading empty allowlist.

## Tests

```bash
python -m unittest discover -s tests -t . -v
```

The tests use lightweight fakes, so Home Assistant does not need to be installed. They cover:

* `tests/test_executor.py` — allowlist, read-only, cross-domain escalation, service allowlist, `serviceData`
  injection, single-entity service call;
* `tests/test_serializer.py` — compact attributes, read-only detection, timestamps, area resolution,
  unavailable entities with registry name/area;
* `tests/test_tunnel_protocol.py` — URL/message helpers, backoff, hello/ping/pong, JSON-RPC request handling,
  live options update, serialized outbound frames, 401/403 and `4001` reauth, reconnect behaviour;
* `tests/test_config_flow.py` — Config Flow, Reauth Flow (including `wrong_home` and proxy URL change) and
  Options Flow against lightweight Home Assistant/voluptuous stubs.
