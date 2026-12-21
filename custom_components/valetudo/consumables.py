"""Opt-in virtual water tank, dustbin/auto-empty bag, and mop pad tracker for Valetudo robots."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.vacuum import VacuumActivity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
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


class ValetudoConsumableTracker:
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

    def add_listener(self, cb: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(cb)

        def _unsub() -> None:
            if cb in self._listeners:
                self._listeners.remove(cb)

        return _unsub

    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()
        self._on_change()

    def start(self) -> None:
        watched = self.info.watched_entity_ids()
        if not watched:
            return
        self._unsub_state = async_track_state_change_event(
            self.hass, watched, self._handle_state_event
        )
        # Initialize baseline area so we never subtract pre-existing area on startup
        area_val = self._read_area_m2()
        if area_val is not None:
            self.state.last_area_m2 = area_val

    def stop(self) -> None:
        if self._unsub_state is not None:
            self._unsub_state()
            self._unsub_state = None
        self._listeners.clear()

    def _get_state_str(self, entity_id: str | None) -> str | None:
        if not entity_id:
            return None
        st = self.hass.states.get(entity_id)
        if st is None:
            return None
        val = str(st.state).strip()
        return None if val.lower() in _NOISY_STATES else val

    def _read_area_m2(self) -> float | None:
        if not self.info.area_entity_id:
            return None
        st = self.hass.states.get(self.info.area_entity_id)
        if st is None or str(st.state).strip().lower() in _NOISY_STATES:
            return None
        try:
            raw = float(st.state)
        except TypeError, ValueError:
            return None
        unit = st.attributes.get("unit_of_measurement") if st.attributes else None
        return max(0.0, area_to_m2(raw, str(unit) if unit else None))

    def _read_time_s(self) -> float:
        raw = self._get_state_str(self.info.time_entity_id)
        if raw is None:
            return 0.0
        try:
            return max(0.0, float(raw))
        except ValueError:
            return 0.0

    def _is_mopping_active(self) -> bool:
        mode = self._get_state_str(self.info.mode_select_entity_id)
        if mode is not None and mode.lower() not in _MOP_MODES:
            return False
        if self.info.water_tank_attach_entity_id:
            attach = self._get_state_str(self.info.water_tank_attach_entity_id)
            if attach is not None and attach.lower() == "off":
                return False
        if self.info.mop_attach_entity_id:
            mop_att = self._get_state_str(self.info.mop_attach_entity_id)
            if mop_att is not None and mop_att.lower() == "off":
                return False
        return True

    def _is_vacuuming_active(self) -> bool:
        mode = self._get_state_str(self.info.mode_select_entity_id)
        if mode is not None and mode.lower() not in _VACUUM_MODES:
            return False
        return True

    @callback
    def _handle_state_event(self, event: Event) -> None:
        eid = event.data.get("entity_id")
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        if not new_state:
            return
        old_val = str(old_state.state).lower() if old_state else ""
        new_val = str(new_state.state).lower()

        if eid == self.info.area_entity_id:
            self.process_area_update(
                new_state.state,
                (new_state.attributes or {}).get("unit_of_measurement"),
                old_raw_value=old_state.state if old_state else None,
            )
        elif eid == self.info.time_entity_id:
            t_val = self._read_time_s()
            if t_val > self.state.run_peak_time_s:
                self.state.run_peak_time_s = t_val
        elif eid == self.info.water_select_entity_id:
            # Immediately recalculate estimated_water_range_m2 when user changes Low/Med/High
            self._notify()
        elif eid in (self.info.mode_select_entity_id, self.info.fan_select_entity_id):
            self._notify()
        elif eid == self.info.water_tank_attach_entity_id:
            self.process_tank_attachment(old_val, new_val)
        elif eid == self.info.dock_status_entity_id:
            if new_val == "emptying" and old_val != "emptying":
                self.state.auto_empty_events += 1
                self._notify()
        elif eid == self.info.vacuum_entity_id:
            self.process_vacuum_state(old_val, new_val)

    def _is_robot_in_run(self) -> bool:
        """Return True if robot is actively cleaning, paused, or returning."""
        vac_state = self._get_state_str(self.info.vacuum_entity_id)
        if vac_state is None:
            return self.state.run_active
        return vac_state.lower() in {
            VacuumActivity.CLEANING,
            VacuumActivity.PAUSED,
            VacuumActivity.RETURNING,
            "cleaning",
            "paused",
            "returning",
        }

    def process_area_update(
        self,
        raw_value: Any,
        unit: str | None,
        *,
        old_raw_value: Any = None,
        now: datetime | None = None,
    ) -> None:
        """Apply incremental cleaned area delta to water, dustbag, and mop pad counters."""
        if str(raw_value).strip().lower() in _NOISY_STATES:
            return
        try:
            current_m2 = max(0.0, area_to_m2(float(raw_value), unit))
        except TypeError, ValueError:
            return

        # Guard against double-deducting an already-finished run when HA boots or robot returns from unavailable while docked
        old_was_noisy = (
            old_raw_value is not None
            and str(old_raw_value).strip().lower() in _NOISY_STATES
        )
        if old_was_noisy and not self._is_robot_in_run():
            self.state.last_area_m2 = current_m2
            return

        # Counter reset (new cleaning run started)
        if current_m2 < self.state.last_area_m2:
            self.state.last_area_m2 = current_m2
            return

        delta_m2 = current_m2 - self.state.last_area_m2
        self.state.last_area_m2 = current_m2
        if delta_m2 <= 0.001:
            return

        if current_m2 > self.state.run_peak_area_m2:
            self.state.run_peak_area_m2 = current_m2

        ts = now or datetime.now(UTC)
        day_key = ts.strftime("%Y-%m-%d")
        self.state.daily_area_history[day_key] = round(
            self.state.daily_area_history.get(day_key, 0.0) + delta_m2, 2
        )

        changed = False
        if self._is_mopping_active():
            water_level = self._get_state_str(self.info.water_select_entity_id)
            used_ml = delta_m2 * water_rate_for_level(water_level, self.cfg)
            self.state.water_remaining_ml = max(
                0.0, self.state.water_remaining_ml - used_ml
            )
            self.state.mop_m2 += delta_m2
            changed = True

        if self._is_vacuuming_active():
            fan_level = self._get_state_str(self.info.fan_select_entity_id)
            self.state.dustbag_raw_m2 += delta_m2
            self.state.dustbag_used_m2 += delta_m2 * dust_multiplier_for_fan(fan_level)
            changed = True

        if changed:
            self._notify()

    def process_tank_attachment(
        self, old_val: str, new_val: str, *, now: datetime | None = None
    ) -> None:
        """Auto-reset water tank only when detached >= detach_seconds and reattached.

        Resilient to temporary unavailable/unknown blips while detached or reattaching.
        """
        if not self.cfg["auto_reset_water"]:
            return
        ts = now or datetime.now(UTC)
        if new_val == "off":
            if self.state.tank_detached_at is None:
                self.state.tank_detached_at = ts.isoformat()
            return
        if new_val == "on" and self.state.tank_detached_at:
            try:
                detached_dt = datetime.fromisoformat(self.state.tank_detached_at)
                elapsed = (ts - detached_dt).total_seconds()
            except ValueError:
                elapsed = 0.0
            self.state.tank_detached_at = None
            if elapsed >= float(self.cfg["water_detach_seconds"]):
                self.reset("water_tank", now=ts)

    def process_vacuum_state(
        self, old_val: str, new_val: str, *, now: datetime | None = None
    ) -> None:
        """Track completed runs and update last_cleaned_at + runs_since_bag_reset."""
        if new_val in (VacuumActivity.CLEANING, "cleaning"):
            if not self.state.run_active:
                self.state.run_active = True
                self.state.run_peak_area_m2 = 0.0
                self.state.run_peak_time_s = 0.0
            return
        if new_val in (VacuumActivity.DOCKED, "docked") and self.state.run_active:
            self.state.run_active = False
            ts = now or datetime.now(UTC)
            peak_area = max(self.state.run_peak_area_m2, self._read_area_m2() or 0.0)
            peak_time = max(self.state.run_peak_time_s, self._read_time_s())
            if peak_area >= _MIN_RUN_AREA_M2 or peak_time >= _MIN_RUN_DURATION_S:
                self.state.last_cleaned_at = ts.isoformat()
                if self._is_vacuuming_active():
                    self.state.runs_since_bag_reset += 1
            self.state.run_peak_area_m2 = 0.0
            self.state.run_peak_time_s = 0.0
            self._notify()

    def reset(self, consumable: str, *, now: datetime | None = None) -> None:
        """Reset water_tank, dustbag, mop_pad, or all consumables."""
        ts_iso = (now or datetime.now(UTC)).isoformat()
        target = consumable.strip().lower()
        if target in ("water_tank", "water", "all"):
            self.state.water_remaining_ml = float(self.cfg["water_tank_ml"])
            self.state.last_refill_at = ts_iso
        if target in ("dustbag", "dustbin", "bag", "all"):
            self.state.dustbag_used_m2 = 0.0
            self.state.dustbag_raw_m2 = 0.0
            self.state.runs_since_bag_reset = 0
            self.state.auto_empty_events = 0
            self.state.last_emptied_at = ts_iso
        if target in ("mop_pad", "mop", "all"):
            self.state.mop_m2 = 0.0
            self.state.last_mop_washed_at = ts_iso
        self._notify()

    def calibrate_water_pct(self, pct: float) -> None:
        """Manually calibrate remaining water percentage (0–100)."""
        clamped = max(0.0, min(100.0, float(pct)))
        self.state.water_remaining_ml = float(self.cfg["water_tank_ml"]) * (
            clamped / 100.0
        )
        self._notify()

    # ---- Derived metrics ----
    def water_remaining_pct(self) -> float:
        cap = max(1.0, float(self.cfg["water_tank_ml"]))
        return round(
            max(0.0, min(100.0, (self.state.water_remaining_ml / cap) * 100.0)), 1
        )

    def water_level_label(self) -> str:
        return self._get_state_str(self.info.water_select_entity_id) or "medium"

    def estimated_water_range_m2(self) -> float:
        rate = max(0.1, water_rate_for_level(self.water_level_label(), self.cfg))
        return round(self.state.water_remaining_ml / rate, 1)

    def dustbag_fill_pct(self) -> float:
        cap = max(1.0, float(self.cfg["dustbag_capacity_m2"]))
        return round(
            max(0.0, min(100.0, (self.state.dustbag_used_m2 / cap) * 100.0)), 1
        )

    def estimated_bag_days_left(self) -> int | None:
        history = self.state.daily_area_history
        if not history:
            return None
        total_m2 = sum(history.values())
        days = max(1, len(history))
        avg_per_day = total_m2 / days
        if avg_per_day <= 0.1:
            return None
        remaining_m2 = max(
            0.0, float(self.cfg["dustbag_capacity_m2"]) - self.state.dustbag_used_m2
        )
        return int(round(remaining_m2 / avg_per_day))

    def mop_pad_remaining_pct(self) -> float:
        interval = max(1.0, float(self.cfg["mop_pad_interval_m2"]))
        rem = max(0.0, interval - self.state.mop_m2)
        return round(min(100.0, (rem / interval) * 100.0), 1)

    def is_water_low(self) -> bool:
        return self.water_remaining_pct() <= float(self.cfg["water_low_pct"])

    def is_dustbag_full(self) -> bool:
        return self.dustbag_fill_pct() >= float(self.cfg["dustbag_high_pct"])

    def is_mop_pad_due(self) -> bool:
        return self.state.mop_m2 >= float(self.cfg["mop_pad_interval_m2"])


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
