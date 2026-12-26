import { LitElement, html, nothing, unsafeCSS, type PropertyValues } from "lit";
import { customElement, property, state } from "lit/decorators.js";

import { actionOf } from "./audio";
import { lookOf } from "./boards";
import "./call";
import styles from "./callcard.css";
import { KEYS_READY } from "./keys";
import pills from "./pills.css";
import "./portrait";
import { valueOf } from "./portrait";
import { activity, deviceName, findSatellites, resolve, type Satellite } from "./satellite";
import type { CallCardConfig, CallLook, HassDevice, HomeAssistant } from "./types";

const LOOKS: { value: CallLook; label: string }[] = [
  { value: "compact", label: "Compact" },
  { value: "tiles", label: "Tiles" },
  { value: "full", label: "Full" },
];

const LABELS: Record<string, string> = {
  devices: "Devices",
  look: "Look",
};

const HELP: Record<string, string> = {
  devices: "Every device that takes calls, when none is chosen",
};

const STATUS: Record<string, string> = {
  ready: "Ready",
  calling: "Calling",
  ringing: "Ringing",
  talking: "On a call",
  unavailable: "Unavailable",
};

interface Dialed {
  target: Satellite;
  begin: "audio" | "video";
}

function takesCalls(hass: HomeAssistant, device: HassDevice): boolean {
  return !!actionOf(hass, device.name ?? "", "call_offer");
}

function statusOf(hass: HomeAssistant, target: Satellite): string {
  if (!takesCalls(hass, target.device)) return "unavailable";
  if (activity(hass, target.satellite) === "unavailable") return "unavailable";

  const call = valueOf(hass, target, "call_state") ?? "";
  return call !== "unavailable" && call in STATUS ? call : "ready";
}

@customElement("echolocal-call-card")
export class EchoLocalCallCard extends LitElement {
  static styles = [unsafeCSS(pills), unsafeCSS(styles)];

  @property({ attribute: false }) hass!: HomeAssistant;
  @state() private config!: CallCardConfig;
  @state() private shown = "";
  @state() private dialed: Dialed | null = null;

  private targets: Satellite[] = [];
  private stale = true;

  static getConfigElement() {
    return document.createElement("echolocal-call-card-editor");
  }

  static getStubConfig(): CallCardConfig {
    return { look: "compact" };
  }

  setConfig(config: CallCardConfig) {
    if (config.devices && !Array.isArray(config.devices)) throw new Error("devices is a list");
    if (config.look && !LOOKS.some((look) => look.value === config.look)) {
      throw new Error(`look is one of ${LOOKS.map((look) => look.value).join(", ")}`);
    }
    this.config = { ...config };
  }

