"""Tests for AES-128-ECB crypto, T-Box reply parsing, and ApiClient control flow."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.carlinko.common.crypto import build_control_payload, encrypt_ecb
from custom_components.carlinko.managers.api_client import ApiClient
from custom_components.carlinko.models.control_reply import (
    parse_auth_time_reply,
    parse_control_reply,
)
from custom_components.carlinko.models.exceptions import AuthError

SYNTHETIC_VIN = "TESTVIN0000000001"
SYNTHETIC_UID = "12345"
SYNTHETIC_SN = "TESTSN0000000001"


class _FakeStore:
    def __init__(self, data: dict) -> None:
        self.data = dict(data)
        self.set_user_id_calls: list[str] = []
        self.set_prefers_plain_calls: list[tuple[str, bool]] = []

    def load(self) -> dict:
        return self.data

    def set_token(self, token: str) -> dict:
        self.data["token"] = token
        return self.data

    def get_user_id(self) -> str:
        return str(self.data.get("user_id") or "").strip()

    def set_user_id(self, user_id: str | None) -> dict:
        uid = str(user_id or "").strip()
        self.data["user_id"] = uid
        self.set_user_id_calls.append(uid)
        return self.data

    def get_prefers_plain_control(self, vehicle_id: str) -> bool:
        return bool(self.get_vehicle_meta(vehicle_id).get("control_plain"))

    def set_prefers_plain_control(self, vehicle_id: str, prefers_plain: bool) -> dict:
        vid = str(vehicle_id)
        flag = bool(prefers_plain)
        vehicles = self.data.setdefault("vehicles", {})
        meta = dict(vehicles.get(vid) or {"vehicle_id": vid})
        meta["control_plain"] = flag
        vehicles[vid] = meta
        self.set_prefers_plain_calls.append((vid, flag))
        return meta

    def get_vehicles(self) -> dict:
        return dict(self.data.get("vehicles") or {})

    def get_vehicle_meta(self, vehicle_id: str) -> dict:
        return dict(self.get_vehicles().get(str(vehicle_id)) or {})


def _make_client(store_data: dict) -> tuple[ApiClient, _FakeStore]:
    store = _FakeStore(store_data)
    client = ApiClient("user@example.com", "secret", "sea", store, MagicMock())
    return client, store


def test_aes_fips197_vector() -> None:
    ct = encrypt_ecb(
        bytes.fromhex("000102030405060708090a0b0c0d0e0f"),
        bytes.fromhex("00112233445566778899aabbccddeeff"),
    )
    assert ct.hex() == "69c4e0d86a7b0430d8cdb78070b4c55a"


@pytest.mark.parametrize("opcode", ["741001", "741000", "741118"])
def test_build_control_payload_synthetic_frame(opcode: str) -> None:
    nonce = bytes.fromhex("0102030405060708")
    got = build_control_payload(opcode, SYNTHETIC_VIN, SYNTHETIC_UID, rand=nonce)

    raw_frame = (
        bytes.fromhex(opcode)
        + SYNTHETIC_VIN.encode("ascii")
        + SYNTHETIC_UID.encode("ascii")
    )
    padded = raw_frame + b"\x00" * ((-len(raw_frame)) % 16)
    expected_key = bytes.fromhex("A0F47CB6677BE6A3" + nonce.hex())
    expected = "66" + nonce.hex() + encrypt_ecb(expected_key, padded).hex()
    assert got == expected
    assert got.startswith("66" + nonce.hex())
    assert len(got) == 2 + 16 + len(padded) * 2


@pytest.mark.parametrize(
    ("opcode", "vin", "user_id", "rand"),
    [
        ("", SYNTHETIC_VIN, SYNTHETIC_UID, None),
        ("ZZZZZZ", SYNTHETIC_VIN, SYNTHETIC_UID, None),
        ("740100", "", SYNTHETIC_UID, None),
        ("740100", SYNTHETIC_VIN, "", None),
        ("740100", SYNTHETIC_VIN, SYNTHETIC_UID, b"short"),
    ],
)
def test_build_control_payload_raises_on_bad_input(
    opcode: str, vin: str, user_id: str, rand: bytes | None
) -> None:
    with pytest.raises(ValueError):
        build_control_payload(opcode, vin, user_id, rand=rand)


def test_build_control_payload_with_extra_bytes() -> None:
    nonce = bytes.fromhex("0a0b0c0d0e0f1011")
    extra = b"\x00" + (694000000).to_bytes(4, "big")
    got = build_control_payload(
        "7801", SYNTHETIC_VIN, SYNTHETIC_UID, rand=nonce, extra=extra
    )

    raw_frame = (
        bytes.fromhex("7801")
        + SYNTHETIC_VIN.encode("ascii")
        + SYNTHETIC_UID.encode("ascii")
        + extra
    )
    padded = raw_frame + b"\x00" * ((-len(raw_frame)) % 16)
    key = bytes.fromhex("A0F47CB6677BE6A3" + nonce.hex())
    assert got == "66" + nonce.hex() + encrypt_ecb(key, padded).hex()
    assert len(got) == 2 + 16 + len(padded) * 2


@pytest.mark.parametrize("bad_extra", ["x", 5, True, "", None, [0]])
def test_build_control_payload_extra_must_be_bytes(bad_extra: object) -> None:
    with pytest.raises(ValueError):
        build_control_payload(
            "7801",
            SYNTHETIC_VIN,
            SYNTHETIC_UID,
            extra=bad_extra,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ({"code": "0000", "data": f"{SYNTHETIC_SN}__780100"}, True),
        ({"code": "0", "data": f"{SYNTHETIC_SN}__780100"}, True),
        ({"code": 0, "data": f"{SYNTHETIC_SN}__780100"}, True),
        ({"data": f"{SYNTHETIC_SN}__780100"}, False),
        ({"code": None, "data": f"{SYNTHETIC_SN}__780100"}, False),
        ({"code": "", "data": f"{SYNTHETIC_SN}__780100"}, False),
        ({"code": "0000", "data": f"{SYNTHETIC_SN}__780144"}, False),
        ({"code": "0000", "data": f"{SYNTHETIC_SN}__78010044"}, False),
        ({"code": "0000", "data": f"{SYNTHETIC_SN}__780100xx"}, False),
        ({"code": "0000", "data": f"{SYNTHETIC_SN}__7404"}, False),
        ({"code": "0000", "data": "7801"}, False),
        ({"code": "0000", "data": 780100}, False),
        ({"code": "50006", "data": f"{SYNTHETIC_SN}__780100"}, False),
        ({"code": "0000", "data": None}, False),
        ({"code": "0000"}, False),
        (None, False),
    ],
)
def test_parse_auth_time_reply(response: dict | None, expected: bool) -> None:
    assert parse_auth_time_reply(response) is expected


@pytest.mark.parametrize(
    ("end_time", "is_some"),
    [
        ("2048-11-26 02:59:59", True),
        ("2020-01-01 00:00:00", False),
        ("2200-01-01 00:00:00", False),
        ("not-a-date", False),
        ("", False),
        (None, False),
    ],
)
def test_auth_time_seconds_left(end_time: str | None, is_some: bool) -> None:
    left = ApiClient._auth_time_seconds_left({"endTime": end_time})
    assert (left is not None) is is_some
    if left is not None:
        assert 0 < left <= 0xFFFFFFFF


def test_auth_time_seconds_left_exact_boundaries() -> None:
    end = "2048-11-26 02:59:59"
    at_end = datetime(2048, 11, 26, 2, 59, 59, tzinfo=timezone.utc)
    row = {"endTime": end}
    assert ApiClient._auth_time_seconds_left(row, now=at_end) is None
    assert (
        ApiClient._auth_time_seconds_left(row, now=at_end - timedelta(seconds=1)) == 1
    )
    assert (
        ApiClient._auth_time_seconds_left(row, now=at_end + timedelta(seconds=1))
        is None
    )
    # a naive now is read as UTC (same answer as the aware one)
    assert (
        ApiClient._auth_time_seconds_left(row, now=datetime(2048, 11, 26, 2, 59, 58))
        == 1
    )

    top = at_end + timedelta(seconds=0xFFFFFFFF)
    row_top = {"endTime": top.strftime("%Y-%m-%d %H:%M:%S")}
    assert ApiClient._auth_time_seconds_left(row_top, now=at_end) == 0xFFFFFFFF
    over = at_end + timedelta(seconds=0x100000000)
    row_over = {"endTime": over.strftime("%Y-%m-%d %H:%M:%S")}
    assert ApiClient._auth_time_seconds_left(row_over, now=at_end) is None

    assert ApiClient._auth_time_seconds_left("nope") is None  # type: ignore[arg-type]
    assert ApiClient._auth_time_seconds_left(None) is None


def test_parse_control_reply_accepted() -> None:
    reply = parse_control_reply(
        "740100",
        {"code": "0000", "data": f"{SYNTHETIC_SN}__74010000"},
        mode="encrypted",
    )
    assert reply.accepted is True
    assert reply.encoding_mismatch is False
    assert reply.permission_denied is False
    assert reply.encoding_understood is True
    assert reply.result_code == "00"
    assert reply.reason is None


def test_parse_control_reply_permission_denied() -> None:
    reply = parse_control_reply(
        "740100",
        {"code": "0000", "data": f"{SYNTHETIC_SN}__74010044"},
        mode="encrypted",
    )
    assert reply.accepted is False
    assert reply.encoding_mismatch is False
    assert reply.permission_denied is True
    assert reply.encoding_understood is True
    assert reply.result_code == "44"
    assert reply.reason is not None and "0x44" in reply.reason

    retried = parse_control_reply(
        "740100",
        {"code": "0000", "data": f"{SYNTHETIC_SN}__74010044"},
        mode="encrypted-relogin-retry",
        relogin_retried=True,
    )
    assert retried.permission_denied is True
    assert retried.reason is not None and "refreshed" in retried.reason


def test_parse_control_reply_encoding_mismatch() -> None:
    reply = parse_control_reply(
        "740100",
        {"code": "0000", "data": f"{SYNTHETIC_SN}__7404"},
        mode="encrypted",
    )
    assert reply.accepted is False
    assert reply.encoding_mismatch is True
    assert reply.permission_denied is False
    assert reply.encoding_understood is False
    assert reply.result_code == "04"
    assert reply.reason == "Car control system error (0x04)"


def test_parse_control_reply_set_temperature_refusal() -> None:
    reply = parse_control_reply(
        "741118",
        {"code": "0000", "data": f"{SYNTHETIC_SN}__7411182A"},
        mode="encrypted",
    )
    assert reply.accepted is False
    assert reply.encoding_mismatch is False
    assert reply.permission_denied is False
    assert reply.encoding_understood is True
    assert reply.result_code == "2A"
    assert reply.reason == "Vehicle in motion"


def test_parse_control_reply_cloud_error_not_understood() -> None:
    reply = parse_control_reply(
        "740100",
        {"code": "50043", "msg": "device offline"},
        mode="encrypted",
    )
    assert reply.accepted is False
    assert reply.encoding_mismatch is False
    assert reply.permission_denied is False
    assert reply.encoding_understood is False
    assert reply.cloud_code == "50043"
    assert reply.reason == "code=50043 msg=device offline"


@pytest.mark.asyncio
async def test_send_control_encrypts_and_caches_user_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, store = _make_client(
        {
            "token": "tok-1",
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    seen_posts: list[dict] = []

    async def fake_get(path: str, **_kwargs) -> dict:
        if path == "/user/info":
            return {"code": "0000", "data": {"id": int(SYNTHETIC_UID)}}
        return {"code": "0000", "data": {}}

    async def fake_post(path: str, body: dict, **_kwargs) -> dict:
        seen_posts.append({"path": path, "body": dict(body)})
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74100100"}

    client._get = fake_get  # type: ignore[method-assign]
    client._post = fake_post  # type: ignore[method-assign]

    with caplog.at_level(logging.INFO):
        reply = await client.send_control("741001", vehicle_id="v1")

    assert reply.accepted is True
    assert reply.mode == "encrypted"
    assert reply.result_code == "00"
    assert store.get_user_id() == SYNTHETIC_UID
    assert store.set_user_id_calls == [SYNTHETIC_UID]
    assert len(seen_posts) == 1
    payload_data = seen_posts[0]["body"]["data"]
    assert payload_data.startswith("66")
    assert len(payload_data) == 82
    assert "GET /user/info" not in client.query_log_for_diagnostics()["account"]
    assert not any(SYNTHETIC_SN in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_send_control_encoding_mismatch_falls_back_to_other_mode() -> None:
    client, store = _make_client(
        {
            "token": "tok-1",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    sent_data: list[str] = []

    async def fake_post(_path: str, body: dict, **_kwargs) -> dict:
        sent_data.append(body["data"])
        if len(sent_data) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__7404"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74010000"}

    client._post = fake_post  # type: ignore[method-assign]

    reply = await client.send_control("740100", vehicle_id="v1")
    assert len(sent_data) == 2
    assert sent_data[0].startswith("66")
    assert sent_data[1] == "740100"
    assert reply.accepted is True
    assert reply.mode == "plain-fallback"
    assert store.get_prefers_plain_control("v1") is True
    assert store.set_prefers_plain_calls == [("v1", True)]


@pytest.mark.asyncio
async def test_send_control_plain_preference_is_per_vehicle() -> None:
    client, store = _make_client(
        {
            "token": "tok-1",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": "TESTSN0000000001",
                    "vin": "TESTVIN0000000001",
                },
                "v2": {
                    "vehicle_id": "v2",
                    "device_sn": "TESTSN0000000002",
                    "vin": "TESTVIN0000000002",
                },
            },
        }
    )
    sent: list[tuple[str, str]] = []

    async def fake_post(_path: str, body: dict, **_kwargs) -> dict:
        vid = body["vehicleId"]
        data = body["data"]
        sent.append((vid, data))
        if vid == "v1" and data.startswith("66"):
            return {"code": "0000", "data": "TESTSN0000000001__7404"}
        return {"code": "0000", "data": f"{body['deviceSn']}__74010000"}

    client._post = fake_post  # type: ignore[method-assign]

    r1 = await client.send_control("740100", vehicle_id="v1")
    assert r1.accepted is True
    assert r1.mode == "plain-fallback"
    assert store.get_prefers_plain_control("v1") is True
    assert store.get_prefers_plain_control("v2") is False
    assert "control_plain" not in store.data

    r2 = await client.send_control("740100", vehicle_id="v2")
    assert r2.accepted is True
    assert r2.mode == "encrypted"
    v2_posts = [data for vid, data in sent if vid == "v2"]
    assert len(v2_posts) == 1
    assert v2_posts[0].startswith("66")
    assert store.get_prefers_plain_control("v2") is False


@pytest.mark.asyncio
async def test_send_control_cloud_error_does_not_flip_plain_preference() -> None:
    client, store = _make_client(
        {
            "token": "tok-1",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                    "control_plain": True,
                }
            },
        }
    )

    async def fake_post(_path: str, _body: dict, **_kwargs) -> dict:
        return {"code": "50043", "msg": "device offline"}

    client._post = fake_post  # type: ignore[method-assign]

    reply = await client.send_control("740100", vehicle_id="v1")
    assert reply.accepted is False
    assert store.get_prefers_plain_control("v1") is True
    assert store.set_prefers_plain_calls == []


@pytest.mark.asyncio
async def test_send_control_permission_denied_relogins_once_same_mode() -> None:
    client, store = _make_client(
        {
            "token": "stale-tok",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    sent: list[tuple[str, str]] = []
    login_mock = AsyncMock(return_value="fresh-tok")

    async def fake_login() -> str:
        tok = await login_mock()
        client.token = tok
        store.set_token(tok)
        return tok

    async def fake_get(path: str, **_kwargs) -> dict:
        if path == "/user/info":
            return {"code": "0000", "data": {"id": int(SYNTHETIC_UID)}}
        return {"code": "0000", "data": {}}

    async def fake_post(_path: str, body: dict, **kwargs) -> dict:
        sent.append((kwargs.get("token") or "", body["data"]))
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client.login = fake_login  # type: ignore[method-assign]
    client._get = fake_get  # type: ignore[method-assign]
    client._post = fake_post  # type: ignore[method-assign]

    reply = await client.send_control("740200", vehicle_id="v1")
    assert login_mock.await_count == 1
    assert len(sent) == 2
    assert sent[0][0] == "stale-tok"
    assert sent[1][0] == "fresh-tok"
    assert sent[0][1].startswith("66")
    assert sent[1][1].startswith("66")
    assert sent[0][1] != sent[1][1]
    assert reply.accepted is True
    assert reply.relogin_retried is True
    assert reply.mode == "encrypted-relogin-retry"


@pytest.mark.asyncio
async def test_send_control_missing_vin_skips_post() -> None:
    client, _store = _make_client(
        {
            "token": "tok-1",
            "user_id": SYNTHETIC_UID,
            "vehicles": {"v1": {"vehicle_id": "v1", "device_sn": SYNTHETIC_SN}},
        }
    )

    reply = await client.send_control("740100", vehicle_id="v1")
    assert reply.accepted is False
    assert reply.encoding_mismatch is False
    assert reply.reason is not None and "cannot encrypt remote command" in reply.reason
    assert client.session.post.call_count == 0
    assert client.session.get.call_count == 0


@pytest.mark.asyncio
async def test_send_control_leaves_init_commands_plain() -> None:
    client, _store = _make_client(
        {
            "token": "tok-1",
            "vehicles": {"v1": {"vehicle_id": "v1", "device_sn": SYNTHETIC_SN}},
        }
    )
    response = MagicMock()
    response.status = 200
    response.json = AsyncMock(
        return_value={"code": "0000", "data": f"{SYNTHETIC_SN}__2301"}
    )
    client.session.post = MagicMock(return_value=MagicMock())
    client.session.post.return_value.__aenter__ = AsyncMock(return_value=response)
    client.session.post.return_value.__aexit__ = AsyncMock(return_value=None)

    reply = await client.send_control("2301", vehicle_id="v1")
    payload = json.loads(client.session.post.call_args.kwargs["data"])
    assert payload["data"] == "2301"
    assert reply.accepted is True
    assert reply.mode == "plain"


@pytest.mark.asyncio
async def test_send_control_shared_account_answers_44_with_auth_time(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, store = _make_client(
        {
            "token": "tok-1",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    client._veh_by_id["v1"] = {"owner": False, "endTime": "2048-11-26 02:59:59"}
    client._auth_time_seconds_left = lambda row, now=None: 694000000  # type: ignore[method-assign]
    sent: list[str] = []

    async def fake_post(_path: str, body: dict, **_kwargs) -> dict:
        sent.append(body["data"])
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        if len(sent) == 2:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__780100"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client._post = fake_post  # type: ignore[method-assign]
    client.login = AsyncMock(return_value="fresh")  # type: ignore[method-assign]

    with caplog.at_level(
        logging.WARNING, logger="custom_components.carlinko.managers.api_client"
    ):
        reply = await client.send_control("740200", vehicle_id="v1")
    assert len(sent) == 3
    assert sent[0].startswith("66")
    # the 7801 wire payload is pinned byte for byte (nonce read off the wire)
    nonce = sent[1][2:18]
    frame = (
        bytes.fromhex("7801")
        + SYNTHETIC_VIN.encode("ascii")
        + SYNTHETIC_UID.encode("ascii")
        + b"\x00"
        + (694000000).to_bytes(4, "big")
    )
    padded = frame + b"\x00" * ((-len(frame)) % 16)
    key = bytes.fromhex("A0F47CB6677BE6A3" + nonce)
    assert sent[1] == "66" + nonce + encrypt_ecb(key, padded).hex()
    assert sent[2] == sent[0]
    assert reply.accepted is True
    assert reply.mode == "encrypted-7801-retry"
    assert client.login.await_count == 0
    assert "sending the 7801 authorisation time" in caplog.text


@pytest.mark.asyncio
async def test_send_control_auth_time_ack_then_44_relogins() -> None:
    client, store = _make_client(
        {
            "token": "stale-tok",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    client._veh_by_id["v1"] = {"owner": False, "endTime": "2048-11-26 02:59:59"}
    sent: list[tuple[str, str]] = []
    fresh_uid = "99999"
    login_mock = AsyncMock(return_value="fresh-tok")

    async def fake_login() -> str:
        tok = await login_mock()
        client.token = tok
        store.set_token(tok)
        return tok

    async def fake_get(path: str, **_kwargs) -> dict:
        if path == "/user/info":
            return {"code": "0000", "data": {"id": int(fresh_uid)}}
        return {"code": "0000", "data": {}}

    async def fake_post(_path: str, body: dict, **kwargs) -> dict:
        sent.append((kwargs.get("token") or "", body["data"]))
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        if len(sent) == 2:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__780100"}
        if len(sent) == 3:
            # the 7801-resend of the command is still refused with 0x44
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client.login = fake_login  # type: ignore[method-assign]
    client._get = fake_get  # type: ignore[method-assign]
    client._post = fake_post  # type: ignore[method-assign]

    reply = await client.send_control("740200", vehicle_id="v1")
    assert len(sent) == 4
    assert login_mock.await_count == 1
    assert sent[2] == sent[0]
    assert sent[3][0] == "fresh-tok"
    assert sent[3][1] != sent[0][1]
    # the re-login retry is re-encrypted with the fresh user id
    nonce = sent[3][1][2:18]
    frame = bytes.fromhex("740200") + SYNTHETIC_VIN.encode() + fresh_uid.encode()
    padded = frame + b"\x00" * ((-len(frame)) % 16)
    key = bytes.fromhex("A0F47CB6677BE6A3" + nonce)
    assert sent[3][1] == "66" + nonce + encrypt_ecb(key, padded).hex()
    assert reply.accepted is True
    assert reply.mode == "encrypted-relogin-retry"
    assert reply.relogin_retried is True


@pytest.mark.asyncio
async def test_send_control_shared_no_end_time_skips_handshake(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, store = _make_client(
        {
            "token": "stale-tok",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    client._veh_by_id["v1"] = {"owner": False}
    refresh = AsyncMock(return_value={"owner": False})
    client.refresh_vehicle_cache = refresh  # type: ignore[method-assign]
    sent: list[str] = []
    login_mock = AsyncMock(return_value="fresh-tok")

    async def fake_login() -> str:
        tok = await login_mock()
        client.token = tok
        store.set_token(tok)
        return tok

    async def fake_get(path: str, **_kwargs) -> dict:
        if path == "/user/info":
            return {"code": "0000", "data": {"id": int(SYNTHETIC_UID)}}
        return {"code": "0000", "data": {}}

    async def fake_post(_path: str, body: dict, **kwargs) -> dict:
        sent.append(body["data"])
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client.login = fake_login  # type: ignore[method-assign]
    client._get = fake_get  # type: ignore[method-assign]
    client._post = fake_post  # type: ignore[method-assign]

    with caplog.at_level(
        logging.WARNING, logger="custom_components.carlinko.managers.api_client"
    ):
        reply = await client.send_control("740200", vehicle_id="v1")
    assert refresh.await_count == 1
    assert refresh.await_args.kwargs == {"force": True, "vehicle_id": "v1"}
    assert len(sent) == 2
    assert login_mock.await_count == 1
    assert reply.accepted is True
    assert reply.mode == "encrypted-relogin-retry"
    assert "sending the 7801 authorisation time" not in caplog.text
    assert "7801 authorisation-time payload failed" not in caplog.text


@pytest.mark.asyncio
async def test_send_control_missing_row_refreshes_before_handshake() -> None:
    client, _store = _make_client(
        {
            "token": "tok-1",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    refresh = AsyncMock(return_value={"owner": False, "endTime": "2048-11-26 02:59:59"})
    client.refresh_vehicle_cache = refresh  # type: ignore[method-assign]
    sent: list[str] = []

    async def fake_post(_path: str, body: dict, **_kwargs) -> dict:
        sent.append(body["data"])
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        if len(sent) == 2:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__780100"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client._post = fake_post  # type: ignore[method-assign]

    reply = await client.send_control("740200", vehicle_id="v1")
    assert refresh.await_args.kwargs == {"force": True, "vehicle_id": "v1"}
    assert len(sent) == 3
    assert reply.accepted is True
    assert reply.mode == "encrypted-7801-retry"


@pytest.mark.asyncio
async def test_send_control_refresh_auth_error_propagates() -> None:
    client, _store = _make_client(
        {
            "token": "tok-1",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    refresh = AsyncMock(side_effect=AuthError("dead"))
    client.refresh_vehicle_cache = refresh  # type: ignore[method-assign]

    async def fake_post(_path: str, _body: dict, **_kwargs) -> dict:
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}

    client._post = fake_post  # type: ignore[method-assign]

    with pytest.raises(AuthError):
        await client.send_control("740200", vehicle_id="v1")


@pytest.mark.asyncio
async def test_send_control_auth_time_refused_falls_back_to_relogin(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, store = _make_client(
        {
            "token": "stale-tok",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    client._veh_by_id["v1"] = {"owner": False, "endTime": "2048-11-26 02:59:59"}
    sent: list[str] = []
    login_mock = AsyncMock(return_value="fresh-tok")

    async def fake_login() -> str:
        tok = await login_mock()
        client.token = tok
        store.set_token(tok)
        return tok

    async def fake_get(path: str, **_kwargs) -> dict:
        if path == "/user/info":
            return {"code": "0000", "data": {"id": int(SYNTHETIC_UID)}}
        return {"code": "0000", "data": {}}

    async def fake_post(_path: str, body: dict, **kwargs) -> dict:
        sent.append(body["data"])
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        if len(sent) == 2:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__780144"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client.login = fake_login  # type: ignore[method-assign]
    client._get = fake_get  # type: ignore[method-assign]
    client._post = fake_post  # type: ignore[method-assign]

    with caplog.at_level(
        logging.WARNING, logger="custom_components.carlinko.managers.api_client"
    ):
        reply = await client.send_control("740200", vehicle_id="v1")
    assert len(sent) == 3
    assert login_mock.await_count == 1
    assert reply.accepted is True
    assert reply.mode == "encrypted-relogin-retry"
    assert reply.relogin_retried is True
    assert "sending the 7801 authorisation time" in caplog.text
    assert "7801 authorisation time refused" in caplog.text


@pytest.mark.asyncio
async def test_send_control_owner_account_skips_auth_time_handshake(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, store = _make_client(
        {
            "token": "stale-tok",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    client._veh_by_id["v1"] = {"owner": True, "endTime": "2048-11-26 02:59:59"}
    refresh = AsyncMock(return_value={"owner": True})
    client.refresh_vehicle_cache = refresh  # type: ignore[method-assign]
    sent: list[str] = []
    login_mock = AsyncMock(return_value="fresh-tok")

    async def fake_login() -> str:
        tok = await login_mock()
        client.token = tok
        store.set_token(tok)
        return tok

    async def fake_get(path: str, **_kwargs) -> dict:
        if path == "/user/info":
            return {"code": "0000", "data": {"id": int(SYNTHETIC_UID)}}
        return {"code": "0000", "data": {}}

    async def fake_post(_path: str, body: dict, **kwargs) -> dict:
        sent.append(body["data"])
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client.login = fake_login  # type: ignore[method-assign]
    client._get = fake_get  # type: ignore[method-assign]
    client._post = fake_post  # type: ignore[method-assign]

    with caplog.at_level(
        logging.WARNING, logger="custom_components.carlinko.managers.api_client"
    ):
        reply = await client.send_control("740200", vehicle_id="v1")
    assert refresh.await_count == 0
    assert len(sent) == 2
    assert login_mock.await_count == 1
    assert reply.accepted is True
    assert reply.mode == "encrypted-relogin-retry"
    assert "sending the 7801 authorisation time" not in caplog.text
    assert "7801 authorisation-time payload failed" not in caplog.text


@pytest.mark.asyncio
async def test_send_control_owner_without_end_time_does_not_refresh() -> None:
    client, store = _make_client(
        {
            "token": "stale-tok",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    client._veh_by_id["v1"] = {"owner": True}
    refresh = AsyncMock(return_value={"owner": True})
    client.refresh_vehicle_cache = refresh  # type: ignore[method-assign]
    sent: list[str] = []

    async def fake_login() -> str:
        client.token = "fresh-tok"
        store.set_token("fresh-tok")
        return "fresh-tok"

    async def fake_get(path: str, **_kwargs) -> dict:
        if path == "/user/info":
            return {"code": "0000", "data": {"id": int(SYNTHETIC_UID)}}
        return {"code": "0000", "data": {}}

    async def fake_post(_path: str, body: dict, **kwargs) -> dict:
        sent.append(body["data"])
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client.login = fake_login  # type: ignore[method-assign]
    client._get = fake_get  # type: ignore[method-assign]
    client._post = fake_post  # type: ignore[method-assign]

    reply = await client.send_control("740200", vehicle_id="v1")
    assert refresh.await_count == 0
    assert len(sent) == 2
    assert reply.accepted is True


@pytest.mark.asyncio
async def test_send_control_refresh_error_falls_back_to_relogin() -> None:
    client, store = _make_client(
        {
            "token": "stale-tok",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    refresh = AsyncMock(side_effect=RuntimeError("cloud hiccup"))
    client.refresh_vehicle_cache = refresh  # type: ignore[method-assign]
    sent: list[str] = []

    async def fake_login() -> str:
        client.token = "fresh-tok"
        store.set_token("fresh-tok")
        return "fresh-tok"

    async def fake_get(path: str, **_kwargs) -> dict:
        if path == "/user/info":
            return {"code": "0000", "data": {"id": int(SYNTHETIC_UID)}}
        return {"code": "0000", "data": {}}

    async def fake_post(_path: str, body: dict, **kwargs) -> dict:
        sent.append(body["data"])
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client.login = fake_login  # type: ignore[method-assign]
    client._get = fake_get  # type: ignore[method-assign]
    client._post = fake_post  # type: ignore[method-assign]

    reply = await client.send_control("740200", vehicle_id="v1")
    assert refresh.await_count == 1
    assert len(sent) == 2
    assert reply.accepted is True
    assert reply.mode == "encrypted-relogin-retry"


@pytest.mark.asyncio
async def test_send_control_expired_cached_window_refreshes_and_succeeds() -> None:
    client, _store = _make_client(
        {
            "token": "tok-1",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    client._veh_by_id["v1"] = {"owner": False, "endTime": "2020-01-01 00:00:00"}
    refresh = AsyncMock(return_value={"owner": False, "endTime": "2048-11-26 02:59:59"})
    client.refresh_vehicle_cache = refresh  # type: ignore[method-assign]
    sent: list[str] = []

    async def fake_post(_path: str, body: dict, **_kwargs) -> dict:
        sent.append(body["data"])
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        if len(sent) == 2:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__780100"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client._post = fake_post  # type: ignore[method-assign]

    reply = await client.send_control("740200", vehicle_id="v1")
    assert refresh.await_args.kwargs == {"force": True, "vehicle_id": "v1"}
    assert len(sent) == 3
    assert reply.accepted is True
    assert reply.mode == "encrypted-7801-retry"


@pytest.mark.asyncio
async def test_async_list_vehicles_error_keeps_cached_rows() -> None:
    client, _store = _make_client({"token": "tok-1", "user_id": SYNTHETIC_UID})
    client._index_vehicles(
        [{"vehicleId": "v1", "owner": False, "endTime": "2048-11-26 02:59:59"}]
    )
    cached_rows = list(client._veh_list)
    cached_by_id = dict(client._veh_by_id)
    cached_caps = dict(client._caps_by_id)
    assert cached_rows and cached_by_id and cached_caps
    client.login = AsyncMock(return_value="tok-2")  # type: ignore[method-assign]

    async def fake_get(_path: str, **_kwargs) -> dict:
        return {
            "code": "50000",
            "msg": "boom",
            "data": [
                {"vehicleId": "v1", "owner": True, "endTime": "1999-01-01 00:00:00"}
            ],
        }

    client._get = fake_get  # type: ignore[method-assign]

    rows = await client.async_list_vehicles(force=True)
    assert rows == cached_rows
    assert client._veh_by_id == cached_by_id
    assert client._caps_by_id == cached_caps


@pytest.mark.parametrize(
    "row",
    [
        {"endTime": "2048-11-26 02:59:59"},
        {"owner": None, "endTime": "2048-11-26 02:59:59"},
        {"owner": None},
        {"plate": "TRC7D49"},
    ],
)
@pytest.mark.asyncio
async def test_send_control_row_without_owner_key_skips_handshake(
    caplog: pytest.LogCaptureFixture, row: dict
) -> None:
    client, store = _make_client(
        {
            "token": "stale-tok",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    client._veh_by_id["v1"] = dict(row)
    refresh = AsyncMock(return_value=dict(row))
    client.refresh_vehicle_cache = refresh  # type: ignore[method-assign]
    sent: list[str] = []

    async def fake_login() -> str:
        client.token = "fresh-tok"
        store.set_token("fresh-tok")
        return "fresh-tok"

    async def fake_get(path: str, **_kwargs) -> dict:
        if path == "/user/info":
            return {"code": "0000", "data": {"id": int(SYNTHETIC_UID)}}
        return {"code": "0000", "data": {}}

    async def fake_post(_path: str, body: dict, **kwargs) -> dict:
        sent.append(body["data"])
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client.login = fake_login  # type: ignore[method-assign]
    client._get = fake_get  # type: ignore[method-assign]
    client._post = fake_post  # type: ignore[method-assign]

    with caplog.at_level(
        logging.WARNING, logger="custom_components.carlinko.managers.api_client"
    ):
        reply = await client.send_control("740200", vehicle_id="v1")
    assert refresh.await_count == 0
    assert len(sent) == 2
    assert reply.accepted is True
    assert reply.mode == "encrypted-relogin-retry"
    assert "sending the 7801 authorisation time" not in caplog.text
    assert "7801 authorisation-time payload failed" not in caplog.text


@pytest.mark.asyncio
async def test_send_control_refreshed_still_expired_skips_handshake(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, store = _make_client(
        {
            "token": "stale-tok",
            "user_id": SYNTHETIC_UID,
            "vehicles": {
                "v1": {
                    "vehicle_id": "v1",
                    "device_sn": SYNTHETIC_SN,
                    "vin": SYNTHETIC_VIN,
                }
            },
        }
    )
    client._veh_by_id["v1"] = {"owner": False, "endTime": "2020-01-01 00:00:00"}
    refresh = AsyncMock(return_value={"owner": False, "endTime": "2020-01-01 00:00:00"})
    client.refresh_vehicle_cache = refresh  # type: ignore[method-assign]
    sent: list[str] = []

    async def fake_login() -> str:
        client.token = "fresh-tok"
        store.set_token("fresh-tok")
        return "fresh-tok"

    async def fake_get(path: str, **_kwargs) -> dict:
        if path == "/user/info":
            return {"code": "0000", "data": {"id": int(SYNTHETIC_UID)}}
        return {"code": "0000", "data": {}}

    async def fake_post(_path: str, body: dict, **kwargs) -> dict:
        sent.append(body["data"])
        if len(sent) == 1:
            return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020044"}
        return {"code": "0000", "data": f"{SYNTHETIC_SN}__74020000"}

    client.login = fake_login  # type: ignore[method-assign]
    client._get = fake_get  # type: ignore[method-assign]
    client._post = fake_post  # type: ignore[method-assign]

    with caplog.at_level(
        logging.WARNING, logger="custom_components.carlinko.managers.api_client"
    ):
        reply = await client.send_control("740200", vehicle_id="v1")
    assert refresh.await_count == 1
    assert len(sent) == 2
    assert reply.accepted is True
    assert reply.mode == "encrypted-relogin-retry"
    assert "sending the 7801 authorisation time" not in caplog.text
    assert "7801 authorisation-time payload failed" not in caplog.text
