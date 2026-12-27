"""Constants shared by the Telegram HA Tunnel integration."""

from __future__ import annotations

DOMAIN = "tg_ha_tunnel"
NAME = "Telegram HA Tunnel"

DEFAULT_PROXY_URL = "https://tg-ha-miniapp.a.2na.am"

CONF_PROXY_URL = "proxy_url"
CONF_TUNNEL_TOKEN = "tunnel_token"
CONF_EXPOSED_ENTITIES = "exposed_entities"
CONF_READ_ONLY_ENTITIES = "read_only_entities"

PROTOCOL_VERSION = 1

PING_INTERVAL = 25
PONG_TIMEOUT = 10
WS_HEARTBEAT = 25.0
REQUEST_TIMEOUT = 10

BACKOFF_DELAYS = (1, 2, 5, 10, 30)
BACKOFF_JITTER = 0.2
BACKOFF_MAX_DELAY = 30

CLOSE_TOKEN_ROTATED = 4001
CLOSE_REPLACED = 4000

# Domains that can never be controlled from Telegram, even when allowlisted.
READ_ONLY_DOMAINS = frozenset(
    {
        "sensor",
        "binary_sensor",
        "weather",
        "sun",
        "person",
        "device_tracker",
        "event",
        "calendar",
        "air_quality",
    }
)

GENERIC_SERVICES = frozenset({"turn_on", "turn_off", "toggle"})

ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "light": frozenset({"turn_on", "turn_off", "toggle"}),
    "switch": frozenset({"turn_on", "turn_off", "toggle"}),
    "input_boolean": frozenset({"turn_on", "turn_off", "toggle"}),
    "automation": frozenset({"turn_on", "turn_off", "toggle"}),
    "siren": frozenset({"turn_on", "turn_off", "toggle"}),
    "button": frozenset({"press"}),
    "input_button": frozenset({"press"}),
    "scene": frozenset({"turn_on"}),
    "script": frozenset({"turn_on", "turn_off", "toggle"}),
    "climate": frozenset(
        {
            "turn_on",
            "turn_off",
            "set_hvac_mode",
            "set_temperature",
            "set_preset_mode",
            "set_fan_mode",
        }
    ),
    "humidifier": frozenset({"turn_on", "turn_off", "toggle", "set_humidity", "set_mode"}),
    "water_heater": frozenset({"turn_on", "turn_off", "set_temperature", "set_operation_mode"}),
    "fan": frozenset({"turn_on", "turn_off", "toggle", "set_percentage", "set_preset_mode", "oscillate"}),
    "cover": frozenset(
        {
            "open_cover",
            "close_cover",
            "stop_cover",
            "toggle",
            "set_cover_position",
            "set_cover_tilt_position",
        }
    ),
    "valve": frozenset({"open_valve", "close_valve", "stop_valve", "toggle", "set_valve_position"}),
    "lock": frozenset({"lock", "unlock", "open"}),
    "vacuum": frozenset(
        {"start", "pause", "stop", "return_to_base", "locate", "turn_on", "turn_off"}
    ),
    "number": frozenset({"set_value"}),
    "input_number": frozenset({"set_value"}),
    "select": frozenset({"select_option"}),
    "input_select": frozenset({"select_option"}),
    "text": frozenset({"set_value"}),
    "input_text": frozenset({"set_value"}),
    "media_player": frozenset(
        {
            "turn_on",
            "turn_off",
            "toggle",
            "media_play",
            "media_pause",
            "media_play_pause",
            "media_stop",
            "media_next_track",
            "media_previous_track",
            "volume_up",
            "volume_down",
            "volume_set",
            "volume_mute",
            "select_source",
        }
    ),
}

FORBIDDEN_SERVICE_DATA_KEYS = frozenset({"entity_id", "device_id", "area_id", "label_id", "floor_id"})

# Safe, UI-oriented state attributes. Everything else (tokens, pictures, forecasts) stays in HA.
UI_ATTRIBUTE_WHITELIST = (
    "device_class",
    "icon",
    "unit_of_measurement",
    "supported_features",
    "supported_color_modes",
    "color_mode",
    "brightness",
    "brightness_pct",
    "color_temp_kelvin",
    "min_color_temp_kelvin",
    "max_color_temp_kelvin",
    "rgb_color",
    "hs_color",
    "effect",
    "effect_list",
    "current_temperature",
    "temperature",
    "temperature_unit",
    "target_temp_step",
    "target_temp_high",
    "target_temp_low",
    "min_temp",
    "max_temp",
    "hvac_modes",
    "hvac_action",
    "preset_modes",
    "preset_mode",
    "fan_modes",
    "fan_mode",
    "swing_modes",
    "swing_mode",
    "oscillating",
    "direction",
    "current_humidity",
    "humidity",
    "min_humidity",
    "max_humidity",
    "target_humidity",
    "available_modes",
    "action",
    "operation_list",
    "current_operation",
    "operation_mode",
    "current_position",
    "current_tilt_position",
    "percentage",
    "percentage_step",
    "options",
    "min",
    "max",
    "step",
    "mode",
    "volume_level",
    "volume_step",
    "is_volume_muted",
    "battery_level",
    "media_title",
    "media_artist",
    "media_album_name",
    "source",
    "source_list",
    "sound_mode",
    "sound_mode_list",
    "shuffle",
    "repeat",
    "message",
    "start_time",
    "end_time",
    "all_day",
    "wind_speed",
    "wind_speed_unit",
    "pressure",
    "pressure_unit",
    "restored",
)
