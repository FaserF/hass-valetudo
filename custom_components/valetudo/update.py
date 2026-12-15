import logging
from datetime import timedelta
from typing import Any

import aiohttp
from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_call_later,
)
from homeassistant.helpers.restore_state import RestoreEntity

from .const import (
    CONF_ENTRY_TYPE,
    ENTRY_TYPE_AUGMENTATIONS,
    VALETUDO_LATEST_RELEASE_API,
    VALETUDO_RELEASES_URL,
)
from .device_utils import iter_devices
from .updater_client import async_run_valetudo_update

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(hours=1)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Valetudo update entities."""
    if config_entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_AUGMENTATIONS:
        return

    manager = ValetudoUpdateManager(hass, async_add_entities, config_entry.entry_id)
    await manager.async_setup()

    config_entry.async_on_unload(manager.async_unload)


class ValetudoUpdateManager:
    """Manages creation and removal of update entities for Valetudo devices."""

    def __init__(
        self,
        hass: HomeAssistant,
        async_add_entities: AddEntitiesCallback,
        config_entry_id: str,
    ):
        self.hass = hass
        self.async_add_entities = async_add_entities
        self.config_entry_id = config_entry_id
        self._entities: dict[str, list[UpdateEntity]] = {}
        self._listeners: list[Any] = []

    async def async_setup(self):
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
    def async_unload(self):
        """Unregister listeners."""
        for listener in self._listeners:
            if isinstance(listener, tuple):
                listener[0]()
            else:
                listener()
        self._listeners.clear()
        self._entities.clear()

    def _scan_existing_devices(self):
        dev_reg = dr.async_get(self.hass)
        for device in iter_devices(dev_reg):
            if device.manufacturer == "Valetudo":
                self._try_add_entities(device.id)

    @callback
    def _handle_device_registry_update(self, event: Event):
        action = event.data.get("action")
        device_id = event.data.get("device_id")

        if action in ("create", "update") and isinstance(device_id, str):
            dev_reg = dr.async_get(self.hass)
            device = dev_reg.async_get(device_id)
            if device and device.manufacturer == "Valetudo":
                self._try_add_entities(device_id)
                # Notify existing entities of the registry update (e.g. name or connection changes)
                if device_id in self._entities:
                    for entity in self._entities[device_id]:
                        if isinstance(entity, ValetudoUpdateEntity):
                            entity.async_update_device(device)

    @callback
    def _handle_entity_registry_update(self, event: Event):
        """Handle entity creation to catch when the base vacuum is added."""
        action = event.data.get("action")
        entity_id = event.data.get("entity_id")
        ent_reg = er.async_get(self.hass)

        if action == "create" and isinstance(entity_id, str):
            entry = ent_reg.async_get(entity_id)
            if entry and entry.device_id and entry.domain == "vacuum":
                self._try_add_entities(entry.device_id)

    def _try_add_entities(self, device_id: str):
        dev_reg = dr.async_get(self.hass)
        device = dev_reg.async_get(device_id)

        if not device or device.manufacturer != "Valetudo":
            return

        # Ensure the base vacuum entity exists before adding our augmentation
        ent_reg = er.async_get(self.hass)
        device_entities = er.async_entries_for_device(ent_reg, device_id)
        vacuum_entity = next((e for e in device_entities if e.domain == "vacuum"), None)
        if not vacuum_entity:
            return

        if device_id not in self._entities:
            self._entities[device_id] = []

        if any(isinstance(e, ValetudoUpdateEntity) for e in self._entities[device_id]):
            return

        _LOGGER.debug(f"Creating ValetudoUpdateEntity for device {device.name}")
        entity = ValetudoUpdateEntity(self.hass, device)
        self._entities[device_id].append(entity)
        self.async_add_entities([entity])


class ValetudoUpdateEntity(UpdateEntity, RestoreEntity):
    """Update entity for Valetudo firmware."""

    _attr_has_entity_name = True
    _attr_name = "Valetudo Firmware"
    _attr_title = "Valetudo"
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.PROGRESS
        | UpdateEntityFeature.RELEASE_NOTES
    )
    _attr_should_poll = False
    _attr_update_percentage: int | float | None = None

    def __init__(self, hass: HomeAssistant, device: dr.DeviceEntry):
        self.hass = hass
        self._device = device
        self._attr_unique_id = f"{device.id}_firmware"
        self._attr_device_info = {
            "connections": device.connections,
            "identifiers": device.identifiers,
        }
        self._attr_installed_version = device.sw_version
        self._attr_latest_version: str | None = None
        self._attr_release_summary: str | None = None
        self._release_notes: str | None = None
        self._attr_release_url = VALETUDO_RELEASES_URL
        self._attr_in_progress = False

    @callback
    def async_update_device(self, device: dr.DeviceEntry) -> None:
        """Update device reference and refresh HA state when Device Registry changes."""
        self._device = device
        self._attr_device_info = {
            "connections": device.connections,
            "identifiers": device.identifiers,
        }
        if device.sw_version and self._attr_installed_version != device.sw_version:
            self._attr_installed_version = device.sw_version
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """Handle entity which will be added."""
        await super().async_added_to_hass()

        # Listen to direct device registry updates for this device (e.g. name or connection updates)
        @callback
        def _on_device_registry_update(event: Event):
            if event.data.get("device_id") == self._device.id:
                dev_reg = dr.async_get(self.hass)
                dev = dev_reg.async_get(self._device.id)
                if dev:
                    self.async_update_device(dev)

        self.async_on_remove(
            self.hass.bus.async_listen(
                dr.EVENT_DEVICE_REGISTRY_UPDATED, _on_device_registry_update
            )
        )

        # Restore last state
        last_state = await self.async_get_last_state()
        if last_state is not None:
            if not self._attr_installed_version:
                self._attr_installed_version = last_state.attributes.get(
                    "installed_version"
                )
            self._attr_latest_version = last_state.attributes.get("latest_version")
            self._attr_release_summary = last_state.attributes.get("release_summary")
            _LOGGER.debug(
                f"Restored state for {self.unique_id}: {self._attr_installed_version} -> {self._attr_latest_version}"
            )

        async def _initial_fetch(_now=None) -> None:
            await self.async_update()
            self.async_write_ha_state()

        async_call_later(self.hass, 10, _initial_fetch)

        self.async_on_remove(async_call_later(self.hass, 3600, _initial_fetch))

    async def async_release_notes(self) -> str | None:
        """Return the release notes (changelog) from GitHub."""
        if not self._release_notes:
            await self.async_update()
        return self._release_notes

    async def async_update(self) -> None:
        """Fetch latest version from GitHub."""
        _LOGGER.debug(f"Updating Valetudo version for {self.unique_id}")
        try:
            session = async_get_clientsession(self.hass)
            headers = {
                "User-Agent": "HomeAssistant-Valetudo-Integration",
                "Accept": "application/vnd.github.v3+json",
            }
            async with session.get(
                VALETUDO_LATEST_RELEASE_API,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as response:
                if response.status == 200:
                    data = await response.json()
                    new_version = data.get("tag_name")
                    if new_version:
                        self._attr_latest_version = new_version
                        body = data.get("body")
                        self._release_notes = (
                            body if isinstance(body, str) and body.strip() else None
                        )
                        if html_url := data.get("html_url"):
                            self._attr_release_url = html_url
                        if self._release_notes:
                            first_para = self._release_notes.split("\n\n")[0].strip()
                            self._attr_release_summary = (
                                first_para[:252] + "..."
                                if len(first_para) > 255
                                else first_para
                            )
                        _LOGGER.debug(
                            f"Successfully fetched Valetudo version: {self._attr_latest_version}"
                        )
                    else:
                        _LOGGER.warning("GitHub API returned 200 but no tag_name found")
                elif response.status == 403:
                    _LOGGER.info(
                        "GitHub API rate limit hit (HTTP 403) while fetching Valetudo release info; cached version will be used."
                    )
                else:
                    _LOGGER.warning(
                        f"Failed to fetch Valetudo version from GitHub: {response.status}"
                    )
        except (TimeoutError, aiohttp.ClientError) as err:
            _LOGGER.warning(
                f"Could not fetch Valetudo version from GitHub (network/timeout): {err}"
            )
        except Exception:
            _LOGGER.exception("Unexpected error fetching Valetudo version")

        # Refresh installed version from device registry in case it changed
        dev_reg = dr.async_get(self.hass)
        device = dev_reg.async_get(self._device.id)
        if device:
            if device.sw_version:
                if self._attr_installed_version != device.sw_version:
                    _LOGGER.info(
                        f"Refreshed installed version for {self.unique_id}: {device.sw_version}"
                    )
                    self._attr_installed_version = device.sw_version
            else:
                _LOGGER.debug(f"Device {self._device.id} has no sw_version in registry")
        else:
            _LOGGER.warning(
                f"Device {self._device.id} not found in registry during version refresh"
            )

        # Log final state for debugging
        _LOGGER.debug(
            "Final state for %s: installed=%s, latest=%s",
            self.unique_id,
            self._attr_installed_version,
            self._attr_latest_version,
        )
        self.async_write_ha_state()

    async def async_install(
        self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        """Trigger firmware update via Valetudo REST API."""

        def _on_progress(pct: int) -> None:
            if self._attr_update_percentage != pct:
                self._attr_update_percentage = pct
                self.async_write_ha_state()

        def _on_in_progress(active: bool) -> None:
            self._attr_in_progress = active
            self.async_write_ha_state()

        await async_run_valetudo_update(
            self.hass,
            self._device,
            version,
            _on_progress,
            _on_in_progress,
        )
