# mypy: ignore-errors
"""Opt-in virtual water tank, dustbin/auto-empty bag, and mop pad tracker for Valetudo robots."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import (
    CONF_AUTO_RESET_WATER,
    CONF_DUSTBAG_CAPACITY_M2,
    CONF_DUSTBAG_HAS_DOCK,
    CONF_DUSTBAG_HIGH_PCT,
    CONF_ENABLE_CONSUMABLES,
    CONF_MODEL_PRESET,
    CONF_MOP_PAD_INTERVAL_M2,
    CONF_WATER_DETACH_SECONDS,
    CONF_WATER_LOW_PCT,
    CONF_WATER_RATE_HIGH,
    CONF_WATER_RATE_LOW,
    CONF_WATER_RATE_MEDIUM,
    CONF_WATER_TANK_ML,
    CONSUMABLE_PRESETS,
    CONSUMABLE_STORE_KEY,
    CONSUMABLE_STORE_VERSION,
    DEFAULT_AUTO_RESET_WATER,
    DEFAULT_DUSTBAG_HIGH_PCT,
    DEFAULT_ENABLE_CONSUMABLES,
    DEFAULT_MODEL_PRESET,
    DEFAULT_WATER_DETACH_SECONDS,
    DEFAULT_WATER_LOW_PCT,
    FAN_DUST_MULTIPLIERS,
)
from .device_utils import iter_devices

_LOGGER = logging.getLogger(__name__)

_NOISY_STATES = {STATE_UNAVAILABLE, STATE_UNKNOWN, "", "none"}
_MIN_RUN_AREA_M2 = 5.0
_MIN_RUN_DURATION_S = 180.0
_VACUUM_MODES = {"vacuum", "vacuum_and_mop", "vacuum_then_mop"}
_MOP_MODES = {"mop", "vacuum_and_mop", "vacuum_then_mop"}


def area_to_m2(value: float, unit: str | None) -> float:
    """Convert a Valetudo statistics area reading to square meters (m²)."""
    norm = (unit or "m²").strip().lower().replace("2", "²")
    if norm in ("cm²", "sq cm"):
        return value / 10_000.0
    if norm in ("mm²", "sq mm"):
        return value / 1_000_000.0
    if norm in ("ft²", "sq ft", "sqft"):
        return value * 0.092903
    return value


def resolve_consumable_config(options: dict[str, Any]) -> dict[str, Any]:
    """Merge selected model preset with explicit user overrides from Options Flow."""
    preset_key = str(options.get(CONF_MODEL_PRESET) or DEFAULT_MODEL_PRESET)
    base = dict(
        CONSUMABLE_PRESETS.get(preset_key, CONSUMABLE_PRESETS[DEFAULT_MODEL_PRESET])
    )
    return {
        "enabled": bool(
            options.get(CONF_ENABLE_CONSUMABLES, DEFAULT_ENABLE_CONSUMABLES)
        ),
        "preset": preset_key,
        "water_tank_ml": float(
            options.get(CONF_WATER_TANK_ML, base["water_tank_capacity_ml"])
        ),
        "rate_low": float(
            options.get(CONF_WATER_RATE_LOW, base["water_ml_per_m2_low"])
        ),
        "rate_medium": float(
            options.get(CONF_WATER_RATE_MEDIUM, base["water_ml_per_m2_medium"])
        ),
        "rate_high": float(
            options.get(CONF_WATER_RATE_HIGH, base["water_ml_per_m2_high"])
        ),
        "dustbag_capacity_m2": float(
            options.get(CONF_DUSTBAG_CAPACITY_M2, base["dustbag_capacity_m2"])
        ),
        "has_auto_empty_dock": bool(
            options.get(CONF_DUSTBAG_HAS_DOCK, base["has_auto_empty_dock"])
        ),
        "mop_pad_interval_m2": float(
            options.get(CONF_MOP_PAD_INTERVAL_M2, base["mop_pad_interval_m2"])
        ),
        "water_low_pct": float(options.get(CONF_WATER_LOW_PCT, DEFAULT_WATER_LOW_PCT)),
        "dustbag_high_pct": float(
            options.get(CONF_DUSTBAG_HIGH_PCT, DEFAULT_DUSTBAG_HIGH_PCT)
        ),
        "auto_reset_water": bool(
            options.get(CONF_AUTO_RESET_WATER, DEFAULT_AUTO_RESET_WATER)
        ),
        "water_detach_seconds": int(
            options.get(CONF_WATER_DETACH_SECONDS, DEFAULT_WATER_DETACH_SECONDS)
        ),
    }


def water_rate_for_level(level: str | None, cfg: dict[str, Any]) -> float:
    """Return ml/m² consumption rate for the robot's current water flow setting."""
    norm = (level or "medium").strip().lower()
    if any(k in norm for k in ("low", "min", "gentle", "light")):
        return float(cfg["rate_low"])
    if any(k in norm for k in ("high", "max", "intense", "heavy")):
        return float(cfg["rate_high"])
    return float(cfg["rate_medium"])


