from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.service_info.mqtt import MqttServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .config_flow_base import (
    BaseConfigFlow,
    BaseOptionsFlow,
    build_boolean_selector,
    build_number_selector,
    build_select_selector,
)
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


class FlowHandler(BaseConfigFlow, domain=DOMAIN):  # type: ignore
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


class ValetudoOptionsFlow(BaseOptionsFlow):
    """Opt-in Options Flow configuring virtual water tank, dustbag, and mop pad tracking."""

    _SECTION_KEYS = {"water_tank", "dustbag_mop", "thresholds"}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._entry
        if entry is None or entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_AUGMENTATIONS:
            return self.async_abort(reason="no_options_for_icons")

        if user_input is not None:
            flat = self.flatten_section_input(
                user_input, section_keys=self._SECTION_KEYS
            )
            preset_key = str(flat.get(CONF_MODEL_PRESET) or DEFAULT_MODEL_PRESET)
            prev_preset = str(
                entry.options.get(CONF_MODEL_PRESET) or DEFAULT_MODEL_PRESET
            )
            if (
                preset_key != prev_preset
                and preset_key in CONSUMABLE_PRESETS
                and preset_key != "custom"
            ):
                flat = {**flat, **CONSUMABLE_PRESETS[preset_key]}
            return self.async_save_options(flat)

        preset_key = str(self.get_option(CONF_MODEL_PRESET, DEFAULT_MODEL_PRESET))
        base = CONSUMABLE_PRESETS.get(
            preset_key, CONSUMABLE_PRESETS[DEFAULT_MODEL_PRESET]
        )

        top = {
            vol.Optional(
                CONF_ENABLE_CONSUMABLES,
                default=bool(
                    self.get_option(CONF_ENABLE_CONSUMABLES, DEFAULT_ENABLE_CONSUMABLES)
                ),
            ): build_boolean_selector(),
            vol.Optional(CONF_MODEL_PRESET, default=preset_key): build_select_selector(
                list(CONSUMABLE_PRESETS.keys())
            ),
        }
        sections = {
            "water_tank": (
                {
                    vol.Optional(
                        CONF_WATER_TANK_ML,
                        default=float(
                            self.get_option(
                                CONF_WATER_TANK_ML, base["water_tank_capacity_ml"]
                            )
                        ),
                    ): build_number_selector(50, 2000, step=10, unit="ml"),
                    vol.Optional(
                        CONF_WATER_RATE_LOW,
                        default=float(
                            self.get_option(
                                CONF_WATER_RATE_LOW, base["water_ml_per_m2_low"]
                            )
                        ),
                    ): build_number_selector(0.5, 20, step=0.5, unit="ml/m²"),
                    vol.Optional(
                        CONF_WATER_RATE_MEDIUM,
                        default=float(
                            self.get_option(
                                CONF_WATER_RATE_MEDIUM, base["water_ml_per_m2_medium"]
                            )
                        ),
                    ): build_number_selector(0.5, 20, step=0.5, unit="ml/m²"),
                    vol.Optional(
                        CONF_WATER_RATE_HIGH,
                        default=float(
                            self.get_option(
                                CONF_WATER_RATE_HIGH, base["water_ml_per_m2_high"]
                            )
                        ),
                    ): build_number_selector(0.5, 25, step=0.5, unit="ml/m²"),
                },
                True,
            ),
            "dustbag_mop": (
                {
                    vol.Optional(
                        CONF_DUSTBAG_CAPACITY_M2,
                        default=float(
                            self.get_option(
                                CONF_DUSTBAG_CAPACITY_M2, base["dustbag_capacity_m2"]
                            )
                        ),
                    ): build_number_selector(50, 5000, step=10, unit="m²"),
                    vol.Optional(
                        CONF_DUSTBAG_HAS_DOCK,
                        default=bool(
                            self.get_option(
                                CONF_DUSTBAG_HAS_DOCK, base["has_auto_empty_dock"]
                            )
                        ),
                    ): build_boolean_selector(),
                    vol.Optional(
                        CONF_MOP_PAD_INTERVAL_M2,
                        default=float(
                            self.get_option(
                                CONF_MOP_PAD_INTERVAL_M2, base["mop_pad_interval_m2"]
                            )
                        ),
                    ): build_number_selector(20, 1000, step=5, unit="m²"),
                },
                True,
            ),
            "thresholds": (
                {
                    vol.Optional(
                        CONF_WATER_LOW_PCT,
                        default=int(
                            self.get_option(CONF_WATER_LOW_PCT, DEFAULT_WATER_LOW_PCT)
                        ),
                    ): build_number_selector(5, 60, unit="%"),
                    vol.Optional(
                        CONF_DUSTBAG_HIGH_PCT,
                        default=int(
                            self.get_option(
                                CONF_DUSTBAG_HIGH_PCT, DEFAULT_DUSTBAG_HIGH_PCT
                            )
                        ),
                    ): build_number_selector(40, 100, unit="%"),
                    vol.Optional(
                        CONF_AUTO_RESET_WATER,
                        default=bool(
                            self.get_option(
                                CONF_AUTO_RESET_WATER, DEFAULT_AUTO_RESET_WATER
                            )
                        ),
                    ): build_boolean_selector(),
                    vol.Optional(
                        CONF_WATER_DETACH_SECONDS,
                        default=int(
                            self.get_option(
                                CONF_WATER_DETACH_SECONDS, DEFAULT_WATER_DETACH_SECONDS
                            )
                        ),
                    ): build_number_selector(3, 300, unit="s"),
                },
                True,
            ),
        }
        return self.async_show_form(
            step_id="init",
            data_schema=self.build_section_schema(sections, top_fields=top),
        )
