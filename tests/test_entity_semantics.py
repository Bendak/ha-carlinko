"""Entity description / resolver / platform semantics (P2)."""

from __future__ import annotations

import importlib.util
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

import custom_components.carlinko.climate as climate_module
from custom_components.carlinko.climate import (
    CarlinkoClimate,
    _apply_legacy_climate_aliases,
)
from custom_components.carlinko.common.entity_descriptions import get_entity_description
from custom_components.carlinko.common.helpers import overlay_bool_caps
from custom_components.carlinko.cover import CarlinkoCover
from custom_components.carlinko.models.blob_fields import BlobFields
from custom_components.carlinko.models.entity_specs import (
    ENTITY_SPECS,
    get_entity_specs,
)
from custom_components.carlinko.models.entity_values import EntityValueResolver
from custom_components.carlinko.models.vehicle_state import VehicleState
from custom_components.carlinko.select import CarlinkoSelect
import homeassistant.components.climate as ha_climate
from homeassistant.components.climate import ClimateEntity, HVACMode
from homeassistant.components.cover import CoverEntityFeature
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    UnitOfLength,
    UnitOfPower,
    UnitOfPressure,
    UnitOfSpeed,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import EntityCategory


def _spec(key: str):
    return next(s for s in ENTITY_SPECS if s.key == key)


def test_energy_left_uses_energy_storage() -> None:
    desc = get_entity_description(_spec("energy_left"))
    assert desc.device_class == SensorDeviceClass.ENERGY_STORAGE
    assert desc.state_class == SensorStateClass.MEASUREMENT


def test_tpms_pressure_has_psi_unit() -> None:
    desc = get_entity_description(_spec("tyre_fl"))
    assert desc.device_class == SensorDeviceClass.PRESSURE
    assert desc.native_unit_of_measurement == UnitOfPressure.PSI


def test_distance_sensors_use_kilometers() -> None:
    for key in ("range", "odometer", "wltc_range", "fuel_range", "total_range"):
        desc = get_entity_description(_spec(key))
        assert desc.device_class == SensorDeviceClass.DISTANCE
        assert desc.native_unit_of_measurement == UnitOfLength.KILOMETERS


def test_speed_sensor_uses_kmh() -> None:
    desc = get_entity_description(_spec("speed"))
    assert desc.device_class == SensorDeviceClass.SPEED
    assert desc.native_unit_of_measurement == UnitOfSpeed.KILOMETERS_PER_HOUR
    assert desc.state_class == SensorStateClass.MEASUREMENT


def test_cover_features_open_close_only() -> None:
    coordinator = MagicMock()
    coordinator.store.get_vehicle_meta.return_value = {
        "plate": "P",
        "model": "M",
        "vin": "V",
    }
    coordinator.vehicle_data.return_value = {"vehicle": {"plate": "P", "model": "M"}}
    for key in ("windows", "sunroof"):
        cover = CarlinkoCover(coordinator, _spec(key), "veh-1")
        assert cover.supported_features == (
            CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE
        )
        assert CoverEntityFeature.SET_POSITION not in cover.supported_features


def test_vent_tilt_buttons_in_catalog() -> None:
    keys = {s.key for s in ENTITY_SPECS}
    assert "windows_vent" in keys
    assert "sunroof_tilt" in keys
    vents = get_entity_specs(
        platform="button",
        caps={"windows": {"vent": True}, "sunroof": {"tilt": True}},
    )
    vent_keys = {s.key for s in vents}
    assert "windows_vent" in vent_keys
    assert "sunroof_tilt" in vent_keys
    windows = next(s for s in ENTITY_SPECS if s.key == "windows")
    sunroof = next(s for s in ENTITY_SPECS if s.key == "sunroof")
    assert "vent" not in windows.commands
    assert "tilt" not in sunroof.commands


def test_no_engine_on_binary_in_catalog() -> None:
    assert "engine_on" not in {s.key for s in ENTITY_SPECS}
    assert any(s.key == "engine" and s.platform == "switch" for s in ENTITY_SPECS)


