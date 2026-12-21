import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components import camera
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.components.vacuum import VacuumActivity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfArea
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)

from .const import (
    CONF_ENTRY_TYPE,
    DATA_CONSUMABLE_MANAGER,
    DOMAIN,
    ENTRY_TYPE_AUGMENTATIONS,
)
from .consumables import ValetudoConsumableManager, ValetudoConsumableTracker
from .device_utils import iter_devices
from .map_utils import approximate_segment, extract_map_from_image, unpack_pixels

_LOGGER = logging.getLogger(__name__)

INTERVAL_ACTIVE = timedelta(seconds=2)
INTERVAL_IDLE = timedelta(seconds=60)

ACTIVE_STATES = {
    VacuumActivity.CLEANING,
    VacuumActivity.RETURNING,
}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Valetudo sensors."""
    if config_entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_AUGMENTATIONS:
        return

    manager = ValetudoSensorManager(hass, async_add_entities, config_entry.entry_id)
    await manager.async_setup()

    if DOMAIN not in hass.data:
        hass.data[DOMAIN] = {}
    hass.data[DOMAIN][config_entry.entry_id] = manager

    config_entry.async_on_unload(manager.async_unload)

    consumable_mgr: ValetudoConsumableManager | None = (
        hass.data.get(DOMAIN, {})
        .get(DATA_CONSUMABLE_MANAGER, {})
        .get(config_entry.entry_id)
    )
    if consumable_mgr is not None and consumable_mgr.cfg["enabled"]:
        dev_reg = dr.async_get(hass)
        virtual_entities: list[SensorEntity] = []
        for device_id, tracker in consumable_mgr.trackers.items():
            device = dev_reg.async_get(device_id)
            if device is None:
                continue
            if not tracker.info.has_native_water_level:
                virtual_entities.append(ValetudoWaterRemainingSensor(tracker, device))
                virtual_entities.append(ValetudoWaterRangeSensor(tracker, device))
            if not tracker.info.has_native_dustbag_level:
                virtual_entities.append(ValetudoDustbagFillSensor(tracker, device))
            if not tracker.info.has_native_mop_life:
                virtual_entities.append(ValetudoMopPadRemainingSensor(tracker, device))
            virtual_entities.append(ValetudoLastCleanedSensor(tracker, device))
        if virtual_entities:
            async_add_entities(virtual_entities)


class ValetudoSensorManager:
    """
    Manages creation and removal of sensors for Valetudo devices.
    Watches the registry to handle device lifecycle events (creation/deletion via MQTT).
    """

    def __init__(
        self,
        hass: HomeAssistant,
        async_add_entities: AddEntitiesCallback,
        config_entry_id: str,
    ):
        self.hass = hass
        self.async_add_entities = async_add_entities
        self.config_entry_id = config_entry_id

        self._sensors: dict[str, list[SensorEntity]] = {}
        self._listeners: list[Any] = []

    async def async_setup(self) -> None:
        self._scan_existing_devices()

        self._listeners.append(
            self.hass.bus.async_listen(
                dr.EVENT_DEVICE_REGISTRY_UPDATED, self._handle_device_registry_update
            )
        )

        self._listeners.append(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._handle_entity_registry_update
            )
        )

    @callback
    def async_unload(self) -> None:
        for unsub in self._listeners:
            unsub()
        self._listeners.clear()
        self._sensors.clear()

    def _scan_existing_devices(self) -> None:
        dev_reg = dr.async_get(self.hass)
        for device in iter_devices(dev_reg):
            if getattr(device, "manufacturer", None) == "Valetudo":
                self._try_add_sensors(device.id)

    @callback
    def _handle_device_registry_update(self, event: Event) -> None:
        """Handle explicit device removal events."""
        action = event.data.get("action")
        device_id = event.data.get("device_id")

        if (
            action == "remove"
            and isinstance(device_id, str)
            and device_id in self._sensors
        ):
            _LOGGER.debug(f"Device {device_id} removed. Cleaning up sensors.")
            sensors = self._sensors.pop(device_id)
            for sensor in sensors:
                if sensor.hass:
                    self.hass.async_create_task(sensor.async_remove())
            return

        if action in ("create", "update") and isinstance(device_id, str):
            dev_reg = dr.async_get(self.hass)
            device = dev_reg.async_get(device_id)
            if device and getattr(device, "manufacturer", None) == "Valetudo":
                self._try_add_sensors(device_id)

    @callback
    def _handle_entity_registry_update(self, event: Event) -> None:
        """Handle entity removal (e.g. MQTT device deletion) to clean up orphaned augmentation devices."""
        action = event.data.get("action")
        entity_id = event.data.get("entity_id")
        ent_reg = er.async_get(self.hass)

        if action == "create" and isinstance(entity_id, str):
            entry = ent_reg.async_get(entity_id)
            if entry and entry.device_id:
                self._try_add_sensors(entry.device_id)
            return

        if action == "remove":
            # Check for orphaned devices (Last Man Standing logic)
            # We must check all managed devices as we don't know which device the removed entity belonged to.
            for device_id, sensors in list(self._sensors.items()):
                device_entities = er.async_entries_for_device(ent_reg, device_id)

                # Check if there are any entities belonging to OTHER config entries (e.g. MQTT)
                other_config_entries = False
                for entry in device_entities:
                    if entry.config_entry_id != self.config_entry_id:
                        other_config_entries = True
                        break

                # If NO other config entries exist for this device, it means the
                # original integration (MQTT) is gone.
                if not other_config_entries:
                    # 1. Remove our Sensor Entities
                    for sensor in sensors:
                        if sensor.hass:
                            self.hass.async_create_task(sensor.async_remove())

                    del self._sensors[device_id]

                    # 2. Delete the Device Entry from the Registry
                    # We must perform this cleanup, otherwise the device remains as an empty shell.
                    dev_reg = dr.async_get(self.hass)
                    dev_reg.async_remove_device(device_id)

    def _try_add_sensors(self, device_id: str) -> None:
        dev_reg = dr.async_get(self.hass)
        device = dev_reg.async_get(device_id)

        if not device or getattr(device, "manufacturer", None) != "Valetudo":
            return

        ent_reg = er.async_get(self.hass)
        device_entities = er.async_entries_for_device(ent_reg, device_id)

        next((e for e in device_entities if e.domain == "vacuum"), None)

        map_entity = next(
            (
                e
                for e in device_entities
                if e.domain == "camera" and e.entity_id.endswith("_map_data")
            ),
            None,
        )
        vacuum_entity = next((e for e in device_entities if e.domain == "vacuum"), None)

        if not vacuum_entity or not map_entity:
            return

        if device_id not in self._sensors:
            self._sensors[device_id] = []

        sensor_classes = [
            ValetudoEstimatedSegmentSensor,
            ValetudoWifiSSIDSensor,
            ValetudoWifiSignalSensor,
            ValetudoBrushConsumableSensor,
            ValetudoFilterConsumableSensor,
        ]

        new_entities = []
        for Cls in sensor_classes:
            if any(isinstance(s, Cls) for s in self._sensors[device_id]):
                continue

            _LOGGER.debug(f"Creating {Cls.__name__} for device {device.name}")
            sensor = Cls(
                self.hass, device, map_entity.entity_id, vacuum_entity.entity_id
            )
            self._sensors[device_id].append(sensor)
            new_entities.append(sensor)

        if new_entities:
            self.async_add_entities(new_entities)


class ValetudoEstimatedSegmentSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Estimated Segment"
    _attr_icon = "mdi:floor-plan"
    _attr_should_poll = False
    _attr_entity_registry_enabled_default = False

    def __init__(
        self,
        hass: HomeAssistant,
        device: dr.DeviceEntry,
        map_entity_id: str,
        vacuum_entity_id: str,
    ):
        self.hass = hass
        self._map_entity_id = map_entity_id
        self._vacuum_entity_id = vacuum_entity_id
        self._device_info = device
        self._attr_unique_id = f"{device.id}_estimated_segment"
        self._attr_device_info = {
            "connections": device.connections,
            "identifiers": device.identifiers,
        }
        self._attr_native_value: str | float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

        self._attr_available = False

        self._process_lock = asyncio.Lock()
        self._timer_unsub: CALLBACK_TYPE | None = None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._vacuum_entity_id], self._handle_vacuum_update
            )
        )
        self.async_on_remove(self._stop_timer)

        state_obj = self.hass.states.get(self._vacuum_entity_id)
        initial_state = state_obj.state if state_obj else STATE_UNKNOWN
        self._handle_state_update(initial_state)

    @callback
    def _handle_vacuum_update(self, event: Any) -> None:
        new_state = event.data.get("new_state")
        state_str = new_state.state if new_state else STATE_UNKNOWN
        self._handle_state_update(state_str)

    def _handle_state_update(self, state: str) -> None:
        if state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            self._attr_available = False
            self._stop_timer()
            self._last_nonce = None
            self.async_write_ha_state()
            return

        was_unavailable = not self._attr_available
        self._attr_available = True

        target_interval = INTERVAL_ACTIVE if state in ACTIVE_STATES else INTERVAL_IDLE
        self._schedule_timer(target_interval)

        if was_unavailable or target_interval == INTERVAL_ACTIVE:
            self.hass.async_create_task(self._check_map_update(None))

    def _schedule_timer(self, interval: timedelta) -> None:
        self._stop_timer()
        self._timer_unsub = async_track_time_interval(
            self.hass, self._check_map_update, interval
        )

    def _stop_timer(self) -> None:
        if self._timer_unsub:
            self._timer_unsub()
            self._timer_unsub = None

    async def _check_map_update(self, _: Any) -> None:
        """Called by timer to check the camera entity for new data."""
        if self._process_lock.locked():
            return

        async with self._process_lock:
            try:
                image_obj = await camera.async_get_image(self.hass, self._map_entity_id)
                image_bytes = image_obj.content
            except Exception:  # noqa: BLE001
                return

            try:
                raw_map_data = await self.hass.async_add_executor_job(
                    extract_map_from_image, image_bytes
                )
            except Exception:  # noqa: BLE001
                return

            if not raw_map_data:
                return

            current_nonce = raw_map_data.get("metaData", {}).get("nonce")
            if current_nonce and current_nonce == self._last_nonce:
                return

            self._last_nonce = current_nonce

            try:
                segment_info = await self.hass.async_add_executor_job(
                    self._approximate_segment, raw_map_data
                )

                if segment_info:
                    self._attr_native_value = (
                        segment_info.get("name") or f"Segment {segment_info.get('id')}"
                    )
                    self._attr_extra_state_attributes = {
                        "segment_id": segment_info.get("id"),
                    }
                else:
                    self._attr_native_value = "Unknown"
                    self._attr_extra_state_attributes = {}

                self.async_write_ha_state()

            except Exception:  # noqa: BLE001
                return

    def _approximate_segment(self, map_data: dict) -> dict | None:
        unpacked_pixels = unpack_pixels(map_data)
        approximated_segment = approximate_segment(unpacked_pixels)

        return approximated_segment


class ValetudoWifiSSIDSensor(SensorEntity):
    """Sensor for the Wi-Fi SSID."""

    _attr_has_entity_name = True
    _attr_name = "Wi-Fi SSID"
    _attr_icon = "mdi:wifi"
    _attr_should_poll = False
    _attr_entity_registry_enabled_default = False
    _attr_entity_category = er.EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        hass: HomeAssistant,
        device: dr.DeviceEntry,
        map_entity_id: str,
        vacuum_entity_id: str,
    ):
        self.hass = hass
        self._vacuum_entity_id = vacuum_entity_id
        self._attr_unique_id = f"{device.id}_wifi_ssid"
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
        ssid = state.attributes.get("ssid")
        if ssid != self._attr_native_value:
            self._attr_native_value = ssid
            self.async_write_ha_state()


class ValetudoWifiSignalSensor(SensorEntity):
    """Sensor for the Wi-Fi signal strength (RSSI)."""

    _attr_has_entity_name = True
    _attr_name = "Wi-Fi Signal Strength"
    _attr_icon = "mdi:wifi"
    _attr_should_poll = False
    _attr_entity_registry_enabled_default = False
    _attr_entity_category = er.EntityCategory.DIAGNOSTIC
    _attr_native_unit_of_measurement = "dBm"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        hass: HomeAssistant,
        device: dr.DeviceEntry,
        map_entity_id: str,
        vacuum_entity_id: str,
    ):
        self.hass = hass
        self._vacuum_entity_id = vacuum_entity_id
        self._attr_unique_id = f"{device.id}_wifi_signal"
        self._attr_device_info = {
            "connections": device.connections,
            "identifiers": device.identifiers,
        }
        self._attr_native_value: float | None = None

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
        rssi = state.attributes.get("rssi")
        if rssi is not None and rssi != self._attr_native_value:
            self._attr_native_value = float(rssi)
            self.async_write_ha_state()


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
