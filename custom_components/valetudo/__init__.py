import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later

from .const import (
    CONF_ENTRY_TYPE,
    DATA_CONSUMABLE_MANAGER,
    DOMAIN,
    ENTRY_TYPE_AUGMENTATIONS,
    ENTRY_TYPE_ICONS,
    PLATFORMS,
)
from .consumables import ValetudoConsumableManager
from .custom_icons import async_setup_icons
from .device_utils import (
    async_enrich_registry,
    is_valetudo_device,
    iter_devices,
    setup_merge_maintenance,
)
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload integration entry when opt-in consumable options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    entry_type = entry.data.get(CONF_ENTRY_TYPE)

    if entry_type == ENTRY_TYPE_ICONS:
        await async_setup_icons(hass)

    elif entry_type == ENTRY_TYPE_AUGMENTATIONS:
        hass.data.setdefault(DOMAIN, {})
        hass.data[DOMAIN].setdefault(DATA_CONSUMABLE_MANAGER, {})
        manager = ValetudoConsumableManager(hass, entry)
        await manager.async_load()
        hass.data[DOMAIN][DATA_CONSUMABLE_MANAGER][entry.entry_id] = manager
        entry.async_on_unload(entry.add_update_listener(_async_options_updated))

        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

        if "unsubs" not in hass.data[DOMAIN]:
            hass.data[DOMAIN]["unsubs"] = {}

        async def trigger_enrichment(_: Any = None) -> None:
            dev_reg = dr.async_get(hass)
            ent_reg = er.async_get(hass)

            for device in iter_devices(dev_reg):
                if not is_valetudo_device(device):
                    continue

                entries = er.async_entries_for_device(ent_reg, device.id)
                vacuum_entity_id = next(
                    (e.entity_id for e in entries if e.domain == "vacuum"), None
                )
                if not vacuum_entity_id:
                    continue

                moved = await async_enrich_registry(
                    hass, entry.entry_id, device.id, vacuum_entity_id
                )

                if moved:
                    # Clear existing listener for this device if any
                    if device.id in hass.data[DOMAIN]["unsubs"]:
                        hass.data[DOMAIN]["unsubs"][device.id]()

                    unsub = setup_merge_maintenance(hass, device.id, moved)
                    hass.data[DOMAIN]["unsubs"][device.id] = unsub
                    entry.async_on_unload(unsub)

        hass.async_create_background_task(
            trigger_enrichment(), f"{DOMAIN}_enrichment_{entry.entry_id}"
        )
        async_call_later(hass, 60, trigger_enrichment)

    await async_setup_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    entry_type = entry.data.get(CONF_ENTRY_TYPE)
    if entry_type == ENTRY_TYPE_AUGMENTATIONS:
        manager = (
            hass.data.get(DOMAIN, {})
            .get(DATA_CONSUMABLE_MANAGER, {})
            .pop(entry.entry_id, None)
        )
        if manager is not None:
            await manager.async_unload()
        return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    return True