def test_cloud_rest_entities_in_catalog() -> None:
    by_key = {s.key: s for s in ENTITY_SPECS}
    for key in (
        "notice_unread",
        "maintain_last_project",
        "maintain_last_date",
        "maintain_last_odometer",
        "maintain_next_date",
        "maintain_next_odometer",
        "firmware_update_available",
        "firmware_offered_version",
        "firmware_upgrading",
        "vehicle_front",
        "vehicle_side",
        "vehicle_top",
    ):
        assert by_key[key].cloud_rest is True
    assert by_key["firmware_update_available"].platform == "binary_sensor"
    assert by_key["notice_unread"].platform == "sensor"
    assert by_key["vehicle_front"].platform == "image"
    assert by_key["vehicle_side"].platform == "image"
    assert by_key["vehicle_top"].platform == "image"


def test_status_binaries_gated_against_writable_twins() -> None:
    status_keys = {
        "defrost",
        "seat_heat_left",
        "seat_heat_right",
        "seat_vent_left",
        "seat_vent_right",
    }
    writable_keys = {
        "defrost_cmd",
        "seat_heat_l",
        "seat_heat_r",
        "seat_vent_l",
        "seat_vent_r",
    }

    without = {s.key for s in get_entity_specs(caps={})}
    assert status_keys <= without
    assert writable_keys.isdisjoint(without)

    with_caps = {
        "ac": {"defog": True},
        "seats": {"heatL": 3, "heatR": 3, "ventL": 3, "ventR": 3},
    }
    with_keys = {s.key for s in get_entity_specs(caps=with_caps)}
    assert status_keys.isdisjoint(with_keys)
    assert writable_keys <= with_keys


def test_seat_select_current_option_from_blob() -> None:
    coordinator = MagicMock()
    coordinator.store.get_vehicle_meta.return_value = {
        "plate": "P",
        "model": "M",
        "vin": "V",
    }
    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "seat_heat_l": 1,
    }
    coordinator.store.get_cost_config.return_value = {}
    select = CarlinkoSelect(coordinator, _spec("seat_heat_l"), "veh-1")
    assert select.current_option == "l1"

    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "seat_heat_l": 0,
    }
    assert select.current_option == "off"


def test_rear_selects_follow_blob() -> None:
    assert _spec("seat_vent_lr").has_live_state() is True
    assert _spec("seat_vent_rr").has_live_state() is True
    assert _spec("seat_heat_lr").has_live_state() is True
    assert _spec("seat_heat_rr").has_live_state() is True


def test_blob_decodes_rear_and_accessory_bytes() -> None:
    blob = bytearray(72)
    blob[34] = 3
    blob[36] = 2
    blob[39] = 1
    blob[41] = 2
    blob[64] = 1
    blob[65] = 1
    decoded: dict = {}
    BlobFields(bytes(blob), decoded).apply()
    assert decoded["seat_heat_lr"] == 3
    assert decoded["seat_heat_rr"] == 2
    assert decoded["seat_vent_lr"] == 1
    assert decoded["seat_vent_rr"] == 2
    assert decoded["windshield_heat"] is True
    assert decoded["steer_heat"] is True


def test_accessory_heat_switches_are_cap_gated() -> None:
    assert _spec("windshield_heat").when == "cap:windshieldHeat"
    assert _spec("steer_heat").when == "cap:steerHeat"
    without = {s.key for s in get_entity_specs(caps={})}
    assert "windshield_heat" not in without
    with_caps = {"windshieldHeat": True, "steerHeat": True}
    with_keys = {s.key for s in get_entity_specs(caps=with_caps)}
    assert "windshield_heat" in with_keys
    assert "steer_heat" in with_keys


def test_accessory_heat_overlay_on_shows_switches() -> None:
    cloud = {"windshieldHeat": False, "steerHeat": False}
    assert "windshield_heat" not in {s.key for s in get_entity_specs(caps=cloud)}
    overridden = overlay_bool_caps(cloud, {"windshieldHeat": "on", "steerHeat": "on"})
    keys = {s.key for s in get_entity_specs(caps=overridden)}
    assert "windshield_heat" in keys
    assert "steer_heat" in keys


