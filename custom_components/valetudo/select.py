import logging
from typing import Any

from homeassistant.components import camera
from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_track_state_change_event,
)
from homeassistant.helpers.restore_state import RestoreEntity

from .const import CONF_ENTRY_TYPE, DOMAIN, ENTRY_TYPE_AUGMENTATIONS
from .device_utils import _do_valetudo_put, iter_devices
from .map_utils import extract_map_from_image

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Valetudo select entities."""
    if config_entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_AUGMENTATIONS:
        return

    manager = ValetudoSelectManager(hass, async_add_entities, config_entry.entry_id)
    await manager.async_setup()

    config_entry.async_on_unload(manager.async_unload)

    # Store manager reference if not already there
    if DOMAIN not in hass.data:
        hass.data[DOMAIN] = {}
    if config_entry.entry_id not in hass.data[DOMAIN]:
        pass


class ValetudoSelectManager:
    def __init__(
        self,
        hass: HomeAssistant,
        async_add_entities: AddEntitiesCallback,
        config_entry_id: str,
    ):
        self.hass = hass
        self.async_add_entities = async_add_entities
        self.config_entry_id = config_entry_id
        self._selects: dict[str, list[SelectEntity]] = {}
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
        """Unregister listeners."""
        for unsub in self._listeners:
            unsub()
        self._listeners.clear()
        self._selects.clear()

    @callback
    def _handle_device_registry_update(self, event: Event) -> None:
        action = event.data.get("action")
        device_id = event.data.get("device_id")
        if action in ("create", "update") and isinstance(device_id, str):
            dev_reg = dr.async_get(self.hass)
            device = dev_reg.async_get(device_id)
            if device and getattr(device, "manufacturer", None) == "Valetudo":
                self._try_add_selects(device_id)

    @callback
    def _handle_entity_registry_update(self, event: Event) -> None:
        """Handle entity creation to catch when the base vacuum is added."""
        action = event.data.get("action")
        entity_id = event.data.get("entity_id")
        ent_reg = er.async_get(self.hass)

        if action == "create" and isinstance(entity_id, str):
            entry = ent_reg.async_get(entity_id)
            if entry and entry.device_id and entry.domain == "vacuum":
                self._try_add_selects(entry.device_id)

    def _scan_existing_devices(self) -> None:
        dev_reg = dr.async_get(self.hass)
        for device in iter_devices(dev_reg):
            if getattr(device, "manufacturer", None) == "Valetudo":
                self._try_add_selects(device.id)

    def _try_add_selects(self, device_id: str) -> None:
        dev_reg = dr.async_get(self.hass)
        device = dev_reg.async_get(device_id)
        if not device or getattr(device, "manufacturer", None) != "Valetudo":
            return

        ent_reg = er.async_get(self.hass)
        device_entities = er.async_entries_for_device(ent_reg, device_id)

        # Find the vacuum entity and map entity for this device
        vacuum_entity = next((e for e in device_entities if e.domain == "vacuum"), None)
        map_entity = next(
            (
                e
                for e in device_entities
                if e.domain == "camera" and "map" in e.entity_id
            ),
            None,
        )

        if not vacuum_entity or not map_entity:
            _LOGGER.debug(
                f"Skipping select creation for device {device.name}: missing vacuum or map entity."
            )
            return

        # Initialize _selects entry if it doesn't exist
        if device_id not in self._selects:
            self._selects[device_id] = []

        if not any(isinstance(s, ValetudoRoomSelect) for s in self._selects[device_id]):
            _LOGGER.debug(f"Creating ValetudoRoomSelect for device {device.name}")
            select = ValetudoRoomSelect(self.hass, device, map_entity.entity_id)
            self._selects[device_id].append(select)
            self.async_add_entities([select])


class ValetudoRoomSelect(SelectEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_name = "Room Selection"
    _attr_icon = "mdi:floor-plan"
    _attr_should_poll = False

    def __init__(self, hass: HomeAssistant, device: dr.DeviceEntry, map_entity_id: str):
        self.hass = hass
        self._map_entity_id = map_entity_id
        self._device_info = device
        self._attr_unique_id = f"{device.id}_room_select"
        self._attr_device_info = {
            "connections": device.connections,
            "identifiers": device.identifiers,
        }
        self._attr_current_option: str | None = None
        self._attr_options: list[str] = []
        self._rooms: dict[str, str] = {}  # Name -> ID
        self._attr_extra_state_attributes: dict[str, Any] = {}
        self._attr_available = False

        # Device ID for REST calls
        self._device_id = device.id

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        # Restore last state
        last_state = await self.async_get_last_state()
        if last_state is not None:
            options = last_state.attributes.get("options", [])
            rooms = last_state.attributes.get("room_ids", {})
            if isinstance(options, list) and options:
                self._attr_options = [str(o) for o in options]
                self._rooms = rooms if isinstance(rooms, dict) else {}
                if (
                    last_state.state not in ("unavailable", "unknown", "")
                    and last_state.state in self._attr_options
                ):
                    self._attr_current_option = last_state.state
                else:
                    self._attr_current_option = self._attr_options[0]
                self._attr_extra_state_attributes = {
                    "room_ids": self._rooms,
                    "selected_room_id": self._rooms.get(
                        self._attr_current_option or ""
                    ),
                }
                self._attr_available = True
                _LOGGER.debug(
                    f"Restored {len(self._attr_options)} rooms for {self.unique_id}"
                )

        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._map_entity_id], self._handle_map_update
            )
        )
        if not self._attr_options or not self._attr_available:
            self.hass.async_create_task(self._update_from_map())

    @callback
    def _handle_map_update(self, event: Any) -> None:
        self.hass.async_create_task(self._update_from_map())

    async def _update_from_map(self) -> None:
        # Ensure map entity still exists
        if self.hass.states.get(self._map_entity_id) is None:
            if self._attr_available:
                _LOGGER.debug(
                    f"Map entity {self._map_entity_id} not found, marking select as unavailable"
                )
                self._attr_available = False
                self.async_write_ha_state()
            return

        try:
            image_obj = await camera.async_get_image(self.hass, self._map_entity_id)
            map_data = await self.hass.async_add_executor_job(
                extract_map_from_image, image_obj.content
            )
            if not map_data:
                return

            rooms = {}
            for layer in map_data.get("layers", []):
                if layer.get("type") == "segment":
                    meta = layer.get("metaData", {})
                    s_id = meta.get("segmentId")
                    s_name = meta.get("name") or f"Room {s_id}"
                    if s_id:
                        rooms[s_name] = str(s_id)

            # Only mark available if we actually got rooms
            if rooms:
                self._rooms = rooms
                self._attr_options = sorted(rooms.keys())
                self._attr_available = True
                if self._attr_current_option not in self._attr_options:
                    self._attr_current_option = self._attr_options[0]
                self._attr_extra_state_attributes = {
                    "room_ids": self._rooms,
                    "selected_room_id": self._rooms.get(
                        self._attr_current_option or ""
                    ),
                }
                self.async_write_ha_state()
        except camera.HomeAssistantError as e:
            _LOGGER.debug(
                "Intermittent error fetching map for %s: %s", self._map_entity_id, e
            )
            # Only mark unavailable if we have no cached rooms
            if not self._attr_options and self._attr_available:
                self._attr_available = False
                self.async_write_ha_state()
        except Exception:
            _LOGGER.exception("Error updating rooms from map")
            if not self._attr_options and self._attr_available:
                self._attr_available = False
                self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        self._attr_current_option = option
        self._attr_extra_state_attributes["selected_room_id"] = self._rooms.get(option)
        self.async_write_ha_state()

        # Trigger cleaning via REST if possible
        if option in self._rooms:
            room_id = self._rooms[option]
            await _do_valetudo_put(
                self.hass,
                self._device_id,
                "/api/v2/robot/capabilities/MapSegmentationCapability",
                {"action": "start_segment_action", "segment_ids": [room_id]},
            )
            _LOGGER.info(f"Triggered cleaning for room {option} ({room_id})")
