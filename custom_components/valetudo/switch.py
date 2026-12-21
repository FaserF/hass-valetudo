import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_track_state_change_event,
)

from .const import CONF_ENTRY_TYPE, ENTRY_TYPE_AUGMENTATIONS
from .device_utils import _do_valetudo_put, iter_devices

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Valetudo switch entities."""
    if config_entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_AUGMENTATIONS:
        return

    manager = ValetudoSwitchManager(hass, async_add_entities, config_entry.entry_id)
    await manager.async_setup()

    config_entry.async_on_unload(manager.async_unload)


class ValetudoSwitchManager:
    def __init__(
        self,
        hass: HomeAssistant,
        async_add_entities: AddEntitiesCallback,
        config_entry_id: str,
    ):
        self.hass = hass
        self.async_add_entities = async_add_entities
        self.config_entry_id = config_entry_id
        self._switches: dict[str, list[SwitchEntity]] = {}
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
            if isinstance(unsub, tuple):
                unsub[0]()
            else:
                unsub()
        self._listeners.clear()
        self._switches.clear()

    @callback
    def _handle_device_registry_update(self, event: Event) -> None:
        action = event.data.get("action")
        device_id = event.data.get("device_id")
        if action in ("create", "update") and isinstance(device_id, str):
            dev_reg = dr.async_get(self.hass)
            device = dev_reg.async_get(device_id)
            if device and getattr(device, "manufacturer", None) == "Valetudo":
                self._try_add_switches(device_id)

    @callback
    def _handle_entity_registry_update(self, event: Event) -> None:
        """Handle entity creation to catch when the base vacuum is added."""
        action = event.data.get("action")
        entity_id = event.data.get("entity_id")
        ent_reg = er.async_get(self.hass)

        if action == "create" and isinstance(entity_id, str):
            entry = ent_reg.async_get(entity_id)
            if entry and entry.device_id and entry.domain == "vacuum":
                self._try_add_switches(entry.device_id)

    def _scan_existing_devices(self) -> None:
        dev_reg = dr.async_get(self.hass)
        for device in iter_devices(dev_reg):
            if getattr(device, "manufacturer", None) == "Valetudo":
                self._try_add_switches(device.id)

    def _try_add_switches(self, device_id: str) -> None:
        dev_reg = dr.async_get(self.hass)
        device = dev_reg.async_get(device_id)
        if not device or getattr(device, "manufacturer", None) != "Valetudo":
            return

        ent_reg = er.async_get(self.hass)
        device_entities = er.async_entries_for_device(ent_reg, device_id)

        vacuum_entity = next((e for e in device_entities if e.domain == "vacuum"), None)
        if not vacuum_entity:
            return

        if device_id not in self._switches:
            self._switches[device_id] = []

        # Avoid duplicate switches or double registration
        if any(
            isinstance(s, ValetudoCarpetBoostSwitch) for s in self._switches[device_id]
        ):
            return

        _LOGGER.debug(f"Creating ValetudoCarpetBoostSwitch for device {device.name}")
        switch = ValetudoCarpetBoostSwitch(self.hass, device, vacuum_entity.entity_id)
        self._switches[device_id].append(switch)
        self.async_add_entities([switch])


class ValetudoCarpetBoostSwitch(SwitchEntity):
    _attr_has_entity_name = True
    _attr_name = "Carpet Boost"
    _attr_icon = "mdi:rug"
    _attr_should_poll = False
    _attr_entity_registry_enabled_default = False
    _attr_entity_category = er.EntityCategory.CONFIG

    def __init__(
        self, hass: HomeAssistant, device: dr.DeviceEntry, vacuum_entity_id: str
    ):
        self.hass = hass
        self._vacuum_entity_id = vacuum_entity_id
        self._attr_unique_id = f"{device.id}_carpet_boost"
        self._attr_device_info = {
            "connections": device.connections,
            "identifiers": device.identifiers,
        }
        self._attr_is_on: bool | None = None
        self._device_id = device.id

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
        val = state.attributes.get("carpet_mode") or state.attributes.get(
            "carpet_boost"
        )
        if val is not None:
            is_on = str(val).lower() in ("true", "on", "enabled", "1")
            if is_on != self._attr_is_on:
                self._attr_is_on = is_on
                self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the entity on."""
        await self._send_command("ON")

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the entity off."""
        await self._send_command("OFF")

    async def _send_command(self, command: str) -> None:
        action = "enable" if command == "ON" else "disable"
        await _do_valetudo_put(
            self.hass,
            self._device_id,
            "/api/v2/robot/capabilities/CarpetModeControlCapability",
            {"action": action},
        )
        self._attr_is_on = command == "ON"
        self.async_write_ha_state()
