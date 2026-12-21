from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.service_info.mqtt import MqttServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .const import (
    CONF_AUTO_RESET_WATER,
    CONF_DUSTBAG_CAPACITY_M2,
    CONF_DUSTBAG_HAS_DOCK,
    CONF_DUSTBAG_HIGH_PCT,
    CONF_ENABLE_CONSUMABLES,
    CONF_ENTRY_TYPE,
    CONF_MODEL_PRESET,
    CONF_MOP_PAD_INTERVAL_M2,
    CONF_WATER_DETACH_SECONDS,
    CONF_WATER_LOW_PCT,
    CONF_WATER_RATE_HIGH,
    CONF_WATER_RATE_LOW,
    CONF_WATER_RATE_MEDIUM,
    CONF_WATER_TANK_ML,
    CONSUMABLE_PRESETS,
    DEFAULT_AUTO_RESET_WATER,
    DEFAULT_DUSTBAG_HIGH_PCT,
    DEFAULT_ENABLE_CONSUMABLES,
    DEFAULT_MODEL_PRESET,
    DEFAULT_WATER_DETACH_SECONDS,
    DEFAULT_WATER_LOW_PCT,
    DOMAIN,
    ENTRY_TYPE_AUGMENTATIONS,
    ENTRY_TYPE_ICONS,
)