def test_rear_right_vent_select_from_blob() -> None:
    coordinator = MagicMock()
    coordinator.store.get_vehicle_meta.return_value = {
        "plate": "P",
        "model": "M",
        "vin": "V",
    }
    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "seat_vent_rr": 2,
    }
    coordinator.store.get_cost_config.return_value = {}
    select = CarlinkoSelect(coordinator, _spec("seat_vent_rr"), "veh-1")
    assert select.current_option == "l2"


@pytest.mark.asyncio
async def test_climate_target_temp_from_caps() -> None:
    coordinator = MagicMock()
    coordinator.store.get_vehicle_meta.return_value = {
        "plate": "P",
        "model": "M",
        "vin": "V",
    }
    coordinator.caps_for.return_value = {
        "ac": {"temp": True, "min": 16, "max": 30, "step": 1}
    }
    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "ac_on": True,
        "ac_temp_calculated": 22,
    }
    coordinator.async_send_control = AsyncMock()

    climate = CarlinkoClimate(coordinator, _spec("climate"), "veh-1")
    assert climate.native_target_temperature == 22.0
    assert climate.min_temp == 16.0
    assert climate.max_temp == 30.0
    await climate.async_set_temperature(temperature=23)
    coordinator.async_send_control.assert_awaited_once_with(
        "741117", vehicle_id="veh-1"
    )


@pytest.mark.asyncio
async def test_climate_target_temp_raw_celsius_for_whole_degree_caps() -> None:
    coordinator = MagicMock()
    coordinator.store.get_vehicle_meta.return_value = {
        "plate": "P",
        "model": "M",
        "vin": "V",
    }
    coordinator.caps_for.return_value = {
        "ac": {"temp": True, "min": 15, "max": 31, "step": 1}
    }
    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "ac_on": True,
        "ac_temp": 22,
        "ac_temp_calculated": 22.0,
    }
    coordinator.async_send_control = AsyncMock()

    climate = CarlinkoClimate(coordinator, _spec("climate"), "veh-1")
    assert climate.target_temperature_step == 1.0

    await climate.async_set_temperature(temperature=22.0)
    coordinator.async_send_control.assert_awaited_with("741116", vehicle_id="veh-1")

    await climate.async_set_temperature(temperature=19.0)
    coordinator.async_send_control.assert_awaited_with("741113", vehicle_id="veh-1")

    await climate.async_set_temperature(temperature=15.0)
    coordinator.async_send_control.assert_awaited_with("74110F", vehicle_id="veh-1")

    await climate.async_set_temperature(temperature=31.0)
    coordinator.async_send_control.assert_awaited_with("74111F", vehicle_id="veh-1")


@pytest.mark.asyncio
async def test_climate_target_temp_half_degree_for_fractional_step_caps() -> None:
    coordinator = MagicMock()
    coordinator.store.get_vehicle_meta.return_value = {
        "plate": "P",
        "model": "M",
        "vin": "V",
    }
    coordinator.caps_for.return_value = {
        "ac": {"temp": True, "min": 15.5, "max": 30.5, "step": 0.5}
    }
    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "ac_on": True,
        "ac_temp": 49,
        "ac_temp_calculated": 24.5,
    }
    coordinator.async_send_control = AsyncMock()

    climate = CarlinkoClimate(coordinator, _spec("climate"), "veh-1")
    assert climate.native_target_temperature == 24.5
    assert climate.min_temp == 15.5
    assert climate.max_temp == 30.5
    assert climate.target_temperature_step == 0.5

    await climate.async_set_temperature(temperature=22.0)
    coordinator.async_send_control.assert_awaited_with("7411AC", vehicle_id="veh-1")

    await climate.async_set_temperature(temperature=24.5)
    coordinator.async_send_control.assert_awaited_with("7411B1", vehicle_id="veh-1")

    # Rounding (not truncation) of the half-degree byte: 21.3 -> 0x80+43=AB
    await climate.async_set_temperature(temperature=21.3)
    coordinator.async_send_control.assert_awaited_with("7411AB", vehicle_id="veh-1")

    await climate.async_set_temperature(temperature=14.0)
    coordinator.async_send_control.assert_awaited_with("74119F", vehicle_id="veh-1")

    await climate.async_set_temperature(temperature=32.0)
    coordinator.async_send_control.assert_awaited_with("7411BD", vehicle_id="veh-1")

    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "ac_on": False,
        "ac_temp": 255,
        "ac_temp_calculated": None,
    }
    assert climate.native_target_temperature is None


