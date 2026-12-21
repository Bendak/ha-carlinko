"""Location capability, store merge, device_tracker entity."""

from __future__ import annotations

import os
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.carlinko.common.consts import (
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_REGION,
    DOMAIN,
    STORAGE_VERSION,
)
from custom_components.carlinko.common.helpers import (
    interpret_device_locate_code,
    valid_coordinates,
    vehicle_unique_id,
)
from custom_components.carlinko.device_tracker import (
    CarlinkoDeviceTracker,
    _async_drop_orphan_trackers,
)
from custom_components.carlinko.managers.coordinator import (
    CarlinkoCoordinator,
    VehicleRuntime,
)
from custom_components.carlinko.managers.store import CarlinkoStore, ha_storage_key
from custom_components.carlinko.models.exceptions import AuthError
from custom_components.carlinko.models.entity_specs import (
    ENTITY_SPECS,
    get_entity_specs,
)
from homeassistant.components.device_tracker import SourceType
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store


def test_interpret_device_locate_code() -> None:
    assert interpret_device_locate_code("0000") is True
    assert interpret_device_locate_code("0") is True
    assert interpret_device_locate_code("50049") is False
    assert interpret_device_locate_code("50052") is True
    assert interpret_device_locate_code("50053") is True
    assert interpret_device_locate_code("-1") is None
    assert interpret_device_locate_code("") is None
    assert interpret_device_locate_code(None) is None
    assert interpret_device_locate_code("boom") is None


def test_location_spec_gated_by_cap() -> None:
    assert any(
        s.key == "location" and s.platform == "device_tracker" for s in ENTITY_SPECS
    )
    assert not get_entity_specs(platform="device_tracker", caps={})
    specs = get_entity_specs(platform="device_tracker", caps={"location": True})
    assert [s.key for s in specs] == ["location"]


def test_set_vehicles_preserves_location_meta() -> None:
    path = tempfile.mktemp(suffix=".json")
    try:
        store = CarlinkoStore(path=path)
        store.set_vehicles(
            {
                "v1": {
                    "device_sn": "s1",
                    "plate": "AAA",
                    "model": "J5",
                    "vin": "VIN1",
                    "location_supported": True,
                    "location_has_fix": True,
                    "location_lat": 1.5,
                    "location_lng": 2.5,
                    "location_address": "Somewhere",
                }
            }
        )
        store.set_vehicles(
            {
                "v1": {
                    "device_sn": "s1",
                    "plate": "AAA-NEW",
                    "model": "J5",
                    "vin": "VIN1",
                }
            }
        )
        meta = store.get_vehicle_meta("v1")
        assert meta["plate"] == "AAA-NEW"
        assert meta["location_supported"] is True
        assert meta["location_has_fix"] is True
        assert meta["location_lat"] == 1.5
        assert meta["location_lng"] == 2.5
        assert meta["location_address"] == "Somewhere"
    finally:
        if os.path.isfile(path):
            os.unlink(path)


def test_set_vehicles_preserves_rest_meta() -> None:
    path = tempfile.mktemp(suffix=".json")
    try:
        store = CarlinkoStore(path=path)
        store.set_vehicles(
            {
                "v1": {
                    "device_sn": "s1",
                    "plate": "AAA",
                    "model": "J5",
                    "vin": "VIN1",
                    "notice_last_poll": 123.0,
                    "notice_seen_ids": ["n1"],
                    "firmware_current_version": "1.2.3",
                }
            }
        )
        store.set_vehicles(
            {
                "v1": {
                    "device_sn": "s1",
                    "plate": "AAA-NEW",
                    "model": "J5",
                    "vin": "VIN1",
                }
            }
        )
        meta = store.get_vehicle_meta("v1")
        assert meta["plate"] == "AAA-NEW"
        assert meta["notice_last_poll"] == 123.0
        assert meta["notice_seen_ids"] == ["n1"]
        assert meta["firmware_current_version"] == "1.2.3"
    finally:
        if os.path.isfile(path):
            os.unlink(path)


def test_set_vehicles_strips_api_row() -> None:
    path = tempfile.mktemp(suffix=".json")
    try:
        store = CarlinkoStore(path=path)
        store.set_vehicles(
            {
                "v1": {
                    "device_sn": "s1",
                    "plate": "AAA",
                    "model": "J5",
                    "vin": "VIN1",
                    "api_row": {"vehicleId": "v1", "brand": "JAECOO"},
                }
            }
        )
        store.set_vehicles(
            {
                "v1": {
                    "device_sn": "s1",
                    "plate": "AAA-NEW",
                    "model": "J5",
                    "vin": "VIN1",
                }
            }
        )
        meta = store.get_vehicle_meta("v1")
        assert meta["plate"] == "AAA-NEW"
        assert "api_row" not in meta
    finally:
        if os.path.isfile(path):
            os.unlink(path)


