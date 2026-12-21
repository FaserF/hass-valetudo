"""Optional binary sensors for Valetudo virtual consumable tracking."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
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
class ValetudoAlertDescription(BinarySensorEntityDescription):
    state_fn: Callable[[ValetudoConsumableTracker], bool]
    skip_fn: Callable[[ValetudoConsumableTracker], bool]


ALERTS: tuple[ValetudoAlertDescription, ...] = (
    ValetudoAlertDescription(
        key="water_tank_low",
        name="Water Tank Low",
        icon="mdi:water-alert",
        device_class=BinarySensorDeviceClass.PROBLEM,
        state_fn=lambda tr: tr.is_water_low(),
        skip_fn=lambda tr: tr.info.has_native_water_level,
    ),
    ValetudoAlertDescription(
        key="dustbag_full",
        name="Dustbag Full",
        icon="mdi:delete-alert",
        device_class=BinarySensorDeviceClass.PROBLEM,
        state_fn=lambda tr: tr.is_dustbag_full(),
        skip_fn=lambda tr: tr.info.has_native_dustbag_level,
    ),
    ValetudoAlertDescription(
        key="mop_pad_due",
        name="Mop Pad Wash Due",
        icon="mdi:spray-bottle",
        device_class=BinarySensorDeviceClass.PROBLEM,
        state_fn=lambda tr: tr.is_mop_pad_due(),
        skip_fn=lambda tr: tr.info.has_native_mop_life,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up opt-in consumable alert binary sensors."""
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
    entities: list[BinarySensorEntity] = []
    for device_id, tracker in manager.trackers.items():
        device = dev_reg.async_get(device_id)
        if device is None:
            continue
        for desc in ALERTS:
            if not desc.skip_fn(tracker):
                entities.append(ValetudoConsumableAlert(tracker, device, desc))
    if entities:
        async_add_entities(entities)


class ValetudoConsumableAlert(BinarySensorEntity):
    """Virtual consumable threshold alert entity."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    entity_description: ValetudoAlertDescription

    def __init__(
        self,
        tracker: ValetudoConsumableTracker,
        device: dr.DeviceEntry,
        description: ValetudoAlertDescription,
    ) -> None:
        self._tracker = tracker
        self.entity_description = description
        self._attr_unique_id = f"{device.id}_{description.key}"
        self._attr_device_info = {
            "connections": device.connections,
            "identifiers": device.identifiers,
        }

    @property
    def is_on(self) -> bool:
        return self.entity_description.state_fn(self._tracker)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._tracker.add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()