@pytest.mark.asyncio
async def test_climate_set_temperature_honours_hvac_mode() -> None:
    coordinator = MagicMock()
    coordinator.store.get_vehicle_meta.return_value = {
        "plate": "P",
        "model": "M",
        "vin": "V",
    }
    coordinator.caps_for.return_value = {
        "ac": {"temp": True, "min": 16, "max": 30, "step": 1}
    }
    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "ac_on": False,
    }
    coordinator.async_send_control = AsyncMock()

    climate = CarlinkoClimate(coordinator, _spec("climate"), "veh-1")
    # A setpoint alone powers the A/C on; no separate A/C-on command.
    await climate.async_set_temperature(temperature=21, hvac_mode=HVACMode.COOL)
    assert [c.args[0] for c in coordinator.async_send_control.await_args_list] == [
        "741115"
    ]

    # Turning off must not send the setpoint afterwards (it would re-enable).
    coordinator.async_send_control.reset_mock()
    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "ac_on": True,
    }
    await climate.async_set_temperature(temperature=21, hvac_mode=HVACMode.OFF)
    assert [c.args[0] for c in coordinator.async_send_control.await_args_list] == [
        "741000"
    ]

    coordinator.async_send_control.reset_mock()
    await climate.async_set_temperature(temperature=21)
    assert [c.args[0] for c in coordinator.async_send_control.await_args_list] == [
        "741115"
    ]

    # Explicit OFF must send 741000 even when cached telemetry says off
    # (telemetry can be stale, e.g. COOL sent moments before).
    coordinator.async_send_control.reset_mock()
    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "ac_on": False,
    }
    await climate.async_set_temperature(temperature=21, hvac_mode=HVACMode.OFF)
    assert [c.args[0] for c in coordinator.async_send_control.await_args_list] == [
        "741000"
    ]


def _climate_for_caps(ac_caps: dict, *, ac_on: bool = False):
    coordinator = MagicMock()
    coordinator.store.get_vehicle_meta.return_value = {
        "plate": "P",
        "model": "M",
        "vin": "V",
    }
    coordinator.caps_for.return_value = {"ac": {"temp": True, **ac_caps}}
    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "ac_on": ac_on,
    }
    coordinator.async_send_control = AsyncMock()
    climate = CarlinkoClimate(coordinator, _spec("climate"), "veh-1")
    return climate, coordinator


@pytest.mark.asyncio
async def test_climate_set_temperature_accepts_string_hvac_mode() -> None:
    climate, coordinator = _climate_for_caps({"min": 16, "max": 30, "step": 1})
    await climate.async_set_temperature(temperature=21, hvac_mode="cool")
    coordinator.async_send_control.assert_awaited_once_with(
        "741115", vehicle_id="veh-1"
    )

    coordinator.async_send_control.reset_mock()
    await climate.async_set_temperature(temperature=21, hvac_mode="off")
    coordinator.async_send_control.assert_awaited_once_with(
        "741000", vehicle_id="veh-1"
    )


@pytest.mark.parametrize(
    "mode",
    [
        HVACMode.HEAT,
        HVACMode.AUTO,
        HVACMode.DRY,
        HVACMode.FAN_ONLY,
        HVACMode.HEAT_COOL,
        "bogus",
    ],
)
@pytest.mark.asyncio
async def test_climate_set_temperature_rejects_unsupported_mode(mode) -> None:
    climate, coordinator = _climate_for_caps({"min": 16, "max": 30, "step": 1})
    with pytest.raises(ServiceValidationError):
        await climate.async_set_temperature(temperature=21, hvac_mode=mode)
    coordinator.async_send_control.assert_not_awaited()