def dust_multiplier_for_fan(fan_level: str | None) -> float:
    """Return dust accumulation weighting factor for the current suction level."""
    norm = (fan_level or "medium").strip().lower()
    for key, mult in FAN_DUST_MULTIPLIERS.items():
        if key in norm:
            return mult
    return 1.0


@dataclass
class DeviceEntities:
    """Auto-discovered Valetudo entities associated with a single robot device."""

    device_id: str
    device_name: str
    vacuum_entity_id: str
    area_entity_id: str | None = None
    time_entity_id: str | None = None
    water_select_entity_id: str | None = None
    mode_select_entity_id: str | None = None
    fan_select_entity_id: str | None = None
    water_tank_attach_entity_id: str | None = None
    mop_attach_entity_id: str | None = None
    dock_status_entity_id: str | None = None
    has_native_water_level: bool = False
    has_native_dustbag_level: bool = False
    has_native_mop_life: bool = False
    has_auto_empty_button: bool = False

    def watched_entity_ids(self) -> list[str]:
        """Return non-empty entity IDs to subscribe to for live tracking."""
        return [
            eid
            for eid in (
                self.vacuum_entity_id,
                self.area_entity_id,
                self.time_entity_id,
                self.water_select_entity_id,
                self.mode_select_entity_id,
                self.fan_select_entity_id,
                self.water_tank_attach_entity_id,
                self.dock_status_entity_id,
            )
            if eid
        ]


@dataclass
class DeviceConsumableState:
    """Persistent consumable state for one Valetudo robot."""

    water_remaining_ml: float
    dustbag_used_m2: float = 0.0
    dustbag_raw_m2: float = 0.0
    mop_m2: float = 0.0
    runs_since_bag_reset: int = 0
    auto_empty_events: int = 0
    last_area_m2: float = 0.0
    run_peak_area_m2: float = 0.0
    run_peak_time_s: float = 0.0
    run_active: bool = False
    last_refill_at: str | None = None
    last_emptied_at: str | None = None
    last_mop_washed_at: str | None = None
    last_cleaned_at: str | None = None
    tank_detached_at: str | None = None
    daily_area_history: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "water_remaining_ml": round(self.water_remaining_ml, 2),
            "dustbag_used_m2": round(self.dustbag_used_m2, 2),
            "dustbag_raw_m2": round(self.dustbag_raw_m2, 2),
            "mop_m2": round(self.mop_m2, 2),
            "runs_since_bag_reset": self.runs_since_bag_reset,
            "auto_empty_events": self.auto_empty_events,
            "last_area_m2": round(self.last_area_m2, 3),
            "last_refill_at": self.last_refill_at,
            "last_emptied_at": self.last_emptied_at,
            "last_mop_washed_at": self.last_mop_washed_at,
            "last_cleaned_at": self.last_cleaned_at,
            "daily_area_history": dict(sorted(self.daily_area_history.items())[-30:]),
        }

    @classmethod
    def from_dict(
        cls, raw: dict[str, Any], cfg: dict[str, Any]
    ) -> DeviceConsumableState:
        cap = float(cfg["water_tank_ml"])
        water = float(raw.get("water_remaining_ml", cap))
        return cls(
            water_remaining_ml=max(0.0, min(cap, water)),
            dustbag_used_m2=max(0.0, float(raw.get("dustbag_used_m2", 0.0))),
            dustbag_raw_m2=max(0.0, float(raw.get("dustbag_raw_m2", 0.0))),
            mop_m2=max(0.0, float(raw.get("mop_m2", 0.0))),
            runs_since_bag_reset=max(0, int(raw.get("runs_since_bag_reset", 0))),
            auto_empty_events=max(0, int(raw.get("auto_empty_events", 0))),
            last_area_m2=max(0.0, float(raw.get("last_area_m2", 0.0))),
            last_refill_at=raw.get("last_refill_at"),
            last_emptied_at=raw.get("last_emptied_at"),
            last_mop_washed_at=raw.get("last_mop_washed_at"),
            last_cleaned_at=raw.get("last_cleaned_at"),
            daily_area_history=dict(raw.get("daily_area_history") or {}),
        )


