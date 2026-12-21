"""HA base CarLinko entity (CoordinatorEntity + DeviceInfo).

May import homeassistant. HA-free catalog lives in ``models/entity_specs``.
"""

from __future__ import annotations

import logging

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from ..managers.coordinator import CarlinkoCoordinator
from ..models.entity_specs import EntitySpec
from ..models.entity_values import EntityValueResolver
from .consts import DOMAIN
from .entity_descriptions import get_entity_description
from .helpers import partial_id, vehicle_unique_id

_LOGGER = logging.getLogger(__name__)


class CarlinkoEntity(CoordinatorEntity[CarlinkoCoordinator]):
    """Coordinator entity backed by an EntitySpec for one vehicle."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: CarlinkoCoordinator,
        spec: EntitySpec,
        vehicle_id: str,
    ) -> None:
        super().__init__(coordinator)
        self.spec = spec
        self.vehicle_id = str(vehicle_id)
        self._resolver = EntityValueResolver(coordinator.store)
        self.entity_description = get_entity_description(spec)
        self._attr_unique_id = vehicle_unique_id(self.vehicle_id, spec.key)
        self._attr_translation_key = spec.key
        meta = coordinator.store.get_vehicle_meta(self.vehicle_id)
        vehicle = coordinator.vehicle_data(self.vehicle_id).get("vehicle") or {
            "plate": meta.get("plate") or "—",
            "model": meta.get("model") or "EV",
            "vin": meta.get("vin") or "—",
        }
        model = vehicle.get("model") or meta.get("model") or "CarLinko"
        vin = vehicle.get("vin") or meta.get("vin")
        serial = None
        if vin and vin != "—":
            serial = str(vin)
        elif meta.get("device_sn"):
            serial = str(meta["device_sn"])
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.vehicle_id)},
            name=vehicle.get("plate") or meta.get("plate") or model,
            manufacturer="CarLinko",
            model=model,
            serial_number=serial,
        )

    @property
    def available(self) -> bool:
        if self.spec.cloud_rest:
            return self.vehicle_id in self.coordinator.vehicle_ids
        return self.coordinator.is_available(self.vehicle_id)

    def _state_value(self):
        return self._resolver.resolve_value(
            self.spec, self.coordinator.vehicle_data(self.vehicle_id)
        )

    async def _async_send_action(self, action: str) -> None:
        opcode = self.spec.resolve_opcode(action)
        if not opcode:
            _LOGGER.warning(
                f"remote action failed no opcode entity={self.spec.key} "
                f"action={action}"
            )
            raise ValueError(f"no opcode for {self.spec.key}/{action}")
        _LOGGER.info(
            f"remote action entity={self.spec.key} action={action} "
            f"vehicle={partial_id(self.vehicle_id)} opcode={opcode}"
        )
        await self.coordinator.async_send_control(opcode, vehicle_id=self.vehicle_id)