def test_update_vehicle_location_meta() -> None:
    path = tempfile.mktemp(suffix=".json")
    try:
        store = CarlinkoStore(path=path)
        store.set_vehicles(
            {"v1": {"device_sn": "s1", "plate": "P", "model": "M", "vin": "V"}}
        )
        store.update_vehicle_location_meta(
            "v1",
            supported=True,
            lat=32.1,
            lng=34.8,
            address="Tel Aviv",
            updated=123.0,
        )
        meta = store.get_vehicle_meta("v1")
        assert meta["location_supported"] is True
        assert meta["location_lat"] == 32.1
        assert meta["location_lng"] == 34.8
        assert meta["location_address"] == "Tel Aviv"
        assert meta["location_updated"] == 123.0
    finally:
        if os.path.isfile(path):
            os.unlink(path)


def test_device_tracker_coords_and_unavailable() -> None:
    coordinator = MagicMock()
    coordinator.store.get_vehicle_meta.return_value = {
        "plate": "P",
        "model": "M",
        "vin": "V",
    }
    coordinator.is_available.return_value = True
    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "location": {"lat": None, "lng": None, "address": None},
    }
    spec = next(s for s in ENTITY_SPECS if s.key == "location")
    entity = CarlinkoDeviceTracker(coordinator, spec, "veh-1")
    assert entity.available is False
    assert entity.latitude is None
    assert entity.source_type == SourceType.GPS
    assert entity.extra_state_attributes == {}

    coordinator.vehicle_data.return_value = {
        "vehicle": {"plate": "P", "model": "M"},
        "location": {"lat": 32.0, "lng": 34.0, "address": "Home"},
    }
    assert entity.available is True
    assert entity.latitude == 32.0
    assert entity.longitude == 34.0
    assert entity.extra_state_attributes == {"address": "Home"}


@pytest.mark.parametrize(
    ("lat", "lng", "expected"),
    [
        (-29.92, -51.18, True),
        (90.0, 180.0, True),
        (-90.0, -180.0, True),
        (0.0, 0.0, False),
        (0.0, 10.0, True),
        (10.0, 0.0, True),
        (104.333228, 217.262079, False),  # T-Box without fix answers 0000 + junk
        (90.0001, 0.0, False),
        (0.0, 180.5, False),
        (float("nan"), 10.0, False),
        (float("inf"), 10.0, False),
        (10.0, float("nan"), False),
        (10.0, float("inf"), False),
        (None, None, False),
        ("", "", False),
        ("abc", "def", False),
        (True, True, False),  # bools are not coordinates
        (False, False, False),
        (10**400, 0.0, False),  # overflow is not a coordinate
    ],
)
def test_valid_coordinates(lat, lng, expected) -> None:
    assert valid_coordinates(lat, lng) is expected


def _coordinator(hass: HomeAssistant) -> CarlinkoCoordinator:
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="carlinko-loc-test",
        data={
            CONF_EMAIL: "user@example.com",
            CONF_PASSWORD: "secret",
            CONF_REGION: "sam",
        },
    )
    entry.add_to_hass(hass)
    store = CarlinkoStore(
        hass, ha_store=Store(hass, STORAGE_VERSION, ha_storage_key(entry.entry_id))
    )
    store.set_vehicles(
        {"veh-1": {"device_sn": "sn-1", "plate": "P", "model": "M", "vin": "V"}}
    )
    return CarlinkoCoordinator(hass, entry, store, MagicMock())


def _runtime(coord: CarlinkoCoordinator) -> VehicleRuntime:
    rt = VehicleRuntime(
        vehicle_id="veh-1",
        device_sn="sn-1",
        meta=coord.store.get_vehicle_meta("veh-1"),
    )
    coord._vehicles["veh-1"] = rt
    return rt


