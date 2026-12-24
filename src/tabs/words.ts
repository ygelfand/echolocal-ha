// Wake words: the library, plus which devices are listening for what and which entries nobody picked.

import { LitElement, html, nothing, unsafeCSS } from "lit";
import { customElement, property, state } from "lit/decorators.js";

import { KEYS_READY } from "../keys";
import { register } from "../nav";
import {
  activeWakeWords,
  deviceName,
  findSatellites,
  resolve,
  type ActiveWakeWord,
} from "../satellite";
import type { HomeAssistant } from "../types";
import { listWakeWords, type WakeWord } from "../wakewords";

import "../wakewords";
import styles from "./words.css";

register({
  path: "wake-words",
  title: "Wake words",
  icon: "mdi:waveform",
  element: "echolocal-words",
  order: 10,
  admin: true,
});

interface Listening {
  name: string;
  words: ActiveWakeWord[];
}

@customElement("echolocal-words")
export class EchoLocalWords extends LitElement {
  static styles = unsafeCSS(styles);

  @property({ attribute: false }) hass!: HomeAssistant;

  @state() private words: WakeWord[] = [];
  @state() private asked = false;
  @state() private listening: Listening[] = [];
  private heard = "";

  private again = () => this.requestUpdate();

  connectedCallback() {
    super.connectedCallback();
    window.addEventListener(KEYS_READY, this.again);
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    window.removeEventListener(KEYS_READY, this.again);
  }

  protected willUpdate() {
    if (!this.hass) return;

    const devices = findSatellites(this.hass).flatMap((device) => {
      const found = resolve(this.hass, device.id);
      if (!found?.satellite) return [];
      const watched = [
        found.satellite,
        ...(found.by.get("wake_word") ?? []).map((entity) => entity.entity_id),
      ];
      const states = watched.map((id) => this.hass.states[id]?.state);
      states[0] = String(states[0] === "unavailable");
      return [
        { name: deviceName(device), satellite: found.satellite, key: [...watched, ...states].join() },
      ];
    });
    const key = devices.map((device) => device.key).join("\n");
    if (key === this.heard) return;
    this.heard = key;
    void this.listen(devices, key);
  }

  private async listen(devices: { name: string; satellite: string }[], key: string) {
    const all = await Promise.all(
      devices.map(async ({ name, satellite }) => ({
        name,
        words: await activeWakeWords(this.hass, satellite),
      }))
    );
    if (key === this.heard) this.listening = all.filter((one) => one.words.length);
  }

  protected updated() {
    if (this.asked || !this.hass) return;

    this.asked = true;
    this.load();
  }

  render() {
    if (!this.hass) return nothing;

    const chosen = this.listening;

    // A device can be listening for a wake word whose library entry has since broken, which is the one
    // failure nobody would otherwise notice: core stops offering it and the device just never wakes.
    const broken = new Set(
      this.words.filter((word) => word.problems.length).map((word) => word.id)
    );

    // What some device has picked, which is what tells a library entry apart from a file doing nothing.
    const inUse = new Set(chosen.flatMap((one) => one.words.map((word) => word.id)));

    return html`
      <h2 class="first">Listening for</h2>
      ${chosen.length
        ? html`<div class="listening">
            ${chosen.map(
              (one) => html`<div class="who">
                <span class="name">${one.name}</span>
                ${one.words.map(
                  (word) =>
                    html`<span
                      class="word"
                      data-gone=${String(broken.has(word.id))}
                      title=${broken.has(word.id)
                        ? "Its library entry is broken, so it is not offered"
                        : ""}
                      >${word.name}</span
                    >`
                )}
              </div>`
            )}
          </div>`
        : html`<div class="spare">No devices have picked a wake word yet.</div>`}

      <div class="heading">
        <h2>The library</h2>
        <div class="legend">
          <span class="key"><span class="dot" data-used="true"></span>Used</span>
          <span class="key"><span class="dot" data-used="false"></span>Unused</span>
        </div>
      </div>
      <echolocal-wake-words .hass=${this.hass} .inUse=${inUse}></echolocal-wake-words>
    `;
  }

  private async load() {
    this.words = await listWakeWords(this.hass);
  }
}
