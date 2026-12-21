"""Coordinator auth-failure and multi-vehicle tests."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.carlinko.common.consts import (
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_REGION,
    DOMAIN,
    EVENT_NOTICE,
    STORAGE_VERSION,
)
from custom_components.carlinko.managers.coordinator import (
    CarlinkoCoordinator,
    VehicleRuntime,
)
from custom_components.carlinko.managers.store import CarlinkoStore, ha_storage_key
from custom_components.carlinko.models.control_reply import ControlReply
from custom_components.carlinko.models.exceptions import AuthError
from custom_components.carlinko.models.vehicle_state import VehicleState
from custom_components.carlinko.services import (
    SERVICE_GET_NOTICES,
    _coordinator_for_vehicle,
    async_setup_services,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store

_VEHICLES = [
    {
        "vehicleId": "veh-1",
        "deviceId": "sn-1",
        "licenseNumber": "AAA111",
        "model": "J5",
        "vin": "VIN1",
    },
    {
        "vehicleId": "veh-2",
        "deviceId": "sn-2",
        "licenseNumber": "BBB222",
        "model": "J7",
        "vin": "VIN2",
    },
]


def _entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="user@example.com",
        data={
            CONF_EMAIL: "user@example.com",
            CONF_PASSWORD: "secret",
            CONF_REGION: "sea",
        },
    )


def _store(hass: HomeAssistant, entry: MockConfigEntry) -> CarlinkoStore:
    return CarlinkoStore(
        hass,
        ha_store=Store(hass, STORAGE_VERSION, ha_storage_key(entry.entry_id)),
    )


@pytest.mark.asyncio
async def test_async_start_auth_error(hass: HomeAssistant) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    store = _store(hass, entry)
    store.data = {"token": "dead"}
    session = MagicMock()
    coordinator = CarlinkoCoordinator(hass, entry, store, session)

    with (
        patch.object(coordinator.api, "sync_server_time", new_callable=AsyncMock),
        patch.object(coordinator.api, "login", new_callable=AsyncMock) as login,
        patch.object(entry, "async_start_reauth") as start_reauth,
    ):
        login.side_effect = AuthError("login failed")
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator.async_start()
        start_reauth.assert_called_once_with(hass)
        assert coordinator.api.token == ""
        assert store.data.get("token") == ""


@pytest.mark.asyncio
async def test_async_start_multi_vehicle(hass: HomeAssistant) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    store = _store(hass, entry)
    store.data = {}
    session = MagicMock()
    coordinator = CarlinkoCoordinator(hass, entry, store, session)

    with (
        patch.object(coordinator.api, "sync_server_time", new_callable=AsyncMock),
        patch.object(
            coordinator.api, "login", new_callable=AsyncMock, return_value="tok"
        ),
        patch.object(
            coordinator.api,
            "async_list_vehicles",
            new_callable=AsyncMock,
            return_value=_VEHICLES,
        ),
        patch.object(coordinator, "_start_ws"),
        patch.object(coordinator, "_async_wait_for_stream", new_callable=AsyncMock),
        patch.object(
            coordinator.api,
            "device_locate",
            new_callable=AsyncMock,
            return_value={"code": "50052", "msg": "fail", "data": None},
        ),
        patch.object(
            coordinator.api,
            "get_higher_firmware",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            coordinator.api,
            "get_notice_unread_count",
            new_callable=AsyncMock,
            return_value={},
        ),
        patch.object(
            coordinator.api,
            "get_notices",
            new_callable=AsyncMock,
            return_value={"total": 0, "data": []},
        ),
        patch.object(
            coordinator.api,
            "get_maintain_page",
            new_callable=AsyncMock,
            return_value={"total": 0, "data": []},
        ),
    ):
        await coordinator.async_start()
        await coordinator.async_stop()

    assert set(coordinator.vehicle_ids) == {"veh-1", "veh-2"}
    assert "veh-1" in store.get_vehicles()
    assert "veh-2" in store.get_vehicles()
    assert store.get_vehicles()["veh-1"]["plate"] == "AAA111"
    assert store.get_vehicles()["veh-2"]["plate"] == "BBB222"
    assert store.get_vehicles()["veh-1"].get("location_supported") is True


@pytest.mark.asyncio
async def test_vehicle_list_add_remove(hass: HomeAssistant) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    store = _store(hass, entry)
    store.data = {}
    session = MagicMock()
    coordinator = CarlinkoCoordinator(hass, entry, store, session)

    with (
        patch.object(coordinator.api, "sync_server_time", new_callable=AsyncMock),
        patch.object(
            coordinator.api, "login", new_callable=AsyncMock, return_value="tok"
        ),
        patch.object(
            coordinator.api,
            "async_list_vehicles",
            new_callable=AsyncMock,
            return_value=[_VEHICLES[0]],
        ),
        patch.object(coordinator, "_start_ws"),
        patch.object(coordinator, "_stop_ws"),
        patch.object(coordinator, "_async_wait_for_stream", new_callable=AsyncMock),
        patch.object(
            coordinator.api,
            "device_locate",
            new_callable=AsyncMock,
            return_value={"code": "50052", "msg": "fail", "data": None},
        ),
        patch.object(
            coordinator.api,
            "get_higher_firmware",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            coordinator.api,
            "get_notice_unread_count",
            new_callable=AsyncMock,
            return_value={},
        ),
        patch.object(
            coordinator.api,
            "get_notices",
            new_callable=AsyncMock,
            return_value={"total": 0, "data": []},
        ),
        patch.object(
            coordinator.api,
            "get_maintain_page",
            new_callable=AsyncMock,
            return_value={"total": 0, "data": []},
        ),
    ):
        await coordinator.async_start()
        assert coordinator.vehicle_ids == ["veh-1"]

        events: list[tuple[str, set[str], set[str]]] = []

        def _listen(vid: str, added: set[str], removed: set[str]) -> None:
            events.append((vid, added, removed))

        coordinator.register_entity_listener(_listen)
        coordinator._sync_vehicles_from_rows(_VEHICLES)
        assert set(coordinator.vehicle_ids) == {"veh-1", "veh-2"}
        assert any(e[0] == "veh-2" for e in events)

        coordinator._sync_vehicles_from_rows([_VEHICLES[1]])
        assert coordinator.vehicle_ids == ["veh-2"]
        assert any(e[0] == "veh-1" and e[2] for e in events)

        await coordinator.async_stop()


@pytest.mark.asyncio
async def test_async_send_control_auth_error(hass: HomeAssistant) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    store = _store(hass, entry)
    store.data = {
        "token": "dead",
        "vehicles": {
            "v1": {"vehicle_id": "v1", "device_sn": "s1", "plate": "P", "model": "M"}
        },
        "vehicle_id": "v1",
        "device_sn": "s1",
    }
    session = MagicMock()
    coordinator = CarlinkoCoordinator(hass, entry, store, session)
    coordinator.api.token = "dead"

    coordinator._vehicles["v1"] = VehicleRuntime(
        vehicle_id="v1",
        device_sn="s1",
        meta=store.get_vehicle_meta("v1"),
        vehicle_state=VehicleState(),
    )

    with (
        patch.object(
            coordinator.api, "send_control", new_callable=AsyncMock
        ) as send_control,
        patch.object(entry, "async_start_reauth") as start_reauth,
    ):
        send_control.side_effect = AuthError("relogin failed")
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator.async_send_control("740100", vehicle_id="v1")
        start_reauth.assert_called_once_with(hass)


@pytest.mark.asyncio
async def test_async_send_control_tbox_refusal_raises(hass: HomeAssistant) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    store = _store(hass, entry)
    store.data = {
        "token": "tok",
        "vehicles": {
            "v1": {"vehicle_id": "v1", "device_sn": "s1", "plate": "P", "model": "M"}
        },
    }
    coordinator = CarlinkoCoordinator(hass, entry, store, MagicMock())
    coordinator._vehicles["v1"] = VehicleRuntime(
        vehicle_id="v1",
        device_sn="s1",
        meta=store.get_vehicle_meta("v1"),
        vehicle_state=VehicleState(),
    )

    with patch.object(
        coordinator.api,
        "send_control",
        new_callable=AsyncMock,
        return_value=ControlReply(
            opcode="740100",
            cloud_code="0000",
            mode="encrypted-relogin-retry",
            result_code="44",
            accepted=False,
            permission_denied=True,
            encoding_understood=True,
            relogin_retried=True,
            reason="No operation permission (0x44)",
        ),
    ):
        with pytest.raises(HomeAssistantError):
            await coordinator.async_send_control("740100", vehicle_id="v1")


@pytest.mark.asyncio
async def test_auth_failure_logs_warning(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    store = _store(hass, entry)
    coordinator = CarlinkoCoordinator(hass, entry, store, MagicMock())

    with (
        caplog.at_level(logging.WARNING),
        patch.object(entry, "async_start_reauth"),
    ):
        await coordinator._async_handle_auth_failure(AuthError("token dead"))

    assert any("auth failure source=" in r.message for r in caplog.records)
    assert any("starting reauth flow" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_notice_poll_bootstrap_then_dedup(hass: HomeAssistant) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    store = _store(hass, entry)
    store.data = {
        "vehicles": {
            "veh-1": {
                "vehicle_id": "veh-1",
                "device_sn": "sn-1",
                "plate": "AAA",
                "model": "J5",
            }
        }
    }
    coordinator = CarlinkoCoordinator(hass, entry, store, MagicMock())
    rt = VehicleRuntime(
        vehicle_id="veh-1",
        device_sn="sn-1",
        meta=store.get_vehicle_meta("veh-1"),
        vehicle_state=VehicleState(),
    )
    coordinator._vehicles["veh-1"] = rt
    coordinator._seed_rest_slices_from_meta("veh-1")

    events: list[dict] = []

    def _capture(event) -> None:
        events.append(dict(event.data))

    hass.bus.async_listen(EVENT_NOTICE, _capture)

    unread = {
        "vehicleNoticeVo": {"count": 1},
        "controlNoticeVo": {"count": 0},
    }
    page = {
        "total": 1,
        "data": [
            {
                "noticeId": "n1",
                "title": "Door open",
                "contents": "Driver door",
                "createdTime": "2026-01-01T00:00:00",
            }
        ],
    }

    with (
        patch.object(
            coordinator.api,
            "get_notice_unread_count",
            new_callable=AsyncMock,
            return_value=unread,
        ),
        patch.object(
            coordinator.api,
            "get_notices",
            new_callable=AsyncMock,
            return_value=page,
        ),
    ):
        await coordinator._poll_notices_vehicle("veh-1")
        await hass.async_block_till_done()
        assert events == []
        assert "n1" in store.get_vehicle_meta("veh-1").get("notice_seen_ids")

        await coordinator._poll_notices_vehicle("veh-1")
        await hass.async_block_till_done()
        assert events == []

        page2 = {
            "total": 2,
            "data": [
                {
                    "noticeId": "n2",
                    "title": "New alert",
                    "contents": "Body",
                    "createdTime": "2026-01-02T00:00:00",
                },
                page["data"][0],
            ],
        }
        coordinator.api.get_notice_unread_count = AsyncMock(
            return_value={
                "vehicleNoticeVo": {"count": 2},
                "controlNoticeVo": {"count": 0},
            }
        )
        coordinator.api.get_notices = AsyncMock(return_value=page2)
        await coordinator._poll_notices_vehicle("veh-1")
        await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0]["notice_id"] == "n2"
    assert events[0]["vehicle_id"] == "veh-1"
    assert rt.vehicle_state.data["notices"]["unread"] == 2


@pytest.mark.asyncio
async def test_service_rejects_unknown_vehicle(hass: HomeAssistant) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    store = _store(hass, entry)
    coordinator = CarlinkoCoordinator(hass, entry, store, MagicMock())
    entry.runtime_data = coordinator
    coordinator._vehicles["veh-1"] = VehicleRuntime(
        vehicle_id="veh-1",
        device_sn="sn-1",
        meta={"vehicle_id": "veh-1", "device_sn": "sn-1"},
    )
    async_setup_services(hass)

    with pytest.raises(HomeAssistantError):
        _coordinator_for_vehicle(hass, "missing-veh")

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_GET_NOTICES,
            {"vehicle_id": "missing-veh"},
            blocking=True,
            return_response=True,
        )


@pytest.mark.asyncio
async def test_rest_state_poll_skipped_when_connected(hass: HomeAssistant) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    store = _store(hass, entry)
    coordinator = CarlinkoCoordinator(hass, entry, store, MagicMock())
    rt = VehicleRuntime(
        vehicle_id="veh-1",
        device_sn="sn-1",
        meta={"vehicle_id": "veh-1", "device_sn": "sn-1"},
        connected=True,
    )
    coordinator._vehicles["veh-1"] = rt

    with patch.object(
        coordinator.api, "get_vehicle_state", new_callable=AsyncMock
    ) as get_state:
        await coordinator._poll_rest_state_vehicle("veh-1")
        get_state.assert_not_called()


@pytest.mark.asyncio
async def test_rest_state_poll_applies_blob_when_disconnected(
    hass: HomeAssistant,
) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    store = _store(hass, entry)
    coordinator = CarlinkoCoordinator(hass, entry, store, MagicMock())
    vs = VehicleState()
    rt = VehicleRuntime(
        vehicle_id="veh-1",
        device_sn="sn-1",
        meta={"vehicle_id": "veh-1", "device_sn": "sn-1"},
        vehicle_state=vs,
        connected=False,
    )
    coordinator._vehicles["veh-1"] = rt

    blob = "00" * 80
    with (
        patch.object(
            coordinator.api,
            "get_vehicle_state",
            new_callable=AsyncMock,
            return_value={"code": "0000", "data": blob},
        ),
        patch.object(
            vs, "update_data", return_value={"battery": 50, "updated_ts": 1.0}
        ) as update_data,
        patch.object(coordinator, "_handle_frame") as handle_frame,
    ):
        await coordinator._poll_rest_state_vehicle("veh-1")
        update_data.assert_called_once_with(blob)
        handle_frame.assert_called_once()
        assert handle_frame.call_args.args[0] == "veh-1"


def _runtime(plate: str = "AAA111", vin: str = "VIN1", sn: str = "sn-1"):
    return SimpleNamespace(
        meta={"plate": plate, "model": "J7", "vin": vin}, device_sn=sn
    )


def _entry_uid(unique_id: str) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=unique_id,
        data={
            CONF_EMAIL: "user@example.com",
            CONF_PASSWORD: "secret",
            CONF_REGION: "sea",
        },
    )


def _coord(hass: HomeAssistant, entry: MockConfigEntry) -> CarlinkoCoordinator:
    return CarlinkoCoordinator(hass, entry, _store(hass, entry), MagicMock())


def _register(hass, entry, vehicle_id: str, object_id: str):
    registry = dr.async_get(hass)
    return registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, vehicle_id)},
        name=object_id,
    )


class _LegacyRegistry:
    """Standalone pre-2026.8 registry stub: no entry-scoped lookup API."""

    def __init__(self, device, calls: list) -> None:
        self._device = device
        self._calls = calls
        self.lookups: list = []

    def async_get_device(self, *, identifiers=None, connections=None):
        self.lookups.append(identifiers)
        return self._device

    def async_update_device(self, device_id, **kwargs) -> None:
        self._calls.append((device_id, kwargs))

    def async_remove_device(self, device_id) -> None:  # pragma: no cover
        raise AssertionError("async_remove_device used without the 2026.8 lookup API")


@pytest.mark.asyncio
async def test_refresh_device_lookup_is_scoped_to_entry(hass: HomeAssistant) -> None:
    entry_a = _entry_uid("a@example.com")
    entry_b = _entry_uid("b@example.com")
    entry_a.add_to_hass(hass)
    entry_b.add_to_hass(hass)
    registry = dr.async_get(hass)
    dev_a = _register(hass, entry_a, "veh-1", "car_a")
    dev_b = _register(hass, entry_b, "veh-1", "car_b")

    coordinator = _coord(hass, entry_a)
    coordinator._vehicles = {"veh-1": _runtime()}
    coordinator._async_refresh_device("veh-1")

    assert registry.async_get(dev_a.id).name == "AAA111"
    assert registry.async_get(dev_b.id).name == dev_b.name

    # Entry C has no device for a vehicle id that entry B does own.
    entry_c = _entry_uid("c@example.com")
    entry_c.add_to_hass(hass)
    dev_b9 = _register(hass, entry_b, "veh-9", "car_b9")
    coordinator_c = _coord(hass, entry_c)
    coordinator_c._vehicles = {"veh-9": _runtime(plate="CCC999")}
    coordinator_c._async_refresh_device("veh-9")

    assert registry.async_get(dev_b9.id).name == dev_b9.name


@pytest.mark.asyncio
async def test_remove_device_detaches_only_this_entry(hass: HomeAssistant) -> None:
    entry_a = _entry_uid("a@example.com")
    entry_b = _entry_uid("b@example.com")
    entry_a.add_to_hass(hass)
    entry_b.add_to_hass(hass)
    registry = dr.async_get(hass)
    dev_a1 = _register(hass, entry_a, "veh-1", "car_a1")
    dev_a2 = _register(hass, entry_a, "veh-2", "car_a2")
    dev_b2 = _register(hass, entry_b, "veh-2", "car_b2")

    coordinator = _coord(hass, entry_a)
    with patch("homeassistant.helpers.device_registry.report_usage") as report:
        coordinator._async_remove_device("veh-2")

    assert registry.async_get(dev_a2.id) is None
    assert registry.async_get(dev_a1.id) is not None
    assert registry.async_get(dev_b2.id) is not None
    report.assert_not_called()


@pytest.mark.asyncio
async def test_cleanup_stale_devices_keeps_live_and_other_entries(
    hass: HomeAssistant,
) -> None:
    entry_a = _entry_uid("a@example.com")
    entry_b = _entry_uid("b@example.com")
    entry_a.add_to_hass(hass)
    entry_b.add_to_hass(hass)
    registry = dr.async_get(hass)
    dev_live = _register(hass, entry_a, "veh-1", "car_live")
    dev_stale = _register(hass, entry_a, "veh-gone", "car_stale")
    dev_other = _register(hass, entry_b, "veh-gone", "car_other")

    coordinator = _coord(hass, entry_a)
    coordinator._vehicles = {"veh-1": _runtime()}
    with patch("homeassistant.helpers.device_registry.report_usage") as report:
        coordinator._async_cleanup_stale_devices()

    assert registry.async_get(dev_stale.id) is None
    assert registry.async_get(dev_live.id) is not None
    assert registry.async_get(dev_other.id) is not None
    report.assert_not_called()


@pytest.mark.asyncio
async def test_device_lookup_falls_back_on_old_registry(hass: HomeAssistant) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    coordinator = _coord(hass, entry)
    device = SimpleNamespace(id="dev-legacy")
    calls: list = []
    legacy = _LegacyRegistry(device, calls)

    with patch(
        "custom_components.carlinko.managers.coordinator.dr.async_get",
        return_value=legacy,
    ):
        assert coordinator._async_get_vehicle_device("veh-1") is device
        coordinator._async_remove_vehicle_device(device)

    assert legacy.lookups == [{(DOMAIN, "veh-1")}]
    assert calls == [("dev-legacy", {"remove_config_entry_id": entry.entry_id})]


@pytest.mark.asyncio
async def test_async_start_auth_error_in_online_poll(hass: HomeAssistant) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    store = _store(hass, entry)
    store.data = {}
    coordinator = CarlinkoCoordinator(hass, entry, store, MagicMock())

    with (
        patch.object(coordinator.api, "sync_server_time", new_callable=AsyncMock),
        patch.object(
            coordinator.api, "login", new_callable=AsyncMock, return_value="tok"
        ),
        patch.object(
            coordinator.api,
            "async_list_vehicles",
            new_callable=AsyncMock,
            return_value=_VEHICLES,
        ),
        patch.object(coordinator, "_start_ws"),
        patch.object(coordinator, "_async_wait_for_stream", new_callable=AsyncMock),
        patch.object(
            coordinator.api,
            "device_locate",
            new_callable=AsyncMock,
            return_value={"code": "50052", "msg": "fail", "data": None},
        ),
        patch.object(
            coordinator.api,
            "get_higher_firmware",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(
            coordinator.api,
            "get_notice_unread_count",
            new_callable=AsyncMock,
            return_value={},
        ),
        patch.object(
            coordinator.api,
            "get_notices",
            new_callable=AsyncMock,
            return_value={"total": 0, "data": []},
        ),
        patch.object(
            coordinator.api,
            "get_maintain_page",
            new_callable=AsyncMock,
            return_value={"total": 0, "data": []},
        ),
        patch.object(
            coordinator.api,
            "is_online",
            new_callable=AsyncMock,
            side_effect=AuthError("dead"),
        ),
        patch.object(
            coordinator, "_async_handle_auth_failure", new_callable=AsyncMock
        ) as handle,
    ):
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator.async_start()
    handle.assert_awaited()