class FlowHandler(ConfigFlow, domain=DOMAIN):  # type: ignore
    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="user",
            menu_options=[ENTRY_TYPE_ICONS, ENTRY_TYPE_AUGMENTATIONS],
        )

    async def async_step_icons(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        for entry in self._async_current_entries():
            if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_ICONS:
                return self.async_abort(reason="icons_instance_exists")

        if user_input is not None:
            return self.async_create_entry(
                title="Valetudo Icons",
                data={CONF_ENTRY_TYPE: ENTRY_TYPE_ICONS},
            )

        return self.async_show_form(step_id="icons")

    async def async_step_augmentations(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        for entry in self._async_current_entries():
            if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_AUGMENTATIONS:
                return self.async_abort(reason="augmentations_instance_exists")

        if user_input is not None:
            return self.async_create_entry(
                title="Valetudo Augmentations",
                data={CONF_ENTRY_TYPE: ENTRY_TYPE_AUGMENTATIONS},
            )

        return self.async_show_form(step_id="augmentations")

    async def async_step_mqtt(
        self, discovery_info: MqttServiceInfo
    ) -> ConfigFlowResult:
        """Handle MQTT discovery."""
        # Simple filtering to ensure it's a Valetudo device
        # Discovery info for MQTT contains 'topic', 'payload', 'qos', 'retain'
        # We need to parse the payload if it's JSON
        try:
            import json

            payload = json.loads(discovery_info.payload)
            device = payload.get("device", {})
            manufacturer = device.get("manufacturer", "")

            if manufacturer != "Valetudo":
                return self.async_abort(reason="not_valetudo")

            # Check if we already have an augmentations entry
            for entry in self._async_current_entries():
                if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_AUGMENTATIONS:
                    return self.async_abort(reason="augmentations_instance_exists")

            await self.async_set_unique_id(ENTRY_TYPE_AUGMENTATIONS)
            self._abort_if_unique_id_configured()
            self.context["title_placeholders"] = {
                "name": device.get("name") or "Valetudo Device"
            }

            # We can now offer to set up the augmentations
            return await self.async_step_confirm_discovery()

        except Exception:  # noqa: BLE001
            return self.async_abort(reason="invalid_discovery_info")

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Handle Zeroconf discovery for _valetudo._tcp.local."""
        for entry in self._async_current_entries():
            if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_AUGMENTATIONS:
                return self.async_abort(reason="augmentations_instance_exists")

        await self.async_set_unique_id(ENTRY_TYPE_AUGMENTATIONS)
        self._abort_if_unique_id_configured()
        host_label = (
            discovery_info.hostname or discovery_info.name or "Valetudo"
        ).rstrip(".")
        self.context["title_placeholders"] = {"name": host_label}
        return await self.async_step_confirm_discovery()

    async def async_step_confirm_discovery(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm discovery."""
        if user_input is not None:
            return self.async_create_entry(
                title="Valetudo Augmentations (Discovered)",
                data={CONF_ENTRY_TYPE: ENTRY_TYPE_AUGMENTATIONS},
            )

        return self.async_show_form(
            step_id="confirm_discovery",
            description_placeholders={"name": "Valetudo Device"},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return options flow for opt-in virtual consumable tracking."""
        return ValetudoOptionsFlow(config_entry)


class ValetudoOptionsFlow(OptionsFlow):
    """Opt-in Options Flow configuring virtual water tank, dustbag, and mop pad tracking."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_AUGMENTATIONS:
            return self.async_abort(reason="no_options_for_icons")

        if user_input is not None:
            preset_key = str(user_input.get(CONF_MODEL_PRESET) or DEFAULT_MODEL_PRESET)
            prev_preset = str(
                self._entry.options.get(CONF_MODEL_PRESET) or DEFAULT_MODEL_PRESET
            )
            # Auto-apply community defaults when switching model preset
            if (
                preset_key != prev_preset
                and preset_key in CONSUMABLE_PRESETS
                and preset_key != "custom"
            ):
                preset_vals = CONSUMABLE_PRESETS[preset_key]
                user_input = {**user_input, **preset_vals}
            return self.async_create_entry(title="", data=user_input)

        opts = dict(self._entry.options)
        preset_key = str(opts.get(CONF_MODEL_PRESET) or DEFAULT_MODEL_PRESET)
        base = CONSUMABLE_PRESETS.get(
            preset_key, CONSUMABLE_PRESETS[DEFAULT_MODEL_PRESET]
        )

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_ENABLE_CONSUMABLES,
                    default=bool(
                        opts.get(CONF_ENABLE_CONSUMABLES, DEFAULT_ENABLE_CONSUMABLES)
                    ),
                ): bool,
                vol.Optional(
                    CONF_MODEL_PRESET,
                    default=preset_key,
                ): vol.In(list(CONSUMABLE_PRESETS.keys())),
                vol.Optional(
                    CONF_WATER_TANK_ML,
                    default=float(
                        opts.get(CONF_WATER_TANK_ML, base["water_tank_capacity_ml"])
                    ),
                ): vol.All(vol.Coerce(float), vol.Range(min=50, max=2000)),
                vol.Optional(
                    CONF_WATER_RATE_LOW,
                    default=float(
                        opts.get(CONF_WATER_RATE_LOW, base["water_ml_per_m2_low"])
                    ),
                ): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=20)),
                vol.Optional(
                    CONF_WATER_RATE_MEDIUM,
                    default=float(
                        opts.get(CONF_WATER_RATE_MEDIUM, base["water_ml_per_m2_medium"])
                    ),
                ): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=20)),
                vol.Optional(
                    CONF_WATER_RATE_HIGH,
                    default=float(
                        opts.get(CONF_WATER_RATE_HIGH, base["water_ml_per_m2_high"])
                    ),
                ): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=25)),
                vol.Optional(
                    CONF_DUSTBAG_CAPACITY_M2,
                    default=float(
                        opts.get(CONF_DUSTBAG_CAPACITY_M2, base["dustbag_capacity_m2"])
                    ),
                ): vol.All(vol.Coerce(float), vol.Range(min=50, max=5000)),
                vol.Optional(
                    CONF_DUSTBAG_HAS_DOCK,
                    default=bool(
                        opts.get(CONF_DUSTBAG_HAS_DOCK, base["has_auto_empty_dock"])
                    ),
                ): bool,
                vol.Optional(
                    CONF_MOP_PAD_INTERVAL_M2,
                    default=float(
                        opts.get(CONF_MOP_PAD_INTERVAL_M2, base["mop_pad_interval_m2"])
                    ),
                ): vol.All(vol.Coerce(float), vol.Range(min=20, max=1000)),
                vol.Optional(
                    CONF_WATER_LOW_PCT,
                    default=int(opts.get(CONF_WATER_LOW_PCT, DEFAULT_WATER_LOW_PCT)),
                ): vol.All(vol.Coerce(int), vol.Range(min=5, max=60)),
                vol.Optional(
                    CONF_DUSTBAG_HIGH_PCT,
                    default=int(
                        opts.get(CONF_DUSTBAG_HIGH_PCT, DEFAULT_DUSTBAG_HIGH_PCT)
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=40, max=100)),
                vol.Optional(
                    CONF_AUTO_RESET_WATER,
                    default=bool(
                        opts.get(CONF_AUTO_RESET_WATER, DEFAULT_AUTO_RESET_WATER)
                    ),
                ): bool,
                vol.Optional(
                    CONF_WATER_DETACH_SECONDS,
                    default=int(
                        opts.get(
                            CONF_WATER_DETACH_SECONDS, DEFAULT_WATER_DETACH_SECONDS
                        )
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=3, max=300)),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
