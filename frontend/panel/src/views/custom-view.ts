import { html, type TemplateResult } from "lit";
import {
  fmtNumber,
  fmtPercent,
  fmtValue,
  renderAsyncView,
  renderStandardPanel,
  type HaRepoMeta,
  type OverviewHassApi,
  type StandardPanelDiagnosticItem,
  type StandardPanelHealthItem,
  type StandardPanelKpi,
  type StandardPanelOptions,
} from "@faserf/ha-ui";

export interface CustomViewOptions {
  activeSection?: NonNullable<StandardPanelOptions["activeSection"]>;
  onSectionChange?: (section: NonNullable<StandardPanelOptions["activeSection"]>) => void;
  onRefresh?: () => void;
  onOpenConfig?: () => void;
}

export interface ValetudoSnapshot {
  totalEntities: number;
  onlineCount: number;
  unavailableCount: number;
  activeAlerts: number;
  batteryLevel: number | null;
  vacuumState: string;
  health: StandardPanelHealthItem[];
  diagnostics: StandardPanelDiagnosticItem[];
}

function parseNumericState(value: string | undefined): number | null {
  if (value === undefined || value === "unknown" || value === "unavailable") {
    return null;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

export function buildValetudoSnapshot(
  hass: OverviewHassApi | undefined,
  meta: HaRepoMeta,
): ValetudoSnapshot | null {
  const states = hass?.states;
  if (!states) {
    return null;
  }
  const entries = Object.entries(states).filter(
    ([entityId]) =>
      entityId.includes("valetudo") || entityId.startsWith("vacuum."),
  );
  if (entries.length === 0) {
    return null;
  }

  let onlineCount = 0;
  let unavailableCount = 0;
  let activeAlerts = 0;
  let batteryLevel: number | null = null;
  let vacuumState = "Idle";
  const health: StandardPanelHealthItem[] = [];

  for (const [entityId, entity] of entries) {
    const rawState = entity.state;
    const isUnavail = rawState === "unavailable" || rawState === "unknown";
    if (isUnavail) {
      unavailableCount += 1;
    } else {
      onlineCount += 1;
    }
    const label = String(entity.attributes?.friendly_name ?? entityId);
    if (entityId.startsWith("vacuum.")) {
      vacuumState = rawState;
      const attrBat = entity.attributes?.battery_level;
      if (typeof attrBat === "number" && Number.isFinite(attrBat)) {
        batteryLevel = attrBat;
      }
    } else if (entityId.includes("battery")) {
      const parsed = parseNumericState(rawState);
      if (parsed !== null) {
        batteryLevel = parsed;
      }
    } else if (
      entityId.startsWith("binary_sensor.") &&
      (entityId.includes("alert") || entityId.includes("error")) &&
      rawState === "on"
    ) {
      activeAlerts += 1;
    }

    health.push({
      id: entityId,
      label,
      status: isUnavail ? "warn" : rawState === "on" && entityId.includes("alert") ? "err" : "ok",
      detail: `${entityId}: ${fmtValue(rawState)}`,
      updatedAt: entity.last_updated ?? entity.last_changed ?? null,
    });
  }

  const diagnostics: StandardPanelDiagnosticItem[] = [
    { label: "Domain", value: meta.domain },
    { label: "Version", value: meta.version },
    { label: "Tracked Entities", value: entries.length },
    { label: "Online Entities", value: onlineCount },
    { label: "Vacuum State", value: vacuumState },
    { label: "Active Alerts", value: activeAlerts },
  ];

  return {
    totalEntities: entries.length,
    onlineCount,
    unavailableCount,
    activeAlerts,
    batteryLevel,
    vacuumState,
    health: health.slice(0, 12),
    diagnostics,
  };
}

export function renderCustomView(
  hass: OverviewHassApi | undefined,
  meta: HaRepoMeta,
  options: CustomViewOptions = {},
): TemplateResult {
  const snapshot = buildValetudoSnapshot(hass, meta);
  return renderAsyncView(
    {
      data: snapshot,
      emptyHeading: "No Valetudo devices yet",
      emptyDescription: "Connect a Valetudo robot via MQTT or Zeroconf to view telemetry and alerts.",
    },
    {
      onRetry: options.onRefresh,
      renderData: (data) => {
        const healthRatio =
          data.totalEntities > 0 ? data.onlineCount / data.totalEntities : 0;
        const kpis: StandardPanelKpi[] = [
          {
            id: "state",
            label: "Robot Status",
            value: fmtValue(data.vacuumState),
            sub: "Current operating mode",
            tone: "accent",
          },
          {
            id: "battery",
            label: "Battery",
            value:
              data.batteryLevel !== null
                ? fmtPercent(data.batteryLevel / 100)
                : "N/A",
            sub: "Dock & charge telemetry",
            tone: (data.batteryLevel ?? 100) < 20 ? "warn" : "ok",
          },
          {
            id: "alerts",
            label: "Active Alerts",
            value: fmtNumber(data.activeAlerts),
            sub: "Water, dust & detergent",
            tone: data.activeAlerts > 0 ? "err" : "ok",
          },
          {
            id: "entities",
            label: "Entities Online",
            value: fmtNumber(data.onlineCount),
            sub: `${fmtPercent(healthRatio)} reporting`,
            tone: data.unavailableCount === 0 ? "ok" : "warn",
          },
        ];

        return renderStandardPanel({
          title: meta.name || "Valetudo",
          subtitle: "Robot status, consumable alerts, and map diagnostics",
          version: meta.version,
          githubRepo: meta.githubRepo,
          activeSection: options.activeSection ?? "status",
          onSectionChange: options.onSectionChange,
          onRefresh: options.onRefresh,
          kpis,
          health: data.health,
          diagnostics: data.diagnostics,
          configContent: html`
            <div class="ha-std-card">
              <div class="ha-std-kpi-label">Configuration</div>
              <p class="ha-std-kpi-sub">
                Configure MQTT discovery, custom icons, and map augmentations in integration options.
              </p>
              ${options.onOpenConfig
                ? html`<button type="button" class="ha-std-refresh" @click=${options.onOpenConfig}>Open Settings</button>`
                : ""}
            </div>
          `,
          aboutContent: html`
            <p class="ha-std-kpi-sub">
              Manages Valetudo robot vacuums, consumable reset services, and map extraction workflows.
            </p>
          `,
        });
      },
    },
  ) as TemplateResult;
}
