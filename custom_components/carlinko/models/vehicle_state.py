"""Live vehicle state manager: status blob → enriched live dict (no SQLite)."""

from __future__ import annotations

import copy
import hashlib
import re
import time

from ..common.consts import (
    DEFAULT_BATTERY_KWH,
    DEFAULT_CHEMISTRY,
    DEFAULT_TPMS_SCALE,
    EMPTY_VEHICLE_STATE,
    KNOWN_CAR_OVERRIDES,
)
from .blob_fields import BlobFields
from .enrichments import Enrichments


def _norm_model_name(s):
    """Lowercase words; "j5" and "5" treated the same (regional naming varies)."""
    s = re.sub(r"[^a-z0-9]+", " ", (s or "").lower())
    return re.sub(r"\bj(\d)\b", r"\1", s).strip()


def _match_car_overrides(table, model):
    """Row from table whose key words all appear in model; longest key wins."""
    name = " " + _norm_model_name(model) + " "
    if not name.strip():
        return None
    best = None
    for key, val in table.items():
        words = _norm_model_name(key).split()
        if (
            words
            and all(f" {w} " in name for w in words)
            and (best is None or len(words) > best[0])
        ):
            best = (len(words), val)
    return best[1] if best else None


class VehicleState:
    """Owns live state: metadata from config, car fields from status blobs."""

    def __init__(self):
        self.data = copy.deepcopy(EMPTY_VEHICLE_STATE)
        self._powertrain_cfg = "auto"
        self._tpms_scale = DEFAULT_TPMS_SCALE
        self._chemistry = DEFAULT_CHEMISTRY
        self._last_hash: str | None = None

    def update_metadata(self, creds):
        """Apply vehicle / tariff / TPMS from store data into self.data."""
        creds = creds or {}
        v = creds.get("vehicle") or {}
        model = v.get("model") or "EV"
        known = _match_car_overrides(KNOWN_CAR_OVERRIDES, model) or {}

        self._powertrain_cfg = (
            creds.get("powertrain") or known.get("powertrain") or "auto"
        ).lower()
        self._tpms_scale = float(
            creds.get("tpms_scale") or known.get("tpms_scale") or DEFAULT_TPMS_SCALE
        )
        self._chemistry = (
            creds.get("chemistry") or known.get("chemistry") or DEFAULT_CHEMISTRY
        ).lower()

        tariff = creds.get("tariff")

        self.data.update(
            {
                "vehicle": {
                    "plate": v.get("plate") or "—",
                    "model": model,
                    "vin": v.get("vin") or "—",
                },
                "battery_kwh": float(
                    creds.get("battery_kwh")
                    or known.get("battery_kwh")
                    or DEFAULT_BATTERY_KWH
                ),
                "tyre_unit": (creds.get("tyre_unit") or "psi").lower(),
                "tariff": tariff,
            }
        )
        return self.data

    def seed_frame(self, frame_hash: str | None, frame_ts: float | None) -> None:
        """Restore the last-seen frame marker so a replayed cached blob is not
        taken for a fresh car report after a restart."""
        if frame_hash:
            self._last_hash = str(frame_hash)
        if frame_ts is not None:
            try:
                self.data["frame_ts"] = int(float(frame_ts))
            except (TypeError, ValueError, OverflowError):
                pass

    @property
    def last_frame_hash(self) -> str | None:
        """Hash of the last frame whose content was accepted (None before)."""
        return self._last_hash

    def update_data(self, hexstr):
        """Parse action:6 status blob into a local copy, then commit to self.data.

        The cloud replays its cached frame to every ``action:6`` request and on
        WebSocket reconnects, so an identical blob is not a fresh report: only
        a frame whose content changed counts as the car talking (``frame_ts``
        moves and ``online`` turns back on). The hash of the last frame is
        persisted by the coordinator, so a restart still knows the replay.
        """
        blob = str(hexstr or "").strip().lower()
        digest = hashlib.sha1(blob.encode()).hexdigest()[:16]
        changed = digest != self._last_hash
        new_data = dict(self.data)
        ts = int(time.time())
        new_data["updated"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
        new_data["updated_ts"] = ts
        if changed:
            new_data["online"] = True
            new_data["frame_ts"] = ts
        new_data["age_min"] = 0.0
        new_data["moving"] = False

        b = bytes.fromhex(hexstr)
        BlobFields(b, new_data).apply()
        ctx = {
            "powertrain_cfg": self._powertrain_cfg,
            "tpms_scale": self._tpms_scale,
            "tyre_unit": new_data.get("tyre_unit"),
            "prev_odo": self.data.get("odo"),
        }
        Enrichments(b, new_data, ctx).apply()

        self.data.update(new_data)
        self._last_hash = digest
        return self.data