@pytest.mark.asyncio
async def test_probe_location_rejects_junk_fix(hass: HomeAssistant) -> None:
    coord = _coordinator(hass)
    # Junk coordinates from a previous run must be purged, not kept
    coord.store.update_vehicle_location_meta(
        "veh-1", supported=True, lat=104.333228, lng=217.262079, updated=1.0
    )
    rt = _runtime(coord)
    rt.vehicle_state.data["location"] = {"lat": 104.333228, "lng": 217.262079}
    junk = {
        "code": "0000",
        "data": {"lat": 104.333228, "lng": 217.262079, "address": ""},
    }
    with patch.object(
        coord.api, "device_locate", new_callable=AsyncMock, return_value=junk
    ):
        await coord._probe_location("veh-1")

    meta = coord.store.get_vehicle_meta("veh-1")
    assert meta["location_supported"] is True
    assert meta.get("location_has_fix") is not True
    assert meta.get("location_lat") is None
    assert meta.get("location_lng") is None
    assert rt.vehicle_state.data.get("location", {}).get("lat") is None
    # runtime meta is refreshed from what the probe just stored
    assert rt.meta.get("location_supported") is True
    # no map entity is offered while no valid fix exists
    assert coord.caps_for("veh-1").get("location") is not True


@pytest.mark.asyncio
async def test_probe_location_accepts_real_fix(hass: HomeAssistant) -> None:
    coord = _coordinator(hass)
    rt = _runtime(coord)
    good = {
        "code": "0000",
        "data": {"lat": -29.92, "lng": -51.18, "address": "Canoas"},
    }
    with patch.object(
        coord.api, "device_locate", new_callable=AsyncMock, return_value=good
    ):
        await coord._probe_location("veh-1")

    meta = coord.store.get_vehicle_meta("veh-1")
    assert meta["location_supported"] is True
    assert meta["location_has_fix"] is True
    assert meta["location_lat"] == -29.92
    assert meta["location_lng"] == -51.18
    assert meta["location_address"] == "Canoas"
    assert meta["location_updated"] is not None
    assert rt.vehicle_state.data["location"]["lat"] == -29.92
    assert coord.caps_for("veh-1").get("location") is True


@pytest.mark.asyncio
async def test_poll_online_drives_online_sensor(hass: HomeAssistant) -> None:
    coord = _coordinator(hass)
    rt = _runtime(coord)
    rt.vehicle_state.data["online"] = True
    with patch.object(
        coord.api, "is_online", new_callable=AsyncMock, return_value=False
    ):
        await coord._poll_online_and_locations()
    assert rt.vehicle_state.data["online"] is False

    # unknown answer (None) keeps the last known value
    with patch.object(
        coord.api, "is_online", new_callable=AsyncMock, return_value=None
    ):
        await coord._poll_online_and_locations()
    assert rt.vehicle_state.data["online"] is False

    with patch.object(
        coord.api, "is_online", new_callable=AsyncMock, return_value=True
    ):
        await coord._poll_online_and_locations()
    assert rt.vehicle_state.data["online"] is True


@pytest.mark.asyncio
async def test_poll_online_skips_location_when_offline(hass: HomeAssistant) -> None:
    coord = _coordinator(hass)
    _runtime(coord)
    coord.store.update_vehicle_location_meta("veh-1", supported=True)
    with (
        patch.object(
            coord.api, "is_online", new_callable=AsyncMock, return_value=False
        ),
        patch.object(coord.api, "device_locate", new_callable=AsyncMock) as locate,
    ):
        await coord._poll_online_and_locations()
    locate.assert_not_called()


def test_caps_for_legacy_store_uses_valid_coordinates(hass: HomeAssistant) -> None:
    """Stores from before location_has_fix are judged by their coordinates."""
    coord = _coordinator(hass)
    coord.store.update_vehicle_meta(
        "veh-1",
        location_supported=True,
        location_lat=-29.92,
        location_lng=-51.18,
    )
    assert coord.caps_for("veh-1").get("location") is True

    coord.store.update_vehicle_meta(
        "veh-1", location_lat=104.333228, location_lng=217.262079
    )
    assert coord.caps_for("veh-1").get("location") is not True