@pytest.mark.parametrize(
    ("ac_caps", "expected"),
    [
        # whole-degree caps -> raw °C byte
        ({"min": 16, "max": 30, "step": 1}, "741115"),
        ({"min": 16, "max": 30, "step": 2}, "741115"),
        # half-degree caps and unknown/unusable step -> 0.1.13 offset byte
        ({"min": 15.5, "max": 30.5, "step": 0.5}, "7411AA"),
        ({"min": 16, "max": 30, "step": 0}, "7411AA"),
        ({"min": 16, "max": 30}, "7411AA"),
        ({"min": 16, "max": 30, "step": "bad"}, "7411AA"),
        ({"min": 16, "max": 30, "step": -1}, "7411AA"),
        ({"min": 16, "max": 30, "step": "nan"}, "7411AA"),
        ({"min": 16, "max": 30, "step": 10**500}, "7411AA"),
        ({"min": 16, "max": 30, "step": True}, "7411AA"),
        ({"min": 16, "max": 30, "step": False}, "7411AA"),
        # non-finite bounds fall back to the defaults 16..30 while a valid
        # whole-degree step still selects the raw byte
        ({"min": "nan", "max": "inf", "step": 1}, "741115"),
    ],
)
@pytest.mark.asyncio
async def test_climate_setpoint_encoding_from_caps_step(
    ac_caps: dict, expected: str
) -> None:
    climate, coordinator = _climate_for_caps(ac_caps)
    await climate.async_set_temperature(temperature=21)
    coordinator.async_send_control.assert_awaited_once_with(
        expected, vehicle_id="veh-1"
    )


@pytest.mark.asyncio
async def test_climate_whole_degree_rounding_and_clamp() -> None:
    climate, coordinator = _climate_for_caps({"min": 15, "max": 31, "step": 1})

    await climate.async_set_temperature(temperature=21.6)
    coordinator.async_send_control.assert_awaited_with("741116", vehicle_id="veh-1")

    await climate.async_set_temperature(temperature=22.4)
    coordinator.async_send_control.assert_awaited_with("741116", vehicle_id="veh-1")

    await climate.async_set_temperature(temperature=10.0)
    coordinator.async_send_control.assert_awaited_with("74110F", vehicle_id="veh-1")

    await climate.async_set_temperature(temperature=40.0)
    coordinator.async_send_control.assert_awaited_with("74111F", vehicle_id="veh-1")


