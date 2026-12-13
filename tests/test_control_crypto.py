"""Tests for AES-128-ECB crypto, T-Box reply parsing, and ApiClient control flow."""

from __future__ import annotations

import json
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.carlinko.common.crypto import build_control_payload, encrypt_ecb
from custom_components.carlinko.managers.api_client import ApiClient
from custom_components.carlinko.models.control_reply import parse_control_reply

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