@pytest.mark.asyncio
async def test_has_fix_is_sticky_across_transient_replies(
    hass: HomeAssistant,
) -> None:
    coord = _coordinator(hass)
    _runtime(coord)
    good = {"code": "0000", "data": {"lat": -29.92, "lng": -51.18, "address": "X"}}
    with patch.object(
        coord.api, "device_locate", new_callable=AsyncMock, return_value=good
    ):
        await coord._probe_location("veh-1")
    assert coord.store.get_vehicle_meta("veh-1")["location_has_fix"] is True

    # 50052 (no data) must not clear the flag
    with patch.object(
        coord.api,
        "device_locate",
        new_callable=AsyncMock,
        return_value={"code": "50052", "msg": "fail", "data": None},
    ):
        await coord._probe_location("veh-1")
    meta = coord.store.get_vehicle_meta("veh-1")
    assert meta["location_has_fix"] is True
    assert coord.caps_for("veh-1").get("location") is True

    # junk keeps the last valid fix and the flag
    with patch.object(
        coord.api,
        "device_locate",
        new_callable=AsyncMock,
        return_value={
            "code": "0000",
            "data": {"lat": 104.333228, "lng": 217.262079, "address": ""},
        },
    ):
        await coord._probe_location("veh-1")
    meta = coord.store.get_vehicle_meta("veh-1")
    assert meta["location_has_fix"] is True
    assert meta["location_lat"] == -29.92
    assert meta["location_lng"] == -51.18
    assert coord.caps_for("veh-1").get("location") is True


@pytest.mark.asyncio
async def test_probe_half_junk_is_still_junk(hass: HomeAssistant) -> None:
    """A reply with lat but no lng is junk too: stored junk must be purged."""
    coord = _coordinator(hass)
    rt = _runtime(coord)
    # junk left by 0.1.21
    coord.store.update_vehicle_location_meta(
        "veh-1", supported=True, lat=104.333228, lng=217.262079, updated=1.0
    )
    junk = {
        "code": "0000",
        "data": {"lat": 104.333228, "lng": None, "address": "Somewhere"},
    }
    with patch.object(
        coord.api, "device_locate", new_callable=AsyncMock, return_value=junk
    ):
        await coord._probe_location("veh-1")
    meta = coord.store.get_vehicle_meta("veh-1")
    assert meta.get("location_address") is None
    assert meta.get("location_lat") is None
    assert meta.get("location_lng") is None
    assert meta.get("location_has_fix") is not True
    assert rt.vehicle_state.data.get("location", {}).get("address") is None


@pytest.mark.asyncio
async def test_probe_address_alone_is_not_stored(hass: HomeAssistant) -> None:
    """A reply with an address but no coordinates must not persist it."""
    coord = _coordinator(hass)
    _runtime(coord)
    reply = {
        "code": "0000",
        "data": {"lat": None, "lng": None, "address": "Somewhere"},
    }
    with patch.object(
        coord.api, "device_locate", new_callable=AsyncMock, return_value=reply
    ):
        await coord._probe_location("veh-1")
    meta = coord.store.get_vehicle_meta("veh-1")
    assert meta.get("location_address") is None
    assert meta.get("location_has_fix") is not True


@pytest.mark.asyncio
async def test_poll_online_none_still_probes_location(hass: HomeAssistant) -> None:
    coord = _coordinator(hass)
    _runtime(coord)
    coord.store.update_vehicle_location_meta("veh-1", supported=True)
    with (
        patch.object(coord.api, "is_online", new_callable=AsyncMock, return_value=None),
        patch.object(
            coord.api,
            "device_locate",
            new_callable=AsyncMock,
            return_value={"code": "50052", "data": None},
        ) as locate,
    ):
        assert await coord._poll_online_and_locations() is True
    locate.assert_awaited_once()


@pytest.mark.asyncio
async def test_startup_online_poll_does_not_probe(hass: HomeAssistant) -> None:
    coord = _coordinator(hass)
    rt = _runtime(coord)
    rt.vehicle_state.data["online"] = True
    coord.store.update_vehicle_location_meta("veh-1", supported=True)
    with (
        patch.object(
            coord.api, "is_online", new_callable=AsyncMock, return_value=False
        ) as online,
        patch.object(coord.api, "device_locate", new_callable=AsyncMock) as locate,
    ):
        assert await coord._poll_online_and_locations(probe=False) is True
    online.assert_awaited_once()
    locate.assert_not_called()
    assert rt.vehicle_state.data["online"] is False

    # online car, probe=False: the flag is set but no locate call is made
    rt.vehicle_state.data["online"] = False
    with (
        patch.object(coord.api, "is_online", new_callable=AsyncMock, return_value=True),
        patch.object(coord.api, "device_locate", new_callable=AsyncMock) as locate,
    ):
        assert await coord._poll_online_and_locations(probe=False) is True
    locate.assert_not_called()
    assert rt.vehicle_state.data["online"] is True