@pytest.mark.parametrize("bad_temp", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.asyncio
async def test_climate_set_temperature_rejects_non_finite(bad_temp: float) -> None:
    climate, coordinator = _climate_for_caps({"min": 15, "max": 31, "step": 1})
    with pytest.raises(ServiceValidationError):
        await climate.async_set_temperature(temperature=bad_temp)
    coordinator.async_send_control.assert_not_awaited()


@pytest.mark.asyncio
async def test_climate_malformed_bounds_fall_back_to_defaults() -> None:
    climate, coordinator = _climate_for_caps({"min": "nan", "max": "inf", "step": 1})
    assert climate.min_temp == 16.0
    assert climate.max_temp == 30.0
    await climate.async_set_temperature(temperature=40.0)
    coordinator.async_send_control.assert_awaited_once_with(
        "74111E", vehicle_id="veh-1"
    )

    climate, coordinator = _climate_for_caps({"min": 0, "max": 1e308})
    with pytest.raises(ServiceValidationError):
        await climate.async_set_temperature(temperature=1e308)
    coordinator.async_send_control.assert_not_awaited()

    # Huge raw temperature values are rejected without sending anything.
    climate, coordinator = _climate_for_caps({"min": 16, "max": 30, "step": 1})
    await climate.async_set_temperature(temperature=10**500)
    coordinator.async_send_control.assert_not_awaited()


@pytest.mark.asyncio
async def test_climate_rejects_unencodable_setpoint() -> None:
    climate, coordinator = _climate_for_caps({"min": -5, "max": 70, "step": 1})
    with pytest.raises(ServiceValidationError):
        await climate.async_set_temperature(temperature=-10)
    coordinator.async_send_control.assert_not_awaited()

    climate, coordinator = _climate_for_caps({"min": 0, "max": 70, "step": 0.5})
    with pytest.raises(ServiceValidationError):
        await climate.async_set_temperature(temperature=70)
    coordinator.async_send_control.assert_not_awaited()


def test_climate_uses_native_temperature_api() -> None:
    assert "native_target_temperature" in CarlinkoClimate.__dict__
    assert "_attr_native_temperature_unit" in CarlinkoClimate.__dict__
    if hasattr(ClimateEntity, "native_target_temperature"):
        assert "target_temperature" not in CarlinkoClimate.__dict__
        assert "_attr_temperature_unit" not in CarlinkoClimate.__dict__


def test_legacy_climate_aliases_follow_core_api() -> None:
    class _NewCore:
        native_target_temperature = property(lambda self: 22.0)

    class _NewEntity:
        native_target_temperature = property(lambda self: 22.0)
        _attr_native_temperature_unit = "C"

    _apply_legacy_climate_aliases(_NewEntity, _NewCore)
    assert "target_temperature" not in _NewEntity.__dict__
    assert "_attr_temperature_unit" not in _NewEntity.__dict__

    class _OldCore:
        pass

    class _OldEntity:
        native_target_temperature = property(lambda self: 22.0)
        _attr_native_temperature_unit = "C"

    _apply_legacy_climate_aliases(_OldEntity, _OldCore)
    assert isinstance(_OldEntity.__dict__["target_temperature"], property)
    assert _OldEntity._attr_temperature_unit == "C"


def test_climate_module_wires_legacy_aliases_for_old_core(monkeypatch) -> None:
    class _LegacyClimateEntity:
        """Stand-in for a pre-2026.11 ClimateEntity without the native_* API."""

    monkeypatch.setattr(ha_climate, "ClimateEntity", _LegacyClimateEntity)
    name = "custom_components.carlinko._climate_legacy_probe"
    spec = importlib.util.spec_from_file_location(name, climate_module.__file__)
    assert spec is not None and spec.loader is not None
    probe = importlib.util.module_from_spec(spec)
    sys.modules[name] = probe
    try:
        spec.loader.exec_module(probe)
        assert "target_temperature" in probe.CarlinkoClimate.__dict__
        assert probe.CarlinkoClimate._attr_temperature_unit == "°C"
    finally:
        sys.modules.pop(name, None)


class _DummyStore:
    def get_cost_config(self) -> dict:
        return {}


def test_regen_power_sensor_description() -> None:
    desc = get_entity_description(_spec("regen_power"))
    assert desc.device_class == SensorDeviceClass.POWER
    assert desc.state_class == SensorStateClass.MEASUREMENT
    assert desc.native_unit_of_measurement == UnitOfPower.KILO_WATT
    assert desc.entity_category == EntityCategory.DIAGNOSTIC
    assert "regen_power" in {s.key for s in get_entity_specs(platform="sensor")}


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        # idle T-Box, no connector: bytes 62-63 carry the braking regen power
        (
            {
                "charging": {"state": 0},
                "charge_mode": 0,
                "charge_power_calculated": 27.6,
            },
            27.6,
        ),
        (
            {
                "charging": {"state": 0},
                "charge_mode": 0,
                "charge_power_calculated": 0.0,
            },
            0.0,
        ),
        # charging: plugged in, the same bytes are charge power, no braking
        ({"charging": {"state": 1}, "charge_power_calculated": 12.3}, 0.0),
        # other charging-session states and unknown codes claim nothing
        (
            {
                "charging": {"state": 2},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 3},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 4},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 5},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 9},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 255},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        # bool / float / unhashable are not charge_state codes
        (
            {
                "charging": {"state": False},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": True},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 0.0},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": []},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        # connector code present (AC, DC, unknown code) or no raw byte: not braking
        (
            {
                "charging": {"state": 0},
                "charge_mode": 1,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 0},
                "charge_mode": 16,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 0},
                "charge_mode": 2,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 0},
                "charge_mode": 255,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        ({"charging": {"state": 0}, "charge_power_calculated": 12.3}, None),
        (
            {
                "charging": {"state": 0},
                "charge_mode": False,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 0},
                "charge_mode": -1,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 0},
                "charge_mode": 0.0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        # charging with the field absent or None still reads 0.0 (AC and DC)
        ({"charging": {"state": 1}}, 0.0),
        ({"charging": {"state": 1}, "charge_power_calculated": None}, 0.0),
        (
            {
                "charging": {"state": 1},
                "charge_mode": 1,
                "charge_power_calculated": 12.3,
            },
            0.0,
        ),
        (
            {
                "charging": {"state": 1},
                "charge_mode": 16,
                "charge_power_calculated": 12.3,
            },
            0.0,
        ),
        # idle with the field absent or None stays unknown
        ({"charging": {"state": 0}, "charge_mode": 0}, None),
        (
            {
                "charging": {"state": 0},
                "charge_mode": 0,
                "charge_power_calculated": None,
            },
            None,
        ),
        # negative and float codes are not idle (charge_mode 0 so the
        # charge_state guard is what has to reject them)
        (
            {
                "charging": {"state": -1},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        (
            {
                "charging": {"state": 1.0},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        # charge state missing / unknown (even with a live value + no connector)
        ({"charging": {}, "charge_mode": 0, "charge_power_calculated": 12.3}, None),
        (
            {
                "charging": {"state": None},
                "charge_mode": 0,
                "charge_power_calculated": 12.3,
            },
            None,
        ),
        ({"charging": None, "charge_mode": 0, "charge_power_calculated": 12.3}, None),
        ({"charge_mode": 0, "charge_power_calculated": 12.3}, None),
        ({}, None),
    ],
)
def test_regen_power_only_reads_the_field_while_idle(state: dict, expected) -> None:
    spec = _spec("regen_power")
    resolver = EntityValueResolver(_DummyStore())
    value = resolver.resolve_value(spec, state)
    assert value == expected
    if expected is not None:
        assert isinstance(value, float)


def test_regen_power_end_to_end_from_blob() -> None:
    """Blob bytes 56 (charge_mode), 57 (charge_state) and 62-63 decide both."""
    vs = VehicleState()
    vs.update_metadata({"vehicle": {"model": "Omoda E5"}})
    blob = bytearray(73)
    blob[28] = 82
    blob[62:64] = (0x0114).to_bytes(2, "big")  # 276 * 0.1 = 27.6 kW
    resolver = EntityValueResolver(_DummyStore())

    def _resolve(charge_mode: int, charge_state: int) -> tuple:
        blob[56] = charge_mode
        blob[57] = charge_state
        state = vs.update_data(blob.hex())
        return (
            resolver.resolve_value(_spec("regen_power"), state),
            resolver.resolve_value(_spec("charge_power"), state),
        )

    # idle T-Box, no connector: the pair is braking regen
    assert _resolve(0, 0) == (27.6, 0)
    # AC / DC charging: the same bytes are charge power, no braking
    assert _resolve(1, 1) == (0.0, 27.6)
    assert _resolve(16, 1) == (0.0, 27.6)
    # a connector code while the state still reads idle is not braking
    assert _resolve(1, 0) == (None, 0)
    assert _resolve(16, 0) == (None, 0)
    # an unknown connector code is not braking either
    assert _resolve(2, 0) == (None, 0)
    # charging-session states (complete/stop) with no connector stay unknown
    assert _resolve(0, 2) == (None, 0)
    assert _resolve(0, 5) == (None, 0)


def test_regen_power_first_frame_short_is_unknown() -> None:
    """A first frame shorter than EXTENDED carries no charge fields.

    Later short frames keep the previous values: VehicleState.update_data
    starts from the last state and BlobFields skips sections the blob does
    not reach (the integration-wide behaviour for every EXTENDED field).
    """
    vs = VehicleState()
    vs.update_metadata({"vehicle": {"model": "Omoda E5"}})
    blob = bytearray(40)
    blob[28] = 82
    state = vs.update_data(blob.hex())
    resolver = EntityValueResolver(_DummyStore())
    assert resolver.resolve_value(_spec("regen_power"), state) is None
    assert resolver.resolve_value(_spec("charge_power"), state) == 0


def test_charge_power_ignores_a_rate_when_inactive() -> None:
    """charge_power's own gate: a rate without an active session is not power."""
    resolver = EntityValueResolver(_DummyStore())
    state = {"charging": {"active": False, "state": 0, "rate_kw": 27.6}}
    assert resolver.resolve_value(_spec("charge_power"), state) == 0


def test_data_age_counts_minutes_since_last_frame() -> None:
    import time

    spec = _spec("data_age")
    resolver = EntityValueResolver(_DummyStore())
    assert spec.platform == "sensor"
    assert spec.resolve == "data_age"
    assert spec.unit == "min"
    assert spec.cloud_rest is True
    assert get_entity_description(spec).entity_category == EntityCategory.DIAGNOSTIC
    now = time.time()
    value = resolver.resolve_value(spec, {"updated_ts": now - 600})
    assert value == pytest.approx(10.0, abs=0.2)
    # frame_ts (content changes) wins over updated_ts (every replayed frame)
    value = resolver.resolve_value(spec, {"frame_ts": now - 600, "updated_ts": now})
    assert value == pytest.approx(10.0, abs=0.2)
    # clock skew / future timestamp never reads negative
    assert resolver.resolve_value(spec, {"updated_ts": now + 600}) == 0.0
    assert resolver.resolve_value(spec, {}) is None
    assert resolver.resolve_value(spec, {"updated_ts": None}) is None
    assert resolver.resolve_value(spec, {"frame_ts": None}) is None
    assert resolver.resolve_value(spec, {"updated_ts": "garbage"}) is None
    assert resolver.resolve_value(spec, {"updated_ts": True}) is None
    assert resolver.resolve_value(spec, {"updated_ts": 0}) is None
    assert resolver.resolve_value(spec, {"updated_ts": -10}) is None
    assert resolver.resolve_value(spec, {"updated_ts": float("nan")}) is None
    assert resolver.resolve_value(spec, {"updated_ts": float("inf")}) is None
    assert resolver.resolve_value(spec, {"updated_ts": 10**400}) is None


def test_replayed_identical_blob_is_not_a_fresh_report() -> None:
    vs = VehicleState()
    vs.update_metadata({"vehicle": {"model": "Jaecoo 7 PHEV"}})
    blob = bytearray(73)
    blob[28] = 82
    blob[57] = 0
    blob[56] = 0
    blob[62:64] = (0x0114).to_bytes(2, "big")
    hexstr = blob.hex()

    first = vs.update_data(hexstr)
    assert first["online"] is True
    assert first["frame_ts"] == first["updated_ts"]

    # the cloud says the car is offline; it replays the same cached frame
    vs.data["online"] = False
    frame_ts = vs.data["frame_ts"]
    replayed = vs.update_data(hexstr)
    assert replayed["online"] is False
    assert replayed["frame_ts"] == frame_ts

    # a frame whose content changed is the car talking again
    blob[29] = 0x11
    fresh = vs.update_data(blob.hex())
    assert fresh["online"] is True
    assert fresh["frame_ts"] == fresh["updated_ts"]


def test_seeded_frame_marker_ignores_replay_after_restart() -> None:
    vs = VehicleState()
    vs.update_metadata({"vehicle": {"model": "Jaecoo 7 PHEV"}})
    blob = bytearray(73)
    blob[28] = 82
    blob[57] = 0
    blob[56] = 0
    first = vs.update_data(blob.hex())
    digest, frame_ts = vs.last_frame_hash, first["frame_ts"]
    assert digest and frame_ts

    restarted = VehicleState()
    restarted.update_metadata({"vehicle": {"model": "Jaecoo 7 PHEV"}})
    restarted.seed_frame(digest, frame_ts)
    assert restarted.data["frame_ts"] == frame_ts
    replay = restarted.update_data(blob.hex())
    assert replay["online"] is False
    assert replay["frame_ts"] == frame_ts

    # a malformed frame that raises must not move the stored hash
    with pytest.raises(ValueError):
        restarted.update_data("zz")
    assert restarted.last_frame_hash == digest
    after = restarted.update_data(blob.hex())
    assert after["online"] is False
    assert after["frame_ts"] == frame_ts


def test_online_sensor_is_cloud_rest() -> None:
    online = _spec("online")
    assert online.cloud_rest is True
    assert online.data_path == "online"
