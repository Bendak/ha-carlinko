"""Tests for per-model KNOWN_CAR_OVERRIDES matching and energy_left calculation."""

from __future__ import annotations

import pytest

from custom_components.carlinko.common.consts import (
    DEFAULT_BATTERY_KWH,
    DEFAULT_TPMS_SCALE,
    KNOWN_CAR_OVERRIDES,
)
from custom_components.carlinko.models.entity_specs import ENTITY_SPECS
from custom_components.carlinko.models.entity_values import EntityValueResolver
from custom_components.carlinko.models.vehicle_state import (
    VehicleState,
    _match_car_overrides,
)


class _DummyStore:
    def get_cost_config(self) -> dict:
        return {}


@pytest.mark.parametrize(
    "model",
    [
        "J7 PHEV",
        "j7 phev",
        "Jaecoo 7 PHEV",
        "Jaecoo J7 PHEV",
        "Jaecoo 7 Prestige PHEV",
    ],
)
def test_j7_phev_override_matches_variants(model: str) -> None:
    vs = VehicleState()
    state = vs.update_metadata({"vehicle": {"model": model}})
    assert state["battery_kwh"] == 18.3
    assert vs._powertrain_cfg == "phev"
    assert vs._tpms_scale == DEFAULT_TPMS_SCALE
    assert vs._chemistry == "lfp"


def test_j7_phev_energy_left_calculation() -> None:
    vs = VehicleState()
    state = vs.update_metadata({"vehicle": {"model": "J7 PHEV"}})
    spec = next(s for s in ENTITY_SPECS if s.key == "energy_left")
    resolver = EntityValueResolver(_DummyStore())

    state["battery"] = 100
    assert resolver.resolve_value(spec, state) == 18.3

    state["battery"] = 50
    assert resolver.resolve_value(spec, state) == 9.15


def test_tiggo_7_phev_still_wins_over_j7_phev() -> None:
    matched = _match_car_overrides(KNOWN_CAR_OVERRIDES, "Tiggo 7 PHEV")
    assert matched is not None
    assert matched["battery_kwh"] == 18.3
    assert matched["tpms_scale"] == 1.779


def test_unknown_model_uses_default_battery() -> None:
    vs = VehicleState()
    state = vs.update_metadata({"vehicle": {"model": "Unknown EV"}})
    assert state["battery_kwh"] == DEFAULT_BATTERY_KWH
