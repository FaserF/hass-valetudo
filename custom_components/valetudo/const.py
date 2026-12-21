from __future__ import annotations

from typing import Any

DOMAIN = "valetudo"
CONF_ENTRY_TYPE = "entry_type"
ENTRY_TYPE_ICONS = "icons"
ENTRY_TYPE_AUGMENTATIONS = "augmentations"

PLATFORMS = ["sensor", "binary_sensor", "button", "update", "select", "number", "switch"]

VALETUDO_RELEASES_URL = "https://github.com/Hypfer/Valetudo/releases"
VALETUDO_LATEST_RELEASE_API = (
    "https://api.github.com/repos/Hypfer/Valetudo/releases/latest"
)

# Opt-in virtual consumable tracking options (Options Flow)
CONF_ENABLE_CONSUMABLES = "enable_consumable_tracking"
CONF_MODEL_PRESET = "model_preset"
CONF_WATER_TANK_ML = "water_tank_capacity_ml"
CONF_WATER_RATE_LOW = "water_ml_per_m2_low"
CONF_WATER_RATE_MEDIUM = "water_ml_per_m2_medium"
CONF_WATER_RATE_HIGH = "water_ml_per_m2_high"
CONF_DUSTBAG_CAPACITY_M2 = "dustbag_capacity_m2"
CONF_DUSTBAG_HAS_DOCK = "has_auto_empty_dock"
CONF_MOP_PAD_INTERVAL_M2 = "mop_pad_interval_m2"
CONF_WATER_LOW_PCT = "water_low_threshold_pct"
CONF_DUSTBAG_HIGH_PCT = "dustbag_high_threshold_pct"
CONF_AUTO_RESET_WATER = "auto_reset_water_on_refill"
CONF_WATER_DETACH_SECONDS = "water_detach_reset_seconds"

DEFAULT_ENABLE_CONSUMABLES = False
DEFAULT_MODEL_PRESET = "dreame_z10_pro"
DEFAULT_WATER_LOW_PCT = 20
DEFAULT_DUSTBAG_HIGH_PCT = 85
DEFAULT_AUTO_RESET_WATER = True
DEFAULT_WATER_DETACH_SECONDS = 15

# Community-calibrated defaults (specs + r/Dreame_Tech & r/RobotVacuums feedback)
CONSUMABLE_PRESETS: dict[str, dict[str, Any]] = {
    "dreame_z10_pro": {
        "water_tank_capacity_ml": 150.0,
        "water_ml_per_m2_low": 2.5,      # ~60 m² per 150 ml fill
        "water_ml_per_m2_medium": 3.6,   # ~42 m² per 150 ml fill
        "water_ml_per_m2_high": 5.4,     # ~28 m² per 150 ml fill
        "dustbag_capacity_m2": 900.0,    # 4.0 L auto-empty bag (~20 x 45 m² cleans, 45-65 d)
        "has_auto_empty_dock": True,
        "mop_pad_interval_m2": 90.0,     # ~2 cleans before wash
    },
    "dreame_d9_l10": {
        "water_tank_capacity_ml": 270.0,
        "water_ml_per_m2_low": 2.5,      # ~108 m² per fill
        "water_ml_per_m2_medium": 3.6,   # ~75 m² per fill
        "water_ml_per_m2_high": 5.4,     # ~50 m² per fill
        "dustbag_capacity_m2": 350.0,    # 570 ml onboard bin (~7-8 cleans)
        "has_auto_empty_dock": False,
        "mop_pad_interval_m2": 90.0,
    },
    "roborock_s7": {
        "water_tank_capacity_ml": 300.0,
        "water_ml_per_m2_low": 2.2,      # ~136 m² per fill
        "water_ml_per_m2_medium": 3.2,   # ~94 m² per fill
        "water_ml_per_m2_high": 4.8,     # ~63 m² per fill
        "dustbag_capacity_m2": 300.0,    # 470 ml onboard bin (override to 900 with dock)
        "has_auto_empty_dock": False,
        "mop_pad_interval_m2": 90.0,
    },
    "roborock_s8": {
        "water_tank_capacity_ml": 300.0,
        "water_ml_per_m2_low": 2.2,
        "water_ml_per_m2_medium": 3.2,
        "water_ml_per_m2_high": 4.8,
        "dustbag_capacity_m2": 850.0,    # 2.5 L dock bag
        "has_auto_empty_dock": True,
        "mop_pad_interval_m2": 90.0,
    },
    "custom": {
        "water_tank_capacity_ml": 200.0,
        "water_ml_per_m2_low": 2.5,
        "water_ml_per_m2_medium": 3.5,
        "water_ml_per_m2_high": 5.0,
        "dustbag_capacity_m2": 500.0,
        "has_auto_empty_dock": False,
        "mop_pad_interval_m2": 90.0,
    },
}

# Suction multiplier applied to vacuumed m² for dustbin/bag fill accuracy
FAN_DUST_MULTIPLIERS: dict[str, float] = {
    "min": 0.85,
    "low": 0.85,
    "quiet": 0.85,
    "medium": 1.0,
    "standard": 1.0,
    "balanced": 1.0,
    "high": 1.15,
    "strong": 1.15,
    "turbo": 1.30,
    "max": 1.35,
}

# Water level multiplier fallback when robot reports non-standard label
WATER_LEVEL_KEYS: tuple[str, ...] = ("low", "medium", "high")

CONSUMABLE_STORE_VERSION = 1
CONSUMABLE_STORE_KEY = "valetudo_consumables"
DATA_CONSUMABLE_MANAGER = "consumable_manager"
