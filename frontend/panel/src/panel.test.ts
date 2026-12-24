import { describe, expect, it } from "vitest";
import { resolveInitialPanelRoute, type HaRepoMeta } from "@faserf/ha-ui";
import { buildValetudoSnapshot } from "./views/custom-view";

const mockMeta = {
  domain: "valetudo",
  name: "Valetudo",
  version: "2026.8.0-dev0",
  githubRepo: "FaserF/hass-valetudo",
} as HaRepoMeta;

describe("hass-valetudo", () => {
  it("resolves initial panel route", () => {
    expect(resolveInitialPanelRoute({ startTab: "overview" }, "")).toEqual({
      tab: "overview",
      sysTab: "config",
    });
  });

  it("extracts valetudo snapshot from hass states", () => {
    const snapshot = buildValetudoSnapshot(
      {
        states: {
          "vacuum.valetudo_robot": {
            entity_id: "vacuum.valetudo_robot",
            state: "docked",
            attributes: { friendly_name: "Valetudo Robot", battery_level: 94 },
          },
          "binary_sensor.valetudo_water_alert": {
            entity_id: "binary_sensor.valetudo_water_alert",
            state: "on",
            attributes: { friendly_name: "Water Alert" },
          },
          "sensor.valetudo_wifi": {
            entity_id: "sensor.valetudo_wifi",
            state: "-48",
            attributes: { friendly_name: "Wi-Fi Signal" },
          },
        },
      },
      mockMeta,
    );
    expect(snapshot).not.toBeNull();
    expect(snapshot?.onlineCount).toBe(3);
    expect(snapshot?.vacuumState).toBe("docked");
    expect(snapshot?.batteryLevel).toBe(94);
    expect(snapshot?.activeAlerts).toBe(1);
  });

  it("returns null when no matching entities exist", () => {
    expect(buildValetudoSnapshot({ states: {} }, mockMeta)).toBeNull();
  });
});
