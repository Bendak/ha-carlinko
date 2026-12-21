"""Shared decode helpers: tyre conversion + vehicleControlConfig parsing."""

from __future__ import annotations

import json
import math
from typing import Any

from .consts import (
    CONF_REGION,
    DEFAULT_TPMS_SCALE,
    KNOWN_REGIONS,
    KPA_TO_PSI,
    LOCATION_UNSUPPORTED_CODES,
    OK_CODE,
    REAR_SEAT_AUTO,
    REAR_SEAT_OFF,
    REAR_SEAT_ON,
    TYRE_INVALID,
    TYRE_TEMP_OFFSET,
    TYRE_TEMP_SCALE,
)


def require_region_from_entry_data(data: dict[str, Any]) -> str:
    """Return validated region from config entry data; raise ValueError if missing/invalid."""
    raw = data.get(CONF_REGION)
    if raw is None or not str(raw).strip():
        raise ValueError("missing required config data key=region")
    region = str(raw).strip()
    if region not in KNOWN_REGIONS:
        raise ValueError(f"invalid region={region!r}")
    return region


def partial_id(value: str | None, keep: int = 4) -> str | None:
    """Redact an id for logs/diagnostics (last ``keep`` chars only)."""
    if not value:
        return None
    text = str(value)
    if len(text) <= keep:
        return "***"
    return f"***{text[-keep:]}"


def mask_email(email: str | None) -> str:
    """Redact email for logs (first character + domain)."""
    if not email:
        return "***"
    text = str(email).strip()
    if "@" not in text:
        return "***"
    local, _, domain = text.partition("@")
    if not local:
        return f"***@{domain}"
    return f"{local[0]}***@{domain}"


def pressure(x, scale=None, unit=None):
    if x == TYRE_INVALID:
        return None
    scale = DEFAULT_TPMS_SCALE if scale is None else scale
    unit = unit or "psi"
    kpa = x * scale
    if unit == "bar":
        return round(kpa / 100.0, 2)
    if unit == "kpa":
        return round(kpa)
    return round(kpa * KPA_TO_PSI, 1)


def temp(x):
    return (
        None if x == TYRE_INVALID else round(x * TYRE_TEMP_SCALE + TYRE_TEMP_OFFSET, 1)
    )


def parse_control_cfg(raw):
    """Normalize vehicleControlConfig (object or JSON string) to a dict."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def flag(src, key):
    return bool(src.get(key)) if src else False


def flags(src, mapping):
    return {oid: flag(src, key) for oid, key in mapping}


def seat_max(ac, flag_key, list_key):
    if not ac.get(flag_key):
        return 0
    lst = ac.get(list_key)
    if lst is None:
        lst = [True, True, True]
    if not isinstance(lst, list):
        return 0
    return max((i + 1 for i, on in enumerate(lst[:3]) if on), default=0)


def apply_rear_seat_mode(seats: dict, mode: str, keys: tuple[str, ...]) -> dict:
    """Overlay Auto/On/Off onto rear heat or vent seat max values."""
    out = dict(seats)
    normalized = str(mode or REAR_SEAT_AUTO).strip().lower()
    if normalized == REAR_SEAT_AUTO:
        return out
    if normalized == REAR_SEAT_OFF:
        for key in keys:
            out[key] = 0
        return out
    if normalized == REAR_SEAT_ON:
        for key in keys:
            try:
                current = int(out.get(key) or 0)
            except (TypeError, ValueError):
                current = 0
            out[key] = current if current > 0 else 3
        return out
    return out


def overlay_rear_seat_caps(caps: dict, heat_mode: str, vent_mode: str) -> dict:
    """Copy caps and apply rear heat/vent option overlays."""
    out = dict(caps)
    seats = dict(out.get("seats") or {})
    seats = apply_rear_seat_mode(seats, heat_mode, ("heatLR", "heatRR"))
    seats = apply_rear_seat_mode(seats, vent_mode, ("ventLR", "ventRR"))
    out["seats"] = seats
    return out


def overlay_bool_caps(caps: dict, modes: dict[str, str]) -> dict:
    """Copy caps and force boolean capability flags from Auto/On/Off options."""
    out = dict(caps)
    for key, mode in modes.items():
        normalized = str(mode or REAR_SEAT_AUTO).strip().lower()
        if normalized == REAR_SEAT_ON:
            out[key] = True
        elif normalized == REAR_SEAT_OFF:
            out[key] = False
    return out


def interpret_device_locate_code(code: str | None) -> bool | None:
    """Map /maps/deviceLocate response code → location_supported.

    ``True`` = feature usable (entity may be unavailable until a fix).
    ``False`` = unsupported (do not create entity).
    ``None`` = unknown / leave prior (transport or unexpected code).
    """
    c = str(code or "").strip()
    if not c or c in ("-1",):
        return None
    if c in LOCATION_UNSUPPORTED_CODES:
        return False
    if c in (OK_CODE, "0"):
        return True
    # Business errors such as 50052 (query failed) still mean the maps API
    # accepted the SN — treat as supported, no coordinates yet.
    if c.isdigit() and len(c) == 5 and c.startswith("5"):
        return True
    return None


def vehicle_unique_id(vehicle_id: str, key: str) -> str:
    """Entity unique id shared by the entity factory and registry cleanups."""
    return f"carlinko_{vehicle_id}_{key}"


def valid_coordinates(lat: Any, lng: Any) -> bool:
    """Return whether lat/lng are a usable WGS-84 fix.

    A T-Box without a GPS fix still answers ``deviceLocate`` with code 0000
    and junk (e.g. lat 104.33 / lng 217.26, or 0,0): anything outside the
    valid ranges is rejected so the map entity is not created from garbage.
    """
    if isinstance(lat, bool) or isinstance(lng, bool):
        return False
    try:
        la = float(lat)
        lo = float(lng)
    except (TypeError, ValueError, OverflowError):
        return False
    if not (math.isfinite(la) and math.isfinite(lo)):
        return False
    if la == 0.0 and lo == 0.0:
        return False
    return -90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0
