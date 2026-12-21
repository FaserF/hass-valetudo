"""Unit tests for opt-in Valetudo virtual consumable tracking."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from custom_components.valetudo.const import (
    CONF_ENABLE_CONSUMABLES,
    CONF_MODEL_PRESET,
)
from custom_components.valetudo.consumables import (
    DeviceConsumableState,
    DeviceEntities,
    ValetudoConsumableTracker,
    area_to_m2,
    dust_multiplier_for_fan,
    resolve_consumable_config,
)


def _make_hass(states: dict[str, tuple[str, dict | None]]) -> MagicMock:
    hass = MagicMock()

    def _get(entity_id: str):
        item = states.get(entity_id)
        if item is None:
            return None
        return SimpleNamespace(
            entity_id=entity_id, state=item[0], attributes=item[1] or {}
        )

    hass.states.get.side_effect = _get
    return hass


def test_area_unit_conversion() -> None:
    assert area_to_m2(450_000, "cm²") == 45.0
    assert area_to_m2(10_000_000, "mm²") == 10.0
    assert round(area_to_m2(100, "ft²"), 2) == 9.29
    assert area_to_m2(32.5, "m²") == 32.5


def test_water_and_dustbag_tracking_by_level_and_mode() -> None:
    cfg = resolve_consumable_config(
        {CONF_ENABLE_CONSUMABLES: True, CONF_MODEL_PRESET: "dreame_z10_pro"}
    )
    states = {
        "select.james_water": ("high", None),
        "select.james_mode": ("vacuum_and_mop", None),
        "select.james_fan": ("turbo", None),
        "binary_sensor.james_water_tank_attachment": ("on", None),
        "binary_sensor.james_mop_attachment": ("on", None),
    }
    hass = _make_hass(states)
    info = DeviceEntities(
        device_id="dev1",
        device_name="James",
        vacuum_entity_id="vacuum.james",
        area_entity_id="sensor.james_area",
        water_select_entity_id="select.james_water",
        mode_select_entity_id="select.james_mode",
        fan_select_entity_id="select.james_fan",
        water_tank_attach_entity_id="binary_sensor.james_water_tank_attachment",
        mop_attach_entity_id="binary_sensor.james_mop_attachment",
    )
    state = DeviceConsumableState(water_remaining_ml=cfg["water_tank_ml"])
    changed = []
    tracker = ValetudoConsumableTracker(hass, info, cfg, state, lambda: changed.append(1))

    t0 = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
    # 10 m² (100_000 cm²) on high water (5.4 ml/m²) & turbo fan (1.30x)
    tracker.process_area_update(100_000, "cm²", now=t0)
    assert round(state.water_remaining_ml, 1) == 96.0  # 150 - 54
    assert round(tracker.water_remaining_pct(), 1) == 64.0
    assert round(state.mop_m2, 1) == 10.0
    assert round(state.dustbag_raw_m2, 1) == 10.0
    assert round(state.dustbag_used_m2, 1) == round(10.0 * dust_multiplier_for_fan("turbo"), 1)
    assert changed

    # Counter reset (new run starts at 0) must not produce negative delta
    tracker.process_area_update(0, "cm²", now=t0 + timedelta(minutes=1))
    assert round(state.water_remaining_ml, 1) == 96.0

    # Switch to vacuum-only: water & mop must stay unchanged, dustbag increases
    states["select.james_mode"] = ("vacuum", None)
    tracker.process_area_update(100_000, "cm²", now=t0 + timedelta(minutes=5))
    assert round(state.water_remaining_ml, 1) == 96.0
    assert round(state.mop_m2, 1) == 10.0
    assert round(state.dustbag_raw_m2, 1) == 20.0


def test_water_auto_reset_debounce_and_thresholds() -> None:
    cfg = resolve_consumable_config(
        {CONF_ENABLE_CONSUMABLES: True, CONF_MODEL_PRESET: "dreame_z10_pro"}
    )
    hass = _make_hass({})
    info = DeviceEntities(
        device_id="dev1",
        device_name="James",
        vacuum_entity_id="vacuum.james",
        water_tank_attach_entity_id="binary_sensor.james_water_tank_attachment",
    )
    state = DeviceConsumableState(water_remaining_ml=20.0, dustbag_used_m2=800.0, mop_m2=95.0)
    tracker = ValetudoConsumableTracker(hass, info, cfg, state, lambda: None)

    assert tracker.is_water_low() is True
    assert tracker.is_dustbag_full() is True
    assert tracker.is_mop_pad_due() is True

    t0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    # Brief 5s bump must NOT reset water
    tracker.process_tank_attachment("on", "off", now=t0)
    tracker.process_tank_attachment("off", "on", now=t0 + timedelta(seconds=5))
    assert state.water_remaining_ml == 20.0

    # Full >= 15s removal & reattach MUST reset water to 150 ml
    tracker.process_tank_attachment("on", "off", now=t0 + timedelta(seconds=30))
    tracker.process_tank_attachment("off", "on", now=t0 + timedelta(seconds=50))
    assert state.water_remaining_ml == 150.0
    assert state.last_refill_at is not None


def test_last_cleaned_at_and_run_counter() -> None:
    cfg = resolve_consumable_config(
        {CONF_ENABLE_CONSUMABLES: True, CONF_MODEL_PRESET: "dreame_z10_pro"}
    )
    hass = _make_hass({"sensor.james_area": ("250000", {"unit_of_measurement": "cm²"})})
    info = DeviceEntities(
        device_id="dev1",
        device_name="James",
        vacuum_entity_id="vacuum.james",
        area_entity_id="sensor.james_area",
    )
    state = DeviceConsumableState(water_remaining_ml=150.0)
    tracker = ValetudoConsumableTracker(hass, info, cfg, state, lambda: None)

    t0 = datetime(2026, 12, 21, 14, 0, tzinfo=UTC)
    tracker.process_vacuum_state("docked", "cleaning", now=t0)
    tracker.process_area_update(250_000, "cm²", now=t0 + timedelta(minutes=10))
    tracker.process_vacuum_state("returning", "docked", now=t0 + timedelta(minutes=25))
    assert state.last_cleaned_at is not None
    assert state.runs_since_bag_reset == 1


def test_opt_in_disabled_by_default() -> None:
    cfg = resolve_consumable_config({})
    assert cfg["enabled"] is False