def discover_device_entities(
    hass: HomeAssistant, device_id: str
) -> DeviceEntities | None:
    """Discover Valetudo capabilities for a device and detect native consumable sensors."""
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    device = dev_reg.async_get(device_id)
    if not device or getattr(device, "manufacturer", None) != "Valetudo":
        return None

    entries = er.async_entries_for_device(ent_reg, device_id)
    vacuum_entry = next((e for e in entries if e.domain == "vacuum"), None)
    if vacuum_entry is None:
        return None

    info = DeviceEntities(
        device_id=device_id,
        device_name=str(device.name_by_user or device.name or "Valetudo Robot"),
        vacuum_entity_id=vacuum_entry.entity_id,
    )
    for entry in entries:
        eid = entry.entity_id
        low = eid.lower()
        dom = entry.domain
        # Skip entities owned by our own augmentation integration when checking native sensors
        is_virtual = entry.platform == "valetudo"
        if dom == "sensor" and not is_virtual:
            if "current_statistics_area" in low:
                info.area_entity_id = eid
            elif "current_statistics_time" in low:
                info.time_entity_id = eid
            elif "dock_status" in low:
                info.dock_status_entity_id = eid
            elif "water" in low and ("level" in low or "remaining" in low):
                info.has_native_water_level = True
            elif ("dust" in low or "bag" in low) and (
                "level" in low or "fill" in low or "remaining" in low
            ):
                info.has_native_dustbag_level = True
            elif "mop" in low and ("life" in low or "remaining" in low):
                info.has_native_mop_life = True
        elif dom == "select" and not is_virtual:
            if low.endswith("_water") or "water_level" in low:
                info.water_select_entity_id = eid
            elif low.endswith("_mode") or "operation_mode" in low:
                info.mode_select_entity_id = eid
            elif low.endswith("_fan") or "fan_speed" in low:
                info.fan_select_entity_id = eid
        elif dom == "binary_sensor" and not is_virtual:
            if "water_tank_attachment" in low:
                info.water_tank_attach_entity_id = eid
            elif "mop_attachment" in low:
                info.mop_attach_entity_id = eid
        elif dom == "button" and not is_virtual and "auto_empty" in low:
            info.has_auto_empty_button = True
    return info


from .consumables_part1 import _ValetudoConsumableTrackerPart1Mixin  # noqa: E402


class ValetudoConsumableTracker(_ValetudoConsumableTrackerPart1Mixin):
    """Tracks water, dustbin/auto-empty bag, mop pad, and last clean timestamp per robot."""

    def __init__(
        self,
        hass: HomeAssistant,
        info: DeviceEntities,
        cfg: dict[str, Any],
        state: DeviceConsumableState,
        on_change: CALLBACK_TYPE,
    ) -> None:
        self.hass = hass
        self.info = info
        self.cfg = cfg
        self.state = state
        self._on_change = on_change
        self._listeners: list[CALLBACK_TYPE] = []
        self._unsub_state: CALLBACK_TYPE | None = None

    # ---- Derived metrics ----


class ValetudoConsumableManager:
    """Manages persistent opt-in consumable trackers across all Valetudo devices."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.cfg = resolve_consumable_config(dict(entry.options))
        self._store: Store[dict[str, Any]] = Store(
            hass, CONSUMABLE_STORE_VERSION, f"{CONSUMABLE_STORE_KEY}_{entry.entry_id}"
        )
        self._raw_data: dict[str, dict[str, Any]] = {}
        self.trackers: dict[str, ValetudoConsumableTracker] = {}

    async def async_load(self) -> None:
        if not self.cfg["enabled"]:
            return
        loaded = await self._store.async_load()
        if isinstance(loaded, dict):
            self._raw_data = loaded

        dev_reg = dr.async_get(self.hass)
        for device in iter_devices(dev_reg):
            if getattr(device, "manufacturer", None) != "Valetudo":
                continue
            self.ensure_tracker(device.id)

    def ensure_tracker(self, device_id: str) -> ValetudoConsumableTracker | None:
        if not self.cfg["enabled"]:
            return None
        if device_id in self.trackers:
            return self.trackers[device_id]
        info = discover_device_entities(self.hass, device_id)
        if info is None:
            return None
        # Auto-enable dock flag when hardware exposes dock status/auto-empty button
        dev_cfg = dict(self.cfg)
        if info.has_auto_empty_button or info.dock_status_entity_id:
            dev_cfg["has_auto_empty_dock"] = True
        state = DeviceConsumableState.from_dict(
            self._raw_data.get(device_id, {}), dev_cfg
        )
        tracker = ValetudoConsumableTracker(
            self.hass, info, dev_cfg, state, self._schedule_save
        )
        tracker.start()
        self.trackers[device_id] = tracker
        return tracker

    @callback
    def _schedule_save(self) -> None:
        self._raw_data = {did: tr.state.to_dict() for did, tr in self.trackers.items()}
        self._store.async_delay_save(lambda: self._raw_data, 10.0)

    async def async_unload(self) -> None:
        if self.trackers:
            self._raw_data = {
                did: tr.state.to_dict() for did, tr in self.trackers.items()
            }
            await self._store.async_save(self._raw_data)
        for tr in self.trackers.values():
            tr.stop()
        self.trackers.clear()
