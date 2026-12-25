"""CarLinko remote-control payload encryption (AES-128-ECB).

Keep HA-free — no homeassistant imports.

Wire frame format (CarLinko app v1.14.10):

  frame      = bytes.fromhex(opcode) + VIN.ascii + userId.ascii
               (zero-padded to a 16-byte multiple — NOT PKCS7)
  randomHex  = 8 random bytes as 16 lowercase hex chars (per command)
  key        = bytes.fromhex("A0F47CB6677BE6A3" + randomHex)
  data field = "66" + randomHex + hex(AES-128-ECB(key).encrypt(frame))
"""

from __future__ import annotations

import os

# ---- Pure-Python AES-128 (encrypt only, ECB) --------------------------------


def _init_sbox() -> list[int]:
    p = q = 1
    sbox = [0] * 256
    while True:
        p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)
        q ^= (q << 1) & 0xFF
        q ^= (q << 2) & 0xFF
        q ^= (q << 4) & 0xFF
        q ^= 0x09 if q & 0x80 else 0
        q &= 0xFF
        xf = (
            q
            ^ ((q << 1) | (q >> 7))
            ^ ((q << 2) | (q >> 6))
            ^ ((q << 3) | (q >> 5))
            ^ ((q << 4) | (q >> 4))
            ^ 0x63
        )
        sbox[p] = xf & 0xFF
        if p == 1:
            break
    sbox[0] = 0x63
    return sbox


_SBOX = _init_sbox()
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _mul(a: int, b: int) -> int:
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return r & 0xFF


def _key_expansion(key: bytes) -> list[list[int]]:
    if len(key) != 16:
        raise ValueError(f"AES-128 key must be 16 bytes, got {len(key)}")
    w = [list(key[i : i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        temp = list(w[i - 1])
        if i % 4 == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= _RCON[i // 4 - 1]
        w.append([w[i - 4][j] ^ temp[j] for j in range(4)])
    return [sum((w[r * 4 + c] for c in range(4)), []) for r in range(11)]


def _add_round_key(s: list[int], rk: list[int]) -> list[int]:
    return [s[i] ^ rk[i] for i in range(16)]


def _sub_bytes(s: list[int]) -> list[int]:
    return [_SBOX[b] for b in s]


def _shift_rows(s: list[int]) -> list[int]:
    o = [0] * 16
    for r in range(4):
        for c in range(4):
            o[r + 4 * c] = s[r + 4 * ((c + r) % 4)]
    return o


def _mix_columns(s: list[int]) -> list[int]:
    o = [0] * 16
    for c in range(4):
        col = s[4 * c : 4 * c + 4]
        o[4 * c + 0] = _mul(col[0], 2) ^ _mul(col[1], 3) ^ col[2] ^ col[3]
        o[4 * c + 1] = col[0] ^ _mul(col[1], 2) ^ _mul(col[2], 3) ^ col[3]
        o[4 * c + 2] = col[0] ^ col[1] ^ _mul(col[2], 2) ^ _mul(col[3], 3)
        o[4 * c + 3] = _mul(col[0], 3) ^ col[1] ^ col[2] ^ _mul(col[3], 2)
    return o


def _state_from_block(block16: bytes | list[int]) -> list[int]:
    s = [0] * 16
    for k in range(16):
        s[(k % 4) + 4 * (k // 4)] = block16[k]
    return s


def _encrypt_block(block16: bytes, round_keys: list[list[int]]) -> bytes:
    s = _state_from_block(block16)
    s = _add_round_key(s, _state_from_block(round_keys[0]))
    for rnd in range(1, 10):
        s = _sub_bytes(s)
        s = _shift_rows(s)
        s = _mix_columns(s)
        s = _add_round_key(s, _state_from_block(round_keys[rnd]))
    s = _sub_bytes(s)
    s = _shift_rows(s)
    s = _add_round_key(s, _state_from_block(round_keys[10]))
    out = [0] * 16
    for k in range(16):
        out[k] = s[(k % 4) + 4 * (k // 4)]
    return bytes(out)


def encrypt_ecb(key: bytes, data: bytes) -> bytes:
    """Encrypt 16-byte-aligned plaintext with AES-128-ECB."""
    if len(data) % 16 != 0:
        raise ValueError(f"AES-ECB data length must be multiple of 16, got {len(data)}")
    rk = _key_expansion(key)
    return b"".join(
        _encrypt_block(data[i : i + 16], rk) for i in range(0, len(data), 16)
    )


# Self-test AES-128 core against FIPS-197 Appendix B test vector at import time.
_tv = encrypt_ecb(
    bytes.fromhex("000102030405060708090a0b0c0d0e0f"),
    bytes.fromhex("00112233445566778899aabbccddeeff"),
)
if _tv.hex() != "69c4e0d86a7b0430d8cdb78070b4c55a":
    raise RuntimeError(f"AES-128 self-test failed: {_tv.hex()}")


# ---- Control payload builder ------------------------------------------------

_FIXED_KEY_HEX = "A0F47CB6677BE6A3"
_PAYLOAD_PREFIX = "66"
_NONCE_LEN = 8


def build_control_payload(
    opcode: str,
    vin: str,
    user_id: str,
    rand: bytes | None = None,
    extra: bytes = b"",
) -> str:
    """Build the AES-128-ECB wire payload for a remote-control command.

    ``extra`` is whatever the app appends after VIN + userId before the
    zero-padding: nothing for a 74xx actuation, ``00`` + a 4-byte big-endian
    seconds count for the 7801 authorisation-time handshake sent by a shared
    (non-owner) account. Raises ValueError on empty or invalid inputs.
    """
    op_str = str(opcode or "").strip()
    vin_str = str(vin or "").strip()
    uid_str = str(user_id or "").strip()
    if not op_str:
        raise ValueError("opcode is required")
    if not vin_str:
        raise ValueError("vin is required")
    if not uid_str:
        raise ValueError("user_id is required")

    try:
        op_bytes = bytes.fromhex(op_str)
    except ValueError as err:
        raise ValueError(f"invalid hex opcode: {op_str!r}") from err

    try:
        vin_bytes = vin_str.encode("ascii")
        uid_bytes = uid_str.encode("ascii")
    except UnicodeEncodeError as err:
        raise ValueError("vin and user_id must be ASCII") from err

    if rand is not None:
        if not isinstance(rand, (bytes, bytearray)) or len(rand) != _NONCE_LEN:
            raise ValueError(f"nonce must be {_NONCE_LEN} bytes")
        nonce = bytes(rand)
    else:
        nonce = os.urandom(_NONCE_LEN)

    if not isinstance(extra, (bytes, bytearray)):
        raise ValueError("extra must be bytes")
    extra_bytes = bytes(extra)

    frame = op_bytes + vin_bytes + uid_bytes + extra_bytes
    pad = (-len(frame)) % 16
    frame += b"\x00" * pad

    nonce_hex = nonce.hex()
    key = bytes.fromhex(_FIXED_KEY_HEX + nonce_hex)
    ct = encrypt_ecb(key, frame)
    return _PAYLOAD_PREFIX + nonce_hex + ct.hex()
