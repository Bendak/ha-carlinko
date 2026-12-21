"""CarLinko device tracker (GPS via /maps/deviceLocate)."""

from __future__ import annotations

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .common.base_entity import CarlinkoEntity
from .common.consts import DOMAIN
from .common.entity_setup import async_setup_entities
from .common.helpers import vehicle_unique_id
from .managers.coordinator import CarlinkoCoordinator
from .models.entity_specs import EntitySpec

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: CarlinkoCoordinator = entry.runtime_data
    async_setup_entities(
        hass,
        entry,
        coordinator,
        "device_tracker",
        async_add_entities,
        CarlinkoDeviceTracker,
    )
    _async_drop_orphan_trackers(hass, entry, coordinator)


@callback
def _async_drop_orphan_trackers(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: CarlinkoCoordinator,
) -> None:
    """Remove tracker entities whose car no longer offers a location.

    A T-Box that answers deviceLocate with junk coordinates gets no map
    entity; the registry entry left from a previous version goes away too.
    """
    ent_reg = er.async_get(hass)
    keep = {
        vehicle_unique_id(vid, "location")
        for vid in coordinator.vehicle_ids
        if coordinator.caps_for(vid).get("location") is True
    }
    for reg_entry in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if reg_entry.domain != "device_tracker" or reg_entry.platform != DOMAIN:
            continue
        if reg_entry.unique_id not in keep:
            ent_reg.async_remove(reg_entry.entity_id)


class CarlinkoDeviceTracker(CarlinkoEntity, TrackerEntity):
    def __init__(
        self, coordinator: CarlinkoCoordinator, spec: EntitySpec, vehicle_id: str
    ) -> None:
        super().__init__(coordinator, spec, vehicle_id)

    def _location(self) -> dict:
        raw = self._state_value()
        return dict(raw) if isinstance(raw, dict) else {}

    @property
    def available(self) -> bool:
        loc = self._location()
        lat, lng = loc.get("lat"), loc.get("lng")
        if lat is None or lng is None:
            return False
        return super().available

    @property
    def latitude(self) -> float | None:
        lat = self._location().get("lat")
        try:
            return float(lat) if lat is not None else None
        except (TypeError, ValueError):
            return None

    @property
    def longitude(self) -> float | None:
        lng = self._location().get("lng")
        try:
            return float(lng) if lng is not None else None
        except (TypeError, ValueError):
            return None

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        address = self._location().get("address")
        if not address:
            return {}
        return {"address": str(address)}

    @property
    def source_type(self) -> SourceType:
        return SourceType.GPS
