"""Extracted sensor classes (consumables) for sensor."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.components.vacuum import VacuumActivity
from homeassistant.const import PERCENTAGE, UnitOfArea
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_track_state_change_event,
)

from .consumables import ValetudoConsumableTracker

_LOGGER = logging.getLogger(__name__)
INTERVAL_ACTIVE = timedelta(seconds=2)
INTERVAL_IDLE = timedelta(seconds=60)
ACTIVE_STATES = {
    VacuumActivity.CLEANING,
    VacuumActivity.RETURNING,
}



class ValetudoConsumableSensor(SensorEntity):
    """Base sensor for Valetudo consumables."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_registry_enabled_default = False
    _attr_entity_category = er.EntityCategory.DIAGNOSTIC
    _attr_native_unit_of_measurement = "%"

    def __init__(
        self,
        hass: HomeAssistant,
        device: dr.DeviceEntry,
        map_entity_id: str,
        vacuum_entity_id: str,
        attr_key: str,
        name: str,
        icon: str,
    ):
        self.hass = hass
        self._vacuum_entity_id = vacuum_entity_id
        self._attr_key = attr_key
        self._attr_name = name
        self._attr_icon = icon
        self._attr_unique_id = f"{device.id}_{attr_key}"
        self._attr_device_info = {
            "connections": device.connections,
            "identifiers": device.identifiers,
        }
        self._attr_native_value = None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._vacuum_entity_id], self._handle_vacuum_update
            )
        )
        state_obj = self.hass.states.get(self._vacuum_entity_id)
        if state_obj:
            self._update_from_state(state_obj)

    @callback
    def _handle_vacuum_update(self, event: Any) -> None:
        new_state = event.data.get("new_state")
        if new_state:
            self._update_from_state(new_state)

    def _update_from_state(self, state: Any) -> None:
        value = state.attributes.get(self._attr_key)
        if value != self._attr_native_value:
            self._attr_native_value = value
            self.async_write_ha_state()


class ValetudoBrushConsumableSensor(ValetudoConsumableSensor):
    def __init__(
        self,
        hass: HomeAssistant,
        device: dr.DeviceEntry,
        map_entity_id: str,
        vacuum_entity_id: str,
    ):
        super().__init__(
            hass,
            device,
            map_entity_id,
            vacuum_entity_id,
            "main_brush",
            "Main Brush Life",
            "mdi:brush",
        )


class ValetudoFilterConsumableSensor(ValetudoConsumableSensor):
    def __init__(
        self,
        hass: HomeAssistant,
        device: dr.DeviceEntry,
        map_entity_id: str,
        vacuum_entity_id: str,
    ):
        super().__init__(
            hass,
            device,
            map_entity_id,
            vacuum_entity_id,
            "filter",
            "Filter Life",
            "mdi:air-filter",
        )


class _ValetudoVirtualConsumableSensor(SensorEntity):
    """Base entity for opt-in calculated consumable sensors."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        tracker: ValetudoConsumableTracker,
        device: dr.DeviceEntry,
        key: str,
        name: str,
        icon: str,
    ) -> None:
        self._tracker = tracker
        self._attr_name = name
        self._attr_icon = icon
        self._attr_unique_id = f"{device.id}_{key}"
        self._attr_device_info = {
            "connections": device.connections,
            "identifiers": device.identifiers,
        }

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._tracker.add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()


class ValetudoWaterRemainingSensor(_ValetudoVirtualConsumableSensor):
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, tracker: ValetudoConsumableTracker, device: dr.DeviceEntry
    ) -> None:
        super().__init__(
            tracker,
            device,
            "water_tank_remaining",
            "Water Tank Remaining",
            "mdi:water-percent",
        )

    @property
    def native_value(self) -> float:
        return self._tracker.water_remaining_pct()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "remaining_ml": round(self._tracker.state.water_remaining_ml, 1),
            "capacity_ml": self._tracker.cfg["water_tank_ml"],
            "estimated_m2_left": self._tracker.estimated_water_range_m2(),
            "water_level": self._tracker.water_level_label(),
            "last_refill_at": self._tracker.state.last_refill_at,
        }


class ValetudoWaterRangeSensor(_ValetudoVirtualConsumableSensor):
    _attr_native_unit_of_measurement = UnitOfArea.SQUARE_METERS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, tracker: ValetudoConsumableTracker, device: dr.DeviceEntry
    ) -> None:
        super().__init__(
            tracker,
            device,
            "estimated_water_range",
            "Estimated Water Range",
            "mdi:ruler-square",
        )

    @property
    def native_value(self) -> float:
        return self._tracker.estimated_water_range_m2()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"water_level": self._tracker.water_level_label()}


class ValetudoDustbagFillSensor(_ValetudoVirtualConsumableSensor):
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, tracker: ValetudoConsumableTracker, device: dr.DeviceEntry
    ) -> None:
        super().__init__(
            tracker, device, "dustbag_fill", "Dustbag Fill", "mdi:delete-variant"
        )

    @property
    def native_value(self) -> float:
        return self._tracker.dustbag_fill_pct()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "weighted_m2_since_reset": round(self._tracker.state.dustbag_used_m2, 1),
            "cleaned_m2_since_reset": round(self._tracker.state.dustbag_raw_m2, 1),
            "capacity_m2": self._tracker.cfg["dustbag_capacity_m2"],
            "has_auto_empty_dock": self._tracker.cfg["has_auto_empty_dock"],
            "runs_since_reset": self._tracker.state.runs_since_bag_reset,
            "auto_empty_events": self._tracker.state.auto_empty_events,
            "estimated_days_left": self._tracker.estimated_bag_days_left(),
            "last_emptied_at": self._tracker.state.last_emptied_at,
        }


class ValetudoMopPadRemainingSensor(_ValetudoVirtualConsumableSensor):
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, tracker: ValetudoConsumableTracker, device: dr.DeviceEntry
    ) -> None:
        super().__init__(
            tracker,
            device,
            "mop_pad_remaining",
            "Mop Pad Remaining",
            "mdi:spray-bottle",
        )

    @property
    def native_value(self) -> float:
        return self._tracker.mop_pad_remaining_pct()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "mopped_m2_since_reset": round(self._tracker.state.mop_m2, 1),
            "interval_m2": self._tracker.cfg["mop_pad_interval_m2"],
            "last_washed_at": self._tracker.state.last_mop_washed_at,
        }


class ValetudoLastCleanedSensor(_ValetudoVirtualConsumableSensor):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self, tracker: ValetudoConsumableTracker, device: dr.DeviceEntry
    ) -> None:
        super().__init__(
            tracker,
            device,
            "last_cleaned_at",
            "Last Cleaned",
            "mdi:clock-check-outline",
        )

    @property
    def native_value(self) -> datetime | None:
        raw = self._tracker.state.last_cleaned_at
        if not raw:
            return None
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None
