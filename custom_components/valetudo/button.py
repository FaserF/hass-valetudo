"""Optional reset buttons for Valetudo virtual consumable tracking."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_ENTRY_TYPE,
    DATA_CONSUMABLE_MANAGER,
    DOMAIN,
    ENTRY_TYPE_AUGMENTATIONS,
)
from .consumables import ValetudoConsumableManager, ValetudoConsumableTracker


@dataclass(frozen=True, kw_only=True)
class ValetudoResetButtonDescription(ButtonEntityDescription):
    consumable: str


BUTTONS: tuple[ValetudoResetButtonDescription, ...] = (
    ValetudoResetButtonDescription(
        key="reset_water_tank",
        name="Reset Water Tank",
        icon="mdi:water-sync",
        consumable="water_tank",
    ),
    ValetudoResetButtonDescription(
        key="reset_dustbag",
        name="Reset Dustbag",
        icon="mdi:delete-empty",
        consumable="dustbag",
    ),
    ValetudoResetButtonDescription(
        key="reset_mop_pad",
        name="Reset Mop Pad",
        icon="mdi:washing-machine",
        consumable="mop_pad",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up opt-in consumable reset buttons."""
    if config_entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_AUGMENTATIONS:
        return
    manager: ValetudoConsumableManager | None = (
        hass.data.get(DOMAIN, {})
        .get(DATA_CONSUMABLE_MANAGER, {})
        .get(config_entry.entry_id)
    )
    if manager is None or not manager.cfg["enabled"]:
        return

    dev_reg = dr.async_get(hass)
    entities: list[ButtonEntity] = []
    for device_id, tracker in manager.trackers.items():
        device = dev_reg.async_get(device_id)
        if device is None:
            continue
        for desc in BUTTONS:
            if desc.consumable == "water_tank" and tracker.info.has_native_water_level:
                continue
            if desc.consumable == "dustbag" and tracker.info.has_native_dustbag_level:
                continue
            if desc.consumable == "mop_pad" and tracker.info.has_native_mop_life:
                continue
            entities.append(ValetudoResetButton(tracker, device, desc))
    if entities:
        async_add_entities(entities)


class ValetudoResetButton(ButtonEntity):
    """Button to reset a tracked virtual consumable to 100%."""

    _attr_has_entity_name = True
    entity_description: ValetudoResetButtonDescription

    def __init__(
        self,
        tracker: ValetudoConsumableTracker,
        device: dr.DeviceEntry,
        description: ValetudoResetButtonDescription,
    ) -> None:
        self._tracker = tracker
        self.entity_description = description
        self._attr_unique_id = f"{device.id}_{description.key}"
        self._attr_device_info = {
            "connections": device.connections,
            "identifiers": device.identifiers,
        }

    async def async_press(self) -> None:
        self._tracker.reset(self.entity_description.consumable)