@pytest.mark.asyncio
async def test_poll_online_failure_skips_location_probe(
    hass: HomeAssistant,
) -> None:
    coord = _coordinator(hass)
    _runtime(coord)
    coord.store.update_vehicle_location_meta("veh-1", supported=True)
    with (
        patch.object(
            coord.api,
            "is_online",
            new_callable=AsyncMock,
            side_effect=RuntimeError("boom"),
        ),
        patch.object(coord.api, "device_locate", new_callable=AsyncMock) as locate,
    ):
        assert await coord._poll_online_and_locations() is True
    locate.assert_not_called()


@pytest.mark.asyncio
async def test_poll_online_auth_error_in_probe_stops_the_loop(
    hass: HomeAssistant,
) -> None:
    coord = _coordinator(hass)
    _runtime(coord)
    coord.store.update_vehicle_location_meta("veh-1", supported=True)
    with (
        patch.object(coord.api, "is_online", new_callable=AsyncMock, return_value=True),
        patch.object(
            coord.api,
            "device_locate",
            new_callable=AsyncMock,
            side_effect=AuthError("dead"),
        ),
        patch.object(
            coord, "_async_handle_auth_failure", new_callable=AsyncMock
        ) as handle,
    ):
        assert await coord._poll_online_and_locations() is False
    handle.assert_awaited_once()


@pytest.mark.asyncio
async def test_location_poll_loop_stops_when_auth_dead(hass: HomeAssistant) -> None:
    import asyncio

    coord = _coordinator(hass)

    async def fake_wait_for(coro, timeout=None):
        coro.close()
        await asyncio.sleep(0)
        raise asyncio.TimeoutError

    with (
        patch(
            "custom_components.carlinko.managers.coordinator.asyncio.wait_for",
            new=fake_wait_for,
        ),
        patch.object(
            coord,
            "_poll_online_and_locations",
            new_callable=AsyncMock,
            return_value=False,
        ) as poll,
        patch.object(coord, "_publish_data") as publish,
    ):
        async with asyncio.timeout(5):
            await coord._location_poll_loop()
    poll.assert_awaited_once()
    publish.assert_not_called()


@pytest.mark.asyncio
async def test_poll_online_unknown_and_stale_marks_offline(
    hass: HomeAssistant,
) -> None:
    import time

    coord = _coordinator(hass)
    rt = _runtime(coord)
    rt.vehicle_state.data["online"] = True
    rt.last_update_ts = time.time() - 99999
    with patch.object(
        coord.api, "is_online", new_callable=AsyncMock, return_value=None
    ):
        await coord._poll_online_and_locations()
    assert rt.vehicle_state.data["online"] is False

    # fresh last_update_ts (cached replays) does not hide a stale frame_ts
    rt.vehicle_state.data["online"] = True
    rt.last_update_ts = time.time()
    rt.vehicle_state.data["frame_ts"] = time.time() - 99999
    with patch.object(
        coord.api, "is_online", new_callable=AsyncMock, return_value=None
    ):
        await coord._poll_online_and_locations()
    assert rt.vehicle_state.data["online"] is False

    # a brand-new runtime (no timestamp at all) is not marked offline
    rt.vehicle_state.data["online"] = True
    rt.vehicle_state.data["frame_ts"] = None
    rt.last_update_ts = 0.0
    with patch.object(
        coord.api, "is_online", new_callable=AsyncMock, return_value=None
    ):
        await coord._poll_online_and_locations()
    assert rt.vehicle_state.data["online"] is True


@pytest.mark.asyncio
async def test_poll_online_auth_error_stops_the_loop(hass: HomeAssistant) -> None:
    coord = _coordinator(hass)
    _runtime(coord)
    with (
        patch.object(
            coord.api,
            "is_online",
            new_callable=AsyncMock,
            side_effect=AuthError("dead"),
        ),
        patch.object(
            coord, "_async_handle_auth_failure", new_callable=AsyncMock
        ) as handle,
        patch.object(coord.api, "device_locate", new_callable=AsyncMock) as locate,
    ):
        assert await coord._poll_online_and_locations() is False
    handle.assert_awaited_once()
    locate.assert_not_called()


