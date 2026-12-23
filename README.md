<!-- readme:header-start -->
<!-- ha-marketplace:exclude-start -->
<p align="center">
  <img src="https://opengraph.githubassets.com/1/FaserF/hass-valetudo" alt="hass-valetudo Banner" width="100%">
</p>
<!-- ha-marketplace:exclude-end -->

# hass-valetudo

<!-- ha-marketplace:exclude-start -->
[![CI](https://github.com/FaserF/hass-valetudo/actions/workflows/ci.yml/badge.svg)](https://github.com/FaserF/hass-valetudo/actions/workflows/ci.yml)
[![Downloads (Current release)](https://img.shields.io/github/downloads/FaserF/hass-valetudo/latest/valetudo.zip?label=Downloads%20(Current%20release)&style=flat-square)](https://github.com/FaserF/hass-valetudo/releases)
[![GitHub Release](https://img.shields.io/github/v/release/FaserF/hass-valetudo?style=flat-square)](https://github.com/FaserF/hass-valetudo/releases)
[![License](https://img.shields.io/github/license/FaserF/hass-valetudo.svg?style=flat-square)](LICENSE)
[![Home Assistant Marketplace (fka HACS)](https://img.shields.io/badge/HA-Marketplace-blue.svg?style=flat-square)](https://my.home-assistant.io/redirect/marketplace_repository/?repository=FaserF/hass-valetudo&category=integration)
[![Add to Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=valetudo)
<!-- ha-marketplace:exclude-end -->

## 🧭 Quick Links

| | | | |
| :--- | :--- | :--- | :--- |
| [📖 Repository](https://github.com/FaserF/hass-valetudo) | [✨ Features](#-features) | [📦 Installation](#-installation) | [🐛 Issues](https://github.com/FaserF/hass-valetudo/issues) |
| [🏠 All HA Projects](https://fabiseitz.de/ha) | [🤝 Contributing](#-contributing) | [❤️ Support](#-support-this-project) | [📄 License](#-license) |
<!-- readme:header-end -->

<!-- readme:auto-start -->

## 🏗️ Architecture Overview

Standardized FaserF `ha-integration` repository. (`v2026.8.0-dev0`)

- **Type:** `ha-integration`
- **Repository:** `https://github.com/FaserF/hass-valetudo`
- **HA Domain:** `valetudo` (`local_push`)
- **Detected CLI Flags:** 3 option(s)

## 📋 Prerequisites

- Home Assistant `2025.1.0+`
- HACS / Home Assistant Marketplace (recommended) or manual copy

## 🚀 Quickstart

1. Install via **Home Assistant Marketplace (fka HACS)** or copy `custom_components/valetudo` into your HA `/config/custom_components/`.
2. Restart Home Assistant.
3. Go to **Settings → Devices & Services → Add Integration** and select **Valetudo**.

## ⚙️ Configuration

| Key | Scope | Type | Description |
| :--- | :--- | :--- | :--- |
| `privacy_accepted` | `config:privacy` | `string/auto` | I understand and accept this data processing |
| `sentinel_issues_opt_in` | `config:privacy` | `string/auto` | Optional: Share redacted error & diagnostic reports via HA Sentinel |
| `sentinel_analytics_opt_in` | `config:privacy` | `string/auto` | Optional: Share anonymous usage counters via HA Sentinel |
| `enable_consumable_tracking` | `options:init` | `option` | Enable virtual consumable tracking |
| `model_preset` | `options:init` | `option` | Robot model preset |
| `water_tank_capacity_ml` | `options:init` | `option` | Water tank capacity (ml) |
| `water_ml_per_m2_low` | `options:init` | `option` | Water flow rate - Low (ml/m²) |
| `water_ml_per_m2_medium` | `options:init` | `option` | Water flow rate - Medium (ml/m²) |
| `water_ml_per_m2_high` | `options:init` | `option` | Water flow rate - High (ml/m²) |
| `dustbag_capacity_m2` | `options:init` | `option` | Dustbag / dustbin capacity (weighted m²) |
| `has_auto_empty_dock` | `options:init` | `option` | Auto-empty base station dock |
| `mop_pad_interval_m2` | `options:init` | `option` | Mop pad wash interval (m²) |
| `water_low_threshold_pct` | `options:init` | `option` | Water low alert threshold (%) |
| `dustbag_high_threshold_pct` | `options:init` | `option` | Dustbag full alert threshold (%) |
| `auto_reset_water_on_refill` | `options:init` | `option` | Auto-reset water tank on detach & reattach |
| `water_detach_reset_seconds` | `options:init` | `option` | Minimum detach duration for auto-reset (s) |

## 🔌 Services & Endpoints

**Home Assistant Services:** `valetudo.calibrate_water`, `valetudo.clean_room`, `valetudo.extract_map_data`, `valetudo.reset_consumable`

## 🔗 Automatic FaserF Ecosystem Connectors

| Connector | Protocol | Integration |
| :--- | :--- | :--- |
| **Home Assistant Supervisor / Core** | `native` | Standardized `faserf-ha-templates` / `faserf-addon-sdk` lifecycle & repairs |

## 🛠️ Troubleshooting

- `cannot_connect`: Failed to connect. Please check host, network, or service availability.
- `invalid_auth`: Invalid authentication credentials.
- `invalid_url`: Invalid URL format.
- `no_results`: No matching results found. Please adjust your search.
- `privacy_required`: Please confirm the data processing notice to continue.
- `timeout`: Connection timed out. Please try again.
- `unknown`: Unexpected error occurred.

<!-- readme:auto-end -->

<!-- readme:install-start -->
<!-- ha-marketplace:exclude-start -->
## 📦 Installation

### Home Assistant Marketplace (fka HACS) (Recommended)

1. Open **Home Assistant Marketplace** (or **HACS**) in Home Assistant.
2. Search for **hass-valetudo** (or add `https://github.com/FaserF/hass-valetudo` as a custom repository).
3. Download the integration and restart Home Assistant.
4. Add the integration via **Settings → Devices & Services → Add Integration** (`valetudo`).

> 💡 **Browse all FaserF Home Assistant integrations & add-ons:** [https://fabiseitz.de/ha](https://fabiseitz.de/ha)

<!-- ha-marketplace:exclude-end -->
<!-- readme:install-end -->

<!-- readme:support-start -->
## ❤️ Support This Project

> I maintain this project in my **free time** — bug hunting, new features, and testing on real hardware. Every donation helps keep open-source projects independent and 100% free.

<div align="center">

[![GitHub Sponsors](https://img.shields.io/badge/Sponsor%20on-GitHub-%23EA4AAA?style=for-the-badge&logo=github-sponsors&logoColor=white)](https://github.com/sponsors/FaserF)&nbsp;&nbsp;
[![PayPal](https://img.shields.io/badge/Donate%20via-PayPal-%2300457C?style=for-the-badge&logo=paypal&logoColor=white)](https://paypal.me/FaserF)

</div>

More sponsorship options: [https://github.com/sponsors/FaserF](https://github.com/sponsors/FaserF)
<!-- readme:support-end -->

<!-- readme:footer-start -->
## 🤖 Autonomous Agent Commands

Interact with `faserf-hermes-agent[bot]` in issues and pull requests:

- `@faserf-hermes-agent review` — Request an on-demand automated code review.
- `@faserf-hermes-agent resolve` — Request autonomous investigation and bugfix PR generation.
- `@faserf-hermes-agent help` — Display supported commands and capabilities.

## 🤝 Contributing

Contributions, issues, and feature requests are welcome via the [issues page](https://github.com/FaserF/hass-valetudo/issues).

## 📄 License

Distributed under the [MIT License](LICENSE).
<!-- readme:footer-end -->
