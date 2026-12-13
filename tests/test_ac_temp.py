"""Tests for A/C target temperature decoding in BlobFields (HA-free)."""

from __future__ import annotations

import pytest

from custom_components.carlinko.common.consts import BLOB
from custom_components.carlinko.models.blob_fields import BlobFields


@pytest.mark.parametrize(
    ("raw_byte", "expected"),
    [
        # Raw integer °C models (e.g. Omoda E5, Tiggo 8)
        (16, 16.0),
        (23, 23.0),
        (30, 30.0),
        # Half-degree models without 0x80 bit (e.g. Jaecoo J5 post-Sep OTA)
        (31, 15.5),
        (38, 19.0),
        (48, 24.0),
        (49, 24.5),
        (61, 30.5),
        # Half-degree models with 0x80 bit set
        (0x9F, 15.5),
        (0xAC, 22.0),
        (0xB1, 24.5),
        (0xBD, 30.5),
        # Out-of-range / invalid sentinels
        (0, None),
        (15, None),
        (62, None),
        (127, None),
        (128, None),
        (255, None),
    ],
)
def test_calc_ac_temp_raw_and_half_degree(
    raw_byte: int, expected: float | None
) -> None:
    assert BlobFields.calc_ac_temp(raw_byte) == expected


def test_blob_fields_apply_decodes_half_degree_ac_temp() -> None:
    blob = bytearray(72)
    blob[BLOB["ac_temp"]] = 49
    new_data: dict = {}
    BlobFields(bytes(blob), new_data).apply()
    assert new_data["ac_temp"] == 49
    assert new_data["ac_temp_calculated"] == 24.5