  getCardSize() {
    return this.config?.look === "full" ? 6 : 3;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 4, rows: "auto" };
  }

  connectedCallback() {
    super.connectedCallback();
    window.addEventListener(KEYS_READY, this.again);
  }

  disconnectedCallback() {
    window.removeEventListener(KEYS_READY, this.again);
    super.disconnectedCallback();
  }

  private again = () => {
    this.stale = true;
    this.requestUpdate();
  };

  protected willUpdate(changed: PropertyValues) {
    if (!this.hass || !this.config) return;

    const was = changed.get("hass") as HomeAssistant | undefined;
    if (
      !this.stale &&
      !changed.has("config") &&
      (!was ||
        (was.devices === this.hass.devices &&
          was.entities === this.hass.entities &&
          was.services === this.hass.services))
    ) {
      return;
    }
    this.stale = false;

    const chosen = this.config.devices ?? [];
    const ids = chosen.length
      ? chosen
      : findSatellites(this.hass)
          .filter((device) => takesCalls(this.hass, device))
          .map((device) => device.id);
    this.targets = ids
      .map((id) => resolve(this.hass, id))
      .filter((target): target is Satellite => !!target);
  }

  render() {
    if (!this.hass || !this.config) return nothing;

    const look = this.config.look ?? "compact";

    return html`
      <ha-card>
        ${!this.targets.length
          ? html`<div class="empty">No devices to call</div>`
          : look === "full"
            ? this.full()
            : html`<div class=${look}>
                ${this.targets.map((target) =>
                  look === "tiles" ? this.tile(target) : this.row(target)
                )}
              </div>`}
      </ha-card>
      ${this.dialed
        ? html`<echolocal-call
            .hass=${this.hass}
            .deviceId=${this.dialed.target.device.id}
            .name=${deviceName(this.dialed.target.device)}
            .camera=${this.dialed.target.by.has("camera")}
            .begin=${this.dialed.begin}
            @closed=${() => (this.dialed = null)}
          ></echolocal-call>`
        : nothing}
    `;
  }

  private row(target: Satellite) {
    const icon = lookOf(target.board).shape === "dot" ? "mdi:speaker" : "mdi:monitor";

    return html`<div class="row">
      <div class="crest"><ha-icon .icon=${icon}></ha-icon></div>
      ${this.label(target)}
      <div class="actions">${this.actions(target, false)}</div>
    </div>`;
  }

  private tile(target: Satellite) {
    return html`<div class="tile">
      ${this.portrait(target)}
      ${this.label(target)}
      <div class="actions">${this.actions(target, false)}</div>
    </div>`;
  }

  private full() {
    const target =
      this.targets.find((t) => t.device.id === this.shown) ??
      this.targets.find((t) => statusOf(this.hass, t) !== "unavailable") ??
      this.targets[0];

    return html`<div class="full">
      ${this.targets.length > 1
        ? html`<div class="pills" role="group" aria-label="Device">
            ${this.targets.map(
              ({ device }) => html`<button
                class="pill"
                data-on=${String(device.id === target.device.id)}
                aria-pressed=${String(device.id === target.device.id)}
                @click=${() => (this.shown = device.id)}
              >
                ${deviceName(device)}
              </button>`
            )}
          </div>`
        : nothing}
      ${this.portrait(target)}
      ${this.label(target)}
      <div class="actions">${this.actions(target, true)}</div>
    </div>`;
  }

  private portrait(target: Satellite) {
    return html`<echolocal-portrait
      data-status=${statusOf(this.hass, target)}
      .hass=${this.hass}
      .satellite=${target}
    ></echolocal-portrait>`;
  }

  private label(target: Satellite) {
    const status = statusOf(this.hass, target);

    return html`<div class="label">
      <div class="name">${deviceName(target.device)}</div>
      <div class="status" data-status=${status}>${STATUS[status]}</div>
    </div>`;
  }

  private actions(target: Satellite, named: boolean) {
    const busy = statusOf(this.hass, target) !== "ready";
    const button = (begin: Dialed["begin"], icon: string, label: string) =>
      html`<button
        class="dial"
        data-named=${String(named)}
        title=${label}
        aria-label=${`${label} ${deviceName(target.device)}`}
        ?disabled=${busy}
        @click=${() => (this.dialed = { target, begin })}
      >
        <ha-icon .icon=${icon}></ha-icon>${named ? html`<span>${label}</span>` : nothing}
      </button>`;

    return html`
      ${button("audio", "mdi:phone", "Call")}
      ${target.by.has("camera") ? button("video", "mdi:video", "Video") : nothing}
    `;
  }
}

@customElement("echolocal-call-card-editor")
export class EchoLocalCallCardEditor extends LitElement {
  @property({ attribute: false }) hass!: HomeAssistant;
  @state() private config!: CallCardConfig;

  setConfig(config: CallCardConfig) {
    this.config = { ...config };
  }

  render() {
    if (!this.hass || !this.config) return nothing;

    const chosen = this.config.devices ?? [];
    const schema = [
      {
        name: "devices",
        selector: {
          select: {
            multiple: true,
            mode: "dropdown",
            options: findSatellites(this.hass)
              .filter((device) => chosen.includes(device.id) || takesCalls(this.hass, device))
              .map((device) => ({ value: device.id, label: deviceName(device) })),
          },
        },
      },
      { name: "look", selector: { select: { mode: "dropdown", options: LOOKS } } },
    ];

    return html`<ha-form
      .hass=${this.hass}
      .data=${{ look: "compact", ...this.config, devices: chosen }}
      .schema=${schema}
      .computeLabel=${(entry: { name: string }) => LABELS[entry.name] ?? entry.name}
      .computeHelper=${(entry: { name: string }) => HELP[entry.name]}
      @value-changed=${(e: CustomEvent<{ value: CallCardConfig }>) => this.emit(e.detail.value)}
    ></ha-form>`;
  }

  private emit(change: CallCardConfig) {
    this.config = { ...this.config, ...change };
    if (!this.config.devices?.length) delete this.config.devices;
    this.dispatchEvent(
      new CustomEvent("config-changed", {
        detail: { config: this.config },
        bubbles: true,
        composed: true,
      })
    );
  }
}