def test_drop_orphan_trackers_removes_only_unwanted(hass: HomeAssistant) -> None:
    from homeassistant.helpers import entity_registry as er

    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="carlinko-drop-test",
        data={
            CONF_EMAIL: "user@example.com",
            CONF_PASSWORD: "secret",
            CONF_REGION: "sam",
        },
    )
    entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    kept = ent_reg.async_get_or_create(
        "device_tracker",
        DOMAIN,
        vehicle_unique_id("veh-1", "location"),
        suggested_object_id="kept",
        config_entry=entry,
    )
    gone = ent_reg.async_get_or_create(
        "device_tracker",
        DOMAIN,
        vehicle_unique_id("veh-2", "location"),
        suggested_object_id="gone",
        config_entry=entry,
    )
    sensor = ent_reg.async_get_or_create(
        "sensor",
        DOMAIN,
        vehicle_unique_id("veh-1", "battery"),
        suggested_object_id="kept_battery",
        config_entry=entry,
    )
    no_fix = ent_reg.async_get_or_create(
        "device_tracker",
        DOMAIN,
        vehicle_unique_id("veh-3", "location"),
        suggested_object_id="nofix",
        config_entry=entry,
    )
    coord = MagicMock()
    coord.vehicle_ids = ["veh-1", "veh-3"]
    coord.caps_for.side_effect = lambda vid: (
        {"location": True} if vid == "veh-1" else {}
    )

    _async_drop_orphan_trackers(hass, entry, coord)

    assert ent_reg.async_get(kept.entity_id) is not None
    assert ent_reg.async_get(sensor.entity_id) is not None
    assert ent_reg.async_get(gone.entity_id) is None
    assert ent_reg.async_get(no_fix.entity_id) is None


def test_clear_location_does_not_reseed_from_meta(hass: HomeAssistant) -> None:
    coord = _coordinator(hass)
    rt = _runtime(coord)
    coord.store.update_vehicle_location_meta(
        "veh-1", supported=True, has_fix=True, lat=-29.92, lng=-51.18, updated=1.0
    )
    rt.vehicle_state.data["location"] = {"lat": -29.92, "lng": -51.18}
    coord._apply_location_to_runtime("veh-1", clear=True)
    assert rt.vehicle_state.data["location"].get("lat") is None


def test_seed_location_ignores_stored_junk(hass: HomeAssistant) -> None:
    coord = _coordinator(hass)
    rt = _runtime(coord)
    coord.store.update_vehicle_meta(
        "veh-1", location_lat=104.333228, location_lng=217.262079
    )
    coord._apply_location_to_runtime("veh-1")
    assert rt.vehicle_state.data.get("location", {}).get("lat") is None


def test_frame_marker_persisted_and_reseeded(hass: HomeAssistant) -> None:
    import time

    coord = _coordinator(hass)
    rt = _runtime(coord)
    blob = bytearray(73)
    blob[28] = 82
    blob[57] = 0
    blob[56] = 0
    state = rt.vehicle_state.update_data(blob.hex())

    coord._remember_frame_marker("veh-1", rt)
    meta = coord.store.get_vehicle_meta("veh-1")
    assert meta["frame_hash"] == rt.vehicle_state.last_frame_hash
    assert meta["frame_ts"] == state["frame_ts"]
    assert isinstance(meta["frame_marker_ts"], float)

    # a frame handled by the coordinator persists the marker by itself
    coord.store.update_vehicle_meta("veh-1", frame_hash=None, frame_marker_ts=0.0)
    rt.meta = coord.store.get_vehicle_meta("veh-1")
    blob2 = bytearray(blob)
    blob2[30] = 0x33
    handled = rt.vehicle_state.update_data(blob2.hex())
    coord._handle_frame("veh-1", handled)
    meta = coord.store.get_vehicle_meta("veh-1")
    assert meta["frame_hash"] == rt.vehicle_state.last_frame_hash

    # a second different frame inside the throttle window is not written
    blob[29] = 0x22
    rt.vehicle_state.update_data(blob.hex())
    coord._remember_frame_marker("veh-1", rt)
    meta = coord.store.get_vehicle_meta("veh-1")
    assert meta["frame_hash"] != rt.vehicle_state.last_frame_hash

    # after the throttle window the marker follows the new frame
    coord.store.update_vehicle_meta("veh-1", frame_marker_ts=time.time() - 3600)
    rt.meta = coord.store.get_vehicle_meta("veh-1")
    coord._remember_frame_marker("veh-1", rt)
    meta = coord.store.get_vehicle_meta("veh-1")
    assert meta["frame_hash"] == rt.vehicle_state.last_frame_hash

    # a fresh runtime reseeds the hash from the store
    rt2 = VehicleRuntime(vehicle_id="veh-1", device_sn="sn-1", meta=meta)
    coord._vehicles["veh-1"] = rt2
    coord._seed_frame_marker("veh-1")
    assert rt2.vehicle_state.last_frame_hash == meta["frame_hash"]
