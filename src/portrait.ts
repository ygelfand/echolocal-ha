import { LitElement, html, nothing, unsafeCSS } from "lit";
import { customElement, property, state } from "lit/decorators.js";

import { SEGMENTS, art, type Lux, type Segment } from "./art";
import { lookOf } from "./boards";
import cardStyles from "./card.css";
import styles from "./portrait.css";
import { activity, isOn, lit, type Satellite } from "./satellite";
import { DEFAULT_THEME, INKS, THEMES, panel, show, type Screen } from "./show";
import type { HomeAssistant, Shell } from "./types";

export const ACTIVITY: Record<string, string> = {
  idle: "Idle",
  listening: "Listening",
  processing: "Thinking",
  responding: "Speaking",
  playing: "Playing",
  unavailable: "Unavailable",
  unknown: "Unknown",
};

const LUX_FULL = 2500;

export function entityOf(from: Satellite, name: string): string | undefined {
  return from.by.get(name)?.[0]?.entity_id;
}

export function valueOf(hass: HomeAssistant, from: Satellite, name: string): string | undefined {
  const id = entityOf(from, name);
  return id ? hass.states[id]?.state : undefined;
}

export function doingOf(hass: HomeAssistant, from: Satellite): string {
  const turn = activity(hass, from.satellite);
  if (turn !== "idle") return turn;

  const player = from.player ? hass.states?.[from.player]?.state : undefined;
  return player === "playing" ? "playing" : turn;
}

export function shellOf(hass: HomeAssistant, from: Satellite, forced?: Shell | "auto"): Shell {
  if (lookOf(from.board).shape !== "dot") return "charcoal";
  if (forced && forced !== "auto") return forced;

  const detected = valueOf(hass, from, "hardware_color");
  return detected === "black" || detected === "white" ? detected : "grey";
}

function litness(lux: number): number {
  const at = Math.log10(Math.max(lux, 1)) / Math.log10(LUX_FULL);
  return Math.min(1, Math.max(0, at));
}

export function luxOf(hass: HomeAssistant, from: Satellite): Lux | null {
  const reading = Number(valueOf(hass, from, "lux") ?? NaN);
  return Number.isNaN(reading) ? null : { value: reading, lit: litness(reading) };
}

export function segmentsOf(hass: HomeAssistant, from: Satellite): Segment[] {
  const ring = lit(hass, from.ring);

  return Array.from({ length: SEGMENTS }, (_, i) => {
    const shown = lit(hass, from.segments[i]) ?? ring;

    return {
      fill: shown ? `rgb(${shown.rgb.join(",")})` : "var(--el-ring-off)",
      opacity: shown ? 0.25 + 0.75 * shown.level : 1,
    };
  });
}

export function glowOf(hass: HomeAssistant, from: Satellite): number {
  return lit(hass, from.ring) || from.segments.some((s) => lit(hass, s)) ? 0.55 : 0;
}

export function screenOf(hass: HomeAssistant, from: Satellite, doing: string, now: Date): Screen {
  const value = (name: string) => valueOf(hass, from, name);
  const palette = THEMES[value("theme") ?? ""] ?? THEMES[DEFAULT_THEME];
  const level = Number(value("screen_brightness") ?? value("backlight"));
  const zone = hass.config?.time_zone;

  const parts = new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
    hour12: value("clock_format") === "12 hour",
    timeZone: zone,
  }).formatToParts(now);
  const time = parts
    .filter((p) => p.type === "hour" || p.type === "minute" || p.type === "literal")
    .map((p) => p.value)
    .join("")
    .trim();

  const date =
    value("clock_date") === "on"
      ? new Intl.DateTimeFormat(undefined, {
          weekday: "short",
          month: "short",
          day: "numeric",
          timeZone: zone,
        }).format(now)
      : null;

  return {
    palette,
    ink: INKS[value("clock_color") ?? ""] ?? palette.text,
    lit: Number.isNaN(level) ? 1 : 0.15 + 0.85 * Math.min(1, Math.max(0, level / 100)),
    time,
    date,
    size: value("clock_size") ?? "",
    place: value("clock_position") ?? "",
    line: lineOf(hass, from, doing),
  };
}

function lineOf(hass: HomeAssistant, from: Satellite, doing: string): string {
  if (doing !== "idle" && doing !== "playing") return ACTIVITY[doing] ?? doing;

  const player = from.player ? hass.states[from.player] : undefined;
  const title = player?.attributes.media_title ?? valueOf(hass, from, "sendspin_title");
  const artist = player?.attributes.media_artist ?? valueOf(hass, from, "sendspin_artist");
  if (doing !== "playing" || !title) return "";

  return artist ? `${title} · ${artist}` : String(title);
}

const NO_TAP = () => {};

@customElement("echolocal-portrait")
export class EchoLocalPortrait extends LitElement {
  static styles = [unsafeCSS(cardStyles), unsafeCSS(styles)];

  @property({ attribute: false }) hass!: HomeAssistant;
  @property({ attribute: false }) satellite!: Satellite;

  @state() private now = new Date();
  private clock = 0;

  connectedCallback() {
    super.connectedCallback();
    this.now = new Date();
    this.clock = window.setInterval(() => (this.now = new Date()), 15_000);
  }

  disconnectedCallback() {
    clearInterval(this.clock);
    super.disconnectedCallback();
  }

  render() {
    if (!this.hass || !this.satellite) return nothing;

    const doing = doingOf(this.hass, this.satellite);

    return html`<div
      class="art"
      inert
      data-shell=${shellOf(this.hass, this.satellite)}
      data-activity=${doing}
    >
      ${this.picture(doing)}
    </div>`;
  }

  private picture(doing: string) {
    const { hass, satellite } = this;
    const look = lookOf(satellite.board);
    const muted = isOn(hass, satellite.mute);

    if (look.shape === "dot") {
      return art(
        {
          segments: segmentsOf(hass, satellite),
          glow: glowOf(hass, satellite),
          muted,
          holding: false,
          picked: null,
          divisible: false,
          lux: null,
          body: look.body,
        },
        { ring: NO_TAP, segment: NO_TAP, action: NO_TAP, mute: NO_TAP, volume: NO_TAP }
      );
    }

    const screen = screenOf(hass, satellite, doing, this.now);
    if (look.shape === "panel") {
      return panel({ picture: look.picture, box: look.screen, screen, muted }, NO_TAP);
    }
    return show(
      {
        lens: look.lens,
        screen,
        muted,
        covered: isOn(hass, entityOf(satellite, "camera_covered")),
      },
      { screen: NO_TAP, camera: NO_TAP, mute: NO_TAP, volume: NO_TAP }
    );
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "echolocal-portrait": EchoLocalPortrait;
  }
}
