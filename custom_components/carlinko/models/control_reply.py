"""CarLinko T-Box remote-control reply decoder.

Keep HA-free — no homeassistant imports.

Actuation opcodes are 3 bytes (6 hex chars) prefixed with ``74`` (command +
state). Init opcodes (e.g. ``2301``, ``24``, ``77``) remain plaintext.

T-Box firmware (>= 2.3.1_051A01R, ~Nov 2026) rejects an unsupported encoding
with a bare 2-byte ``<deviceSn>__74<RESULT>`` tail (e.g. ``__7404``) while
the cloud still returns ``code == "0000"``. When the T-Box understands the
frame, it echoes the full opcode plus a result byte:
``<deviceSn>__<OPCODE><RESULT>`` (``00`` = accepted, ``44`` = permission
denied, other bytes = vehicle refusal).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..common.consts import OK_CODE

ACTUATION_PREFIX = "74"
ACTUATION_OPCODE_LEN = 6
AUTH_TIME_OPCODE = "7801"
FRAME_REJECT_LEN = 4
RESULT_ACCEPTED = "00"
RESULT_PERMISSION_DENIED = "44"
REPLY_SEPARATOR = "__"
AC_COMMAND_IDS = frozenset({"10", "11"})

# T-Box A/C refusal codes (from CarLinko app module_en.json)
AC_REFUSALS: dict[str, str] = {
    "2A": "Vehicle in motion",
    "93": "Vehicle not in remote mode",
    "23": "Vehicle is started",
    "94": "High-voltage fault",
    "95": "Battery too low",
    "96": "Key detected inside the car",
    "22": "A door is unlocked",
    "99": "T-Box authentication failed",
    "9A": "Not in P",
    "9B": "Hazard lights are on",
}


def is_actuation_opcode(opcode: str) -> bool:
    """Return True for 6-hex-char actuation opcodes (``74xxyy``)."""
    op = str(opcode or "").strip().upper()
    return op.startswith(ACTUATION_PREFIX) and len(op) == ACTUATION_OPCODE_LEN


@dataclass(frozen=True)
class ControlReply:
    """Parsed T-Box + cloud result for a remote-control command."""

    opcode: str
    cloud_code: str = ""
    cloud_msg: str | None = None
    mode: str = ""
    result_code: str | None = None
    accepted: bool = False
    encoding_mismatch: bool = False
    permission_denied: bool = False
    encoding_understood: bool = False
    relogin_retried: bool = False
    reason: str | None = None


def control_error_reply(
    opcode: str,
    *,
    reason: str,
    cloud_code: str = "-1",
    mode: str = "",
) -> ControlReply:
    """Build a failed ControlReply for pre-POST or transport errors."""
    return ControlReply(
        opcode=str(opcode or "").strip().upper(),
        cloud_code=cloud_code,
        cloud_msg=reason,
        mode=mode,
        accepted=False,
        reason=reason,
    )


def _parse_verdict_reply(
    op: str,
    res: str,
    *,
    cloud_code: str,
    cloud_msg: str | None,
    mode: str,
    relogin_retried: bool,
) -> ControlReply:
    """Build ControlReply for a full T-Box ``<OPCODE><RESULT>`` verdict."""
    if res == RESULT_ACCEPTED:
        return ControlReply(
            opcode=op,
            cloud_code=cloud_code,
            cloud_msg=cloud_msg,
            mode=mode,
            result_code=res,
            accepted=True,
            encoding_understood=True,
            relogin_retried=relogin_retried,
        )
    if res == RESULT_PERMISSION_DENIED:
        if relogin_retried:
            reason = (
                "No operation permission (0x44) — refreshed the session and "
                "retried; if it still fails, this account is not authorised "
                "on the car's T-Box"
            )
        else:
            reason = (
                "No operation permission (0x44): session stale or account "
                "not authorised on the car's T-Box"
            )
        return ControlReply(
            opcode=op,
            cloud_code=cloud_code,
            cloud_msg=cloud_msg,
            mode=mode,
            result_code=res,
            accepted=False,
            permission_denied=True,
            encoding_understood=True,
            relogin_retried=relogin_retried,
            reason=reason,
        )
    cmd_id = op[len(ACTUATION_PREFIX) : len(ACTUATION_PREFIX) + 2]
    reason = AC_REFUSALS.get(res) if cmd_id in AC_COMMAND_IDS else None
    return ControlReply(
        opcode=op,
        cloud_code=cloud_code,
        cloud_msg=cloud_msg,
        mode=mode,
        result_code=res,
        accepted=False,
        encoding_understood=True,
        relogin_retried=relogin_retried,
        reason=reason or f"Car refused (code 0x{res})",
    )


def parse_auth_time_reply(response: dict[str, Any] | None) -> bool:
    """True when the T-Box accepted a 7801 authorisation-time handshake.

    A shared (non-owner) account gets ``0x44`` on every 74xx until the app
    tells the T-Box how long its authorisation window still runs: ``7801`` is
    encrypted like a 74xx frame and the T-Box answers ``<deviceSn>__780100``.
    """
    body = response if isinstance(response, dict) else {}
    raw_code = body.get("code")
    code = "" if raw_code is None else str(raw_code).strip()
    if code not in (OK_CODE, "0"):
        return False
    data = body.get("data")
    if not isinstance(data, str):
        return False
    tail = data.split(REPLY_SEPARATOR)[-1].strip().upper()
    return tail == f"{AUTH_TIME_OPCODE}{RESULT_ACCEPTED}"


def parse_control_reply(
    opcode: str,
    response: dict[str, Any] | None,
    *,
    mode: str = "",
    relogin_retried: bool = False,
) -> ControlReply:
    """Decode one cloud + T-Box remoteControl response into a ControlReply."""
    op = str(opcode or "").strip().upper()
    body = response if isinstance(response, dict) else {}
    cloud_code = str(body.get("code") or "")
    raw_msg = body.get("msg")
    cloud_msg = str(raw_msg) if raw_msg is not None else None

    if cloud_code and cloud_code not in (OK_CODE, "0"):
        return ControlReply(
            opcode=op,
            cloud_code=cloud_code,
            cloud_msg=cloud_msg,
            mode=mode,
            accepted=False,
            relogin_retried=relogin_retried,
            reason=f"code={cloud_code} msg={raw_msg}",
        )

    raw_data = body.get("data")
    tail = (
        str(raw_data).split(REPLY_SEPARATOR)[-1].strip().upper()
        if raw_data is not None
        else ""
    )

    if not is_actuation_opcode(op):
        return ControlReply(
            opcode=op,
            cloud_code=cloud_code,
            cloud_msg=cloud_msg,
            mode=mode,
            accepted=True,
            relogin_retried=relogin_retried,
        )

    # Bare 2-byte "74RR" tail (e.g. "__7404"): T-Box could not decode the frame.
    if tail.startswith(ACTUATION_PREFIX) and len(tail) == FRAME_REJECT_LEN:
        err_byte = tail[len(ACTUATION_PREFIX) :]
        return ControlReply(
            opcode=op,
            cloud_code=cloud_code,
            cloud_msg=cloud_msg,
            mode=mode,
            result_code=err_byte,
            accepted=False,
            encoding_mismatch=True,
            encoding_understood=False,
            relogin_retried=relogin_retried,
            reason=f"Car control system error (0x{err_byte})",
        )

    # Full T-Box verdict: "<OPCODE><RESULT>" (at least 8 hex chars).
    if tail.startswith(op) and len(tail) >= ACTUATION_OPCODE_LEN + 2:
        res = tail[ACTUATION_OPCODE_LEN : ACTUATION_OPCODE_LEN + 2]
        return _parse_verdict_reply(
            op,
            res,
            cloud_code=cloud_code,
            cloud_msg=cloud_msg,
            mode=mode,
            relogin_retried=relogin_retried,
        )

    # Cloud accepted with no T-Box verdict tail; do not flip encoding preference.
    return ControlReply(
        opcode=op,
        cloud_code=cloud_code,
        cloud_msg=cloud_msg,
        mode=mode,
        accepted=True,
        encoding_understood=False,
        relogin_retried=relogin_retried,
    )
