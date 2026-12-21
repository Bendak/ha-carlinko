"""Session / cost / vehicle persistence — one store for HA and engine.

HA path: pass a pre-built ``homeassistant.helpers.storage.Store`` via ``ha_store=``
(constructed in HA-facing modules). This module never imports Home Assistant.

Engine: JSON file under ``CARLINKO_DATA`` / repo ``data/``.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from typing import Any

from ..common.consts import (
    DEFAULT_PETROL_KML,
    DEFAULT_PETROL_PRICE,
    DEFAULT_TARIFF,
    PRESERVED_VEHICLE_META_KEYS,
    STORAGE_KEY,
    STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)

# managers/ → carlinko/ → custom_components/ → repo root
_REPO = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)


def data_dir() -> str:
    return os.environ.get("CARLINKO_DATA") or os.path.join(_REPO, "data")


def config_path() -> str:
    """Engine JSON path (default: repo ``data/config.json``)."""
    return os.path.join(data_dir(), "config.json")


def ha_storage_key(entry_id: str) -> str:
    """Storage key for HA ``Store`` (built by HA-facing callers)."""
    return f"{STORAGE_KEY}.{entry_id}"


class CarlinkoStore:
    """Persist token / vehicle ids / cost knobs.

    HA: ``CarlinkoStore(hass, ha_store=Store(...))``.
    Engine: ``CarlinkoStore.for_engine()`` / ``path=...``.
    """

    def __init__(
        self,
        hass: Any | None = None,
        entry_id: str | None = None,
        *,
        path: str | None = None,
        ha_store: Any | None = None,
    ) -> None:
        self.data: dict[str, Any] = {}
        self.hass = hass
        self._path: str | None = None
        self._ha_store: Any | None = None

        if ha_store is not None:
            self._ha_store = ha_store
            return

        if hass is not None:
            raise ValueError(
                "HA store requires ha_store= (construct Store in HA-facing code; "
                f"key={ha_storage_key(entry_id or '')!r}, version={STORAGE_VERSION})"
            )

        self._path = path or config_path()
        self.load()

    @classmethod
    def for_engine(cls, path: str | None = None) -> CarlinkoStore:
        """File-backed store for ``engine/entrypoint.py``."""
        return cls(path=path or config_path())

    async def async_load(self) -> dict[str, Any]:
        if self._ha_store is not None:
            raw = await self._ha_store.async_load()
            self.data = dict(raw) if isinstance(raw, dict) else {}
            return self.data
        return self.load()

    def load(self) -> dict[str, Any]:
        if self._ha_store is not None:
            # Sync load is a no-op for HA; data comes from async_load.
            return self.data
        assert self._path is not None
        try:
            with open(self._path, encoding="utf-8") as f:
                raw = json.load(f)
            self.data = raw if isinstance(raw, dict) else {}
        except Exception:
            self.data = {}
        return self.data

    def save(self, data: dict[str, Any] | None = None) -> dict[str, Any]:
        if data is not None:
            self.data = dict(data)
        if self._ha_store is not None:
            self.hass.async_create_task(self._ha_store.async_save(self.data))
            return self.data
        return self._save_file()

    async def async_save(self) -> None:
        if self._ha_store is not None:
            try:
                _LOGGER.debug("async_save begin")
                await self._ha_store.async_save(self.data)
                _LOGGER.debug("local config saved")
            except Exception:
                _LOGGER.exception("local config save failed")
                raise
            return
        self._save_file()

    async def async_remove(self) -> None:
        """Delete persisted HA store so tokens do not linger after entry removal."""
        if self._ha_store is not None:
            _LOGGER.debug(f"async_remove ha_store key={self._ha_store.key}")
            await self._ha_store.async_remove()
            self.data = {}
            return
        if self._path and os.path.isfile(self._path):
            try:
                os.unlink(self._path)
            except OSError:
                pass
        self.data = {}

    def _save_file(self) -> dict[str, Any]:
        assert self._path is not None
        os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
        payload = json.dumps(self.data, indent=2, ensure_ascii=False) + "\n"
        fd, tmp = tempfile.mkstemp(
            dir=os.path.dirname(self._path) or ".",
            prefix=".config.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
            os.replace(tmp, self._path)
        except Exception:
            try:
                os.unlink(tmp)
            except Exception:
                pass
            raise
        try:
            os.chmod(self._path, 0o600)
        except Exception:
            pass
        return self.data

    def update(self, **kwargs: Any) -> dict[str, Any]:
        self.data.update(kwargs)
        return self.save()

    def set_token(self, token: str | None) -> dict[str, Any]:
        self.data["token"] = token or ""
        return self.save()

    def get_user_id(self) -> str:
        return str(self.data.get("user_id") or "").strip()

    def set_user_id(self, user_id: str | None) -> dict[str, Any]:
        self.data["user_id"] = str(user_id or "").strip()
        return self.save()

    def get_prefers_plain_control(self, vehicle_id: str) -> bool:
        return bool(self.get_vehicle_meta(vehicle_id).get("control_plain"))

    def set_prefers_plain_control(
        self, vehicle_id: str, prefers_plain: bool
    ) -> dict[str, Any]:
        return self.update_vehicle_meta(vehicle_id, control_plain=bool(prefers_plain))

    def get_cost_config(self) -> dict[str, Any]:
        c = self.data
        raw_tariff = c.get("tariff")
        raw_petrol_price = c.get("petrol_price")
        raw_petrol_kml = c.get("petrol_kml")
        return {
            "tariff": float(raw_tariff if raw_tariff is not None else DEFAULT_TARIFF),
            "petrol_price": float(
                raw_petrol_price
                if raw_petrol_price is not None
                else DEFAULT_PETROL_PRICE
            ),
            "petrol_kml": float(
                raw_petrol_kml if raw_petrol_kml is not None else DEFAULT_PETROL_KML
            ),
        }

    def set_cost_config(self, key: str, value: Any) -> dict[str, Any]:
        if key not in ("tariff", "petrol_price", "petrol_kml"):
            return {"ok": False, "error": "unknown key"}
        _LOGGER.debug(f"set_cost_config key={key} validate")
        try:
            v = float(value)
        except Exception:
            _LOGGER.warning(f"set_cost_config key={key} rejected error=not a number")
            return {"ok": False, "error": "not a number"}
        if v < 0:
            _LOGGER.warning(f"set_cost_config key={key} rejected error=negative")
            return {"ok": False, "error": "negative"}
        maxes = {"tariff": 1e7, "petrol_price": 1e7, "petrol_kml": 100}
        if v > maxes[key]:
            _LOGGER.warning(f"set_cost_config key={key} rejected error=out of range")
            return {"ok": False, "error": "out of range"}
        if key == "petrol_kml" and v <= 0:
            _LOGGER.warning(
                f"set_cost_config key={key} rejected error=petrol_kml must be > 0"
            )
            return {"ok": False, "error": "petrol_kml must be > 0"}
        if self._path is not None:
            self.load()
        self.data[key] = v
        self.save()
        _LOGGER.debug(f"set_cost_config key={key} ok")
        return {"ok": True, "key": key, "value": self.get_cost_config()[key]}

    def get_vehicles(self) -> dict[str, dict[str, Any]]:
        """Map of vehicle_id → metadata (device_sn, plate, model, vin)."""
        raw = self.data.get("vehicles")
        if isinstance(raw, dict) and raw:
            return {
                str(vid): dict(meta) if isinstance(meta, dict) else {}
                for vid, meta in raw.items()
            }
        # Legacy single-vehicle shape → synthetic map.
        vid = str(self.data.get("vehicle_id") or "")
        if not vid:
            return {}
        v = self.data.get("vehicle") or {}
        return {
            vid: {
                "vehicle_id": vid,
                "device_sn": str(self.data.get("device_sn") or ""),
                "plate": v.get("plate") or "—",
                "model": v.get("model") or "EV",
                "vin": v.get("vin") or "—",
            }
        }

    def get_vehicle_meta(self, vehicle_id: str) -> dict[str, Any]:
        return dict(self.get_vehicles().get(str(vehicle_id)) or {})

    def update_vehicle_location_meta(
        self,
        vehicle_id: str,
        *,
        supported: bool | None = None,
        has_fix: bool | None = None,
        lat: float | None = None,
        lng: float | None = None,
        address: str | None = None,
        updated: float | None = None,
    ) -> dict[str, Any]:
        """Merge location_* into one vehicle's persisted meta."""
        patch: dict[str, Any] = {}
        if supported is not None:
            patch["location_supported"] = bool(supported)
        if has_fix is not None:
            patch["location_has_fix"] = bool(has_fix)
        if lat is not None:
            patch["location_lat"] = lat
        if lng is not None:
            patch["location_lng"] = lng
        if address is not None:
            patch["location_address"] = address
        if updated is not None:
            patch["location_updated"] = updated
        return self.update_vehicle_meta(vehicle_id, **patch)

    def update_vehicle_meta(self, vehicle_id: str, **fields: Any) -> dict[str, Any]:
        """Merge arbitrary fields into one vehicle's persisted meta."""
        vid = str(vehicle_id or "")
        if not vid:
            return {}
        vehicles = self.get_vehicles()
        meta = dict(vehicles.get(vid) or {"vehicle_id": vid})
        for key, value in fields.items():
            if value is None and key not in meta:
                continue
            meta[key] = value
        vehicles[vid] = meta
        self.set_vehicles(vehicles)
        return dict(meta)

    def set_vehicles(self, vehicles: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """Persist hub vehicles map (sole id/SN source of truth)."""
        prior = self.get_vehicles()
        cleaned: dict[str, dict[str, Any]] = {}
        for vid, meta in (vehicles or {}).items():
            key = str(vid)
            if not key:
                continue
            m = dict(meta or {})
            m["vehicle_id"] = key
            # Preserve location_* / REST poll meta across /user/vehicle refreshes.
            old = prior.get(key) or {}
            for meta_key in PRESERVED_VEHICLE_META_KEYS:
                if meta_key not in m and meta_key in old:
                    m[meta_key] = old[meta_key]
            # Never wipe a known SN with an empty extract from the API row.
            new_sn = str(m.get("device_sn") or "").strip()
            old_sn = str(old.get("device_sn") or "").strip()
            m["device_sn"] = new_sn or old_sn
            m.pop("api_row", None)
            cleaned[key] = m
        self.data["vehicles"] = cleaned
        # Drop legacy single-car top-level mirrors; map is the only source.
        self.data.pop("vehicle_id", None)
        self.data.pop("device_sn", None)
        self.data.pop("vehicle", None)
        return self.save()

    def get_vehicle(self, vehicle_id: str | None = None) -> dict[str, Any]:
        if vehicle_id:
            meta = self.get_vehicle_meta(vehicle_id)
            if meta:
                return {
                    "plate": meta.get("plate") or "—",
                    "model": meta.get("model") or "EV",
                    "vin": meta.get("vin") or "—",
                }
        return {
            "plate": "—",
            "model": "EV",
            "vin": "—",
        }

    def get_vehicle_id(self) -> str:
        """First map key (diagnostics only). Prefer explicit vehicle_id callers."""
        vehicles = self.get_vehicles()
        if vehicles:
            return next(iter(vehicles))
        return ""

    def get_vehicle_images(self) -> dict[str, dict[str, Any]]:
        """Map of vehicle_id → angle → cached image ({url, content_type, data})."""
        raw = self.data.get("vehicle_images")
        if not isinstance(raw, dict):
            return {}
        out: dict[str, dict[str, Any]] = {}
        for vid, entry in raw.items():
            if isinstance(entry, dict):
                out[str(vid)] = self._normalize_vehicle_image_entry(dict(entry))
        return out

    @staticmethod
    def _normalize_vehicle_image_entry(entry: dict[str, Any]) -> dict[str, Any]:
        """Migrate legacy flat Front blob to ``{front: {...}}``."""
        # Already angle-keyed if any known angle child is a dict with image fields.
        has_angle = False
        for angle in ("front", "side", "top"):
            child = entry.get(angle)
            if isinstance(child, dict) and (
                "data" in child or "url" in child or "content_type" in child
            ):
                has_angle = True
                break
        if has_angle:
            return {
                str(k): dict(v) if isinstance(v, dict) else v for k, v in entry.items()
            }
        # Legacy flat Front shape.
        if "data" in entry or "url" in entry:
            return {"front": dict(entry)}
        return dict(entry)

    def get_vehicle_image(
        self, vehicle_id: str, angle: str = "front"
    ) -> dict[str, Any]:
        """Cached image for one vehicle angle, or empty dict."""
        angles = self.get_vehicle_images().get(str(vehicle_id)) or {}
        child = angles.get(str(angle or "front"))
        return dict(child) if isinstance(child, dict) else {}

    def set_vehicle_image(
        self,
        vehicle_id: str,
        *,
        url: str,
        content_type: str,
        data_b64: str,
        angle: str = "front",
        updated: float | None = None,
    ) -> dict[str, Any]:
        """Persist base64 image bytes for one vehicle angle."""
        vid = str(vehicle_id or "").strip()
        ang = str(angle or "front").strip().lower() or "front"
        if not vid:
            return {}
        blob = {
            "url": str(url or "").strip(),
            "content_type": str(content_type or "image/jpeg").strip() or "image/jpeg",
            "data": str(data_b64 or ""),
            "updated": float(updated if updated is not None else time.time()),
        }
        images = self.get_vehicle_images()
        per = dict(images.get(vid) or {})
        per[ang] = blob
        images[vid] = per
        self.data["vehicle_images"] = images
        self.save()
        return dict(blob)

    def clear_vehicle_image(self, vehicle_id: str) -> None:
        """Drop all cached angles for one vehicle (e.g. fleet removal)."""
        self.clear_vehicle_images(vehicle_id)

    def clear_vehicle_images(self, vehicle_id: str) -> None:
        """Drop all cached angles for one vehicle (e.g. fleet removal)."""
        vid = str(vehicle_id or "").strip()
        if not vid:
            return
        images = self.get_vehicle_images()
        if vid not in images:
            return
        images.pop(vid, None)
        self.data["vehicle_images"] = images
        self.save()
