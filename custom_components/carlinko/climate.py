"""CarLinko climate (cool / off + optional target temperature)."""

from __future__ import annotations

import math

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .common.base_entity import CarlinkoEntity
from .common.entity_setup import async_setup_entities
from .managers.coordinator import CarlinkoCoordinator
from .models.entity_specs import EntitySpec

PARALLEL_UPDATES = 1

_DEFAULT_MIN_TEMP = 16.0
_DEFAULT_MAX_TEMP = 30.0
_DEFAULT_TEMP_STEP = 1.0
_TEMP_SET_PREFIX = "7411"
_TEMP_HALF_DEG_OFFSET = 0x80


def _caps_float(raw: object, default: float) -> float:
    """Return a finite float from a capability value, or ``default``."""
    if raw is None or isinstance(raw, bool):
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return default
    return value if math.isfinite(value) else default


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: CarlinkoCoordinator = entry.runtime_data
    async_setup_entities(
        hass, entry, coordinator, "climate", async_add_entities, CarlinkoClimate
    )


class CarlinkoClimate(CarlinkoEntity, ClimateEntity):
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL]

    def __init__(
        self, coordinator: CarlinkoCoordinator, spec: EntitySpec, vehicle_id: str
    ) -> None:
        super().__init__(coordinator, spec, vehicle_id)
        features = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        if self._ac_temp_supported:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE
        self._attr_supported_features = features

    @property
    def _ac_caps(self) -> dict:
        return dict(self.coordinator.caps_for(self.vehicle_id).get("ac") or {})

    @property
    def _ac_temp_supported(self) -> bool:
        return bool(self._ac_caps.get("temp"))

    @property
    def min_temp(self) -> float:
        return _caps_float(self._ac_caps.get("min"), _DEFAULT_MIN_TEMP)

    @property
    def max_temp(self) -> float:
        return _caps_float(self._ac_caps.get("max"), _DEFAULT_MAX_TEMP)

    @property
    def target_temperature_step(self) -> float:
        return _caps_float(self._ac_caps.get("step"), _DEFAULT_TEMP_STEP)

    @property
    def native_target_temperature(self) -> float | None:
        if not self._ac_temp_supported:
            return None
        state = self.coordinator.vehicle_data(self.vehicle_id)
        if "ac_temp_calculated" in state:
            raw = state.get("ac_temp_calculated")
        else:
            raw = state.get("ac_temp")
        if raw is None:
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    @property
    def hvac_mode(self) -> HVACMode | None:
        value = self._state_value()
        if value == "cool":
            return HVACMode.COOL
        return HVACMode.OFF

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.COOL:
            await self._async_send_action("on")
        else:
            await self._async_send_action("off")

    async def async_turn_on(self) -> None:
        await self._async_send_action("on")

    async def async_turn_off(self) -> None:
        await self._async_send_action("off")

    async def async_set_temperature(self, **kwargs) -> None:
        # The T-Box powers the A/C on when it receives a setpoint (verified
        # live on Jaecoo 7: sending 7411xx while off leaves the entity in
        # `cool`; other T-Box generations are unverified), so a cool request
        # needs only the setpoint. Switching off skips the setpoint, or the
        # car would turn the A/C back on.
        hvac_mode = kwargs.get(ATTR_HVAC_MODE)
        if hvac_mode is not None:
            try:
                mode = (
                    hvac_mode
                    if isinstance(hvac_mode, HVACMode)
                    else HVACMode(str(hvac_mode))
                )
            except ValueError as err:
                raise ServiceValidationError(
                    f"Unsupported hvac_mode for CarLinko climate: {hvac_mode}"
                ) from err
            if mode not in self.hvac_modes:
                raise ServiceValidationError(
                    f"Unsupported hvac_mode for CarLinko climate: {mode}"
                )
            if mode == HVACMode.OFF:
                # Explicit off always sends the A/C-off command: telemetry
                # can be stale, so do not skip it based on cached state.
                await self.async_set_hvac_mode(HVACMode.OFF)
                return
        if not self._ac_temp_supported:
            return
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is None:
            return
        try:
            celsius = float(temp)
        except (TypeError, ValueError, OverflowError):
            return
        if not math.isfinite(celsius):
            raise ServiceValidationError("Temperature must be a finite number")
        celsius = max(self.min_temp, min(self.max_temp, celsius))
        opcode = self._encode_setpoint(celsius)
        await self.coordinator.async_send_control(opcode, vehicle_id=self.vehicle_id)

    def _encode_setpoint(self, celsius: float) -> str:
        """Encode the target temperature for this vehicle's T-Box generation.

        Whole-degree T-Boxes (caps step >= 1 °C, e.g. Jaecoo 7) expect the raw
        °C byte and refuse the ``0x80 + 2 × °C`` byte with T-Box result 0x01.
        Half-degree T-Boxes (e.g. Jaecoo J5) and vehicles whose caps carry no
        usable step keep the 0.1.13 ``0x80 + 2 × °C`` encoding.
        """
        step = _caps_float(self._ac_caps.get("step"), 0.0)
        if step >= 1:
            temp_byte = int(round(celsius))
        else:
            scaled = celsius * 2
            if not math.isfinite(scaled):
                raise ServiceValidationError(
                    f"Temperature {celsius} cannot be encoded by this T-Box"
                )
            temp_byte = _TEMP_HALF_DEG_OFFSET + int(round(scaled))
        if not 0 <= temp_byte <= 0xFF:
            raise ServiceValidationError(
                f"Temperature {celsius} cannot be encoded by this T-Box"
            )
        return f"{_TEMP_SET_PREFIX}{temp_byte:02X}"


# --- HA <= 2026.10 compatibility ------------------------------------------------
# 2026.11 renamed the temperature properties to the native_* API and deprecated
# the old names (removal 2027.11). Expose the old names only on cores that lack
# the new API, so this class does not override the deprecated members on new
# cores (HA still provides the inherited aliases).
def _apply_legacy_climate_aliases(cls: type, base: type) -> None:
    """Mirror the native_* temperature names onto the legacy ones on old cores."""
    if not hasattr(base, "native_target_temperature"):
        cls.target_temperature = cls.native_target_temperature
        cls._attr_temperature_unit = cls._attr_native_temperature_unit


_apply_legacy_climate_aliases(CarlinkoClimate, ClimateEntity)
