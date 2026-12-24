import { state, customElement } from "lit/decorators.js";
import repoMeta from "virtual:ha-repo-meta";
import {
  HaPanelBase,
  haStandardPanelStyles,
  type HaRepoMeta,
  type StandardPanelOptions,
} from "@faserf/ha-ui";
import { renderCustomView } from "./views/custom-view";
import { renderHomeView } from "./views/home-view";

type PanelSection = NonNullable<StandardPanelOptions["activeSection"]>;

@customElement("valetudo-panel")
export class HaIntegrationPanel extends HaPanelBase {
  static styles = [...HaPanelBase.baseStyles, haStandardPanelStyles];

  @state() private _stdSection: PanelSection = "status";

  protected get repoMeta(): HaRepoMeta {
    return repoMeta;
  }

  protected renderHomeSection() {
    return renderHomeView(this.hass, repoMeta, this._overview, this.getOverviewCallbacks());
  }

  protected renderCustomSection() {
    return renderCustomView(this.hass, repoMeta, {
      activeSection: this._stdSection,
      onSectionChange: (section) => {
        this._stdSection = section;
      },
      onRefresh: () => {
        void this.hass?.callService?.("homeassistant", "update_entity", {});
        this.requestUpdate();
      },
      onOpenConfig: () => this._openSystem("config"),
    });
  }
}
