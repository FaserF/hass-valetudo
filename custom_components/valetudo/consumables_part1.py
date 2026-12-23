# mypy: ignore-errors
"""Extracted methods (part 1) for ValetudoConsumableTracker."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.vacuum import VacuumActivity
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, callback
from homeassistant.helpers.event import async_track_state_change_event

_LOGGER = logging.getLogger(__name__)
_NOISY_STATES = {STATE_UNAVAILABLE, STATE_UNKNOWN, "", "none"}
_MIN_RUN_AREA_M2 = 5.0
_MIN_RUN_DURATION_S = 180.0
_VACUUM_MODES = {"vacuum", "vacuum_and_mop", "vacuum_then_mop"}
_MOP_MODES = {"mop", "vacuum_and_mop", "vacuum_then_mop"}

from .consumables import area_to_m2, dust_multiplier_for_fan, water_rate_for_level  # noqa: E402


class _ValetudoConsumableTrackerPart1Mixin:
    """Mixin part 1 for ValetudoConsumableTracker."""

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
        except (TypeError, ValueError):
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
        except (TypeError, ValueError):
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
