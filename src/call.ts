import { LitElement, html, nothing, unsafeCSS } from "lit";
import { customElement, property, query, state } from "lit/decorators.js";

import type { HomeAssistant } from "./types";

import styles from "./call.css";

type Phase = "choose" | "calling" | "ringing" | "talking" | "ended";

type Signal =
  | { type: "ringing" }
  | { type: "answer"; sdp: string }
  | { type: "end"; reason?: string };

const GATHER_MOST = 3000;

const ENDED: Record<string, string> = {
  hangup: "Call ended",
  declined: "Declined",
  busy: "Busy",
  unanswered: "No answer",
  refused: "Not taking calls",
  unavailable: "Not taking calls",
  no_actions: "Allow actions for this device in ESPHome",
  failed: "Call failed",
  dropped: "Connection lost",
  unreached: "Couldn't connect from this network",
};

async function iceServers(hass: HomeAssistant): Promise<RTCIceServer[]> {
  try {
    return await hass.callWS<RTCIceServer[]>({ type: "web_rtc/ice_servers" });
  } catch (err) {
    console.warn("echolocal call has no ICE servers", err);
    return [];
  }
}

function gathered(pc: RTCPeerConnection): Promise<void> {
  if (pc.iceGatheringState === "complete") return Promise.resolve();
  return new Promise((done) => {
    const timer = window.setTimeout(done, GATHER_MOST);
    pc.addEventListener("icegatheringstatechange", () => {
      if (pc.iceGatheringState === "complete") {
        clearTimeout(timer);
        done();
      }
    });
  });
}

function preferH264(transceiver: RTCRtpTransceiver) {
  const codecs = RTCRtpReceiver.getCapabilities("video")?.codecs ?? [];
  const h264 = codecs.filter((c) => c.mimeType === "video/H264");
  if (h264.length && transceiver.setCodecPreferences) {
    transceiver.setCodecPreferences([...h264, ...codecs.filter((c) => c.mimeType !== "video/H264")]);
  }
}

@customElement("echolocal-call")
export class EchoLocalCall extends LitElement {
  static styles = unsafeCSS(styles);

  @property({ attribute: false }) hass!: HomeAssistant;
  @property() deviceId = "";
  @property() name = "";
  @property({ type: Boolean }) camera = false;
  @property() begin?: "audio" | "video";

  @state() private phase: Phase = "choose";
  @state() private reason = "";
  @state() private video = false;
  @state() private muted = false;
  @state() private blind = false;
  @state() private full = false;
  @state() private blocked = false;

  @query("#far") private far?: HTMLVideoElement;
  @query("#near") private near?: HTMLVideoElement;
  @query(".sheet") private sheet?: HTMLElement;

  private pc?: RTCPeerConnection;
  private local?: MediaStream;
  private remote?: MediaStream;
  private connected = false;
  private call?: AbortController;

  private readonly resized = () => {
    this.full = !!this.sheet && this.shadowRoot?.fullscreenElement === this.sheet;
  };

  connectedCallback() {
    super.connectedCallback();
    document.addEventListener("fullscreenchange", this.resized);
  }

  disconnectedCallback() {
    document.removeEventListener("fullscreenchange", this.resized);
    if (this.full) void document.exitFullscreen();
    this.release();
    super.disconnectedCallback();
  }

  protected firstUpdated() {
    if (this.begin) void this.start(this.begin === "video");
  }

  private async start(video: boolean) {
    this.release();
    const call = new AbortController();
    this.call = call;
    this.video = video;
    this.phase = "calling";
    this.reason = "";
    try {
      this.connected = false;
      const servers = iceServers(this.hass);
      const local = await navigator.mediaDevices.getUserMedia({ audio: true, video });
      if (call.signal.aborted) {
        for (const track of local.getTracks()) track.stop();
        return;
      }
      this.local = local;
      const pc = new RTCPeerConnection({ iceServers: await servers });
      if (call.signal.aborted) {
        pc.close();
        return;
      }
      this.pc = pc;
      this.remote = new MediaStream();
      pc.ontrack = (e) => {
        this.remote?.addTrack(e.track);
        this.attach();
      };
      pc.onconnectionstatechange = () => {
        if (pc.connectionState === "connected") this.connected = true;
        if (pc.connectionState === "failed") this.ended("dropped");
      };
      for (const track of local.getTracks()) pc.addTrack(track, local);
      const sending = pc.getTransceivers().find((t) => t.sender.track?.kind === "video");
      if (sending) preferH264(sending);
      if (!video && this.camera) pc.addTransceiver("video", { direction: "recvonly" });

      await pc.setLocalDescription(await pc.createOffer());
      await gathered(pc);
      if (call.signal.aborted) return;
      const connection = this.hass.connection;
      if (!connection) throw new Error("not connected to Home Assistant");

      const lost = () => {
        if (this.phase === "calling" || this.phase === "ringing") this.ended("failed");
      };
      connection.addEventListener?.("disconnected", lost);
      call.signal.addEventListener("abort", () =>
        connection.removeEventListener?.("disconnected", lost)
      );

      const size = local.getVideoTracks()[0]?.getSettings();

      const unsubscribe = await connection.subscribeMessage<Signal>(
        (signal) => {
          if (!call.signal.aborted) void this.heard(signal);
        },
        {
          type: "echolocal/call",
          device_id: this.deviceId,
          sdp: pc.localDescription?.sdp ?? "",
          video,
          width: size?.width ?? 0,
          height: size?.height ?? 0,
        },
        // Home Assistant's connection sends live subscriptions again after a reconnect.
        { resubscribe: false }
      );
      const forget = () => void Promise.resolve(unsubscribe()).catch(() => undefined);
      if (call.signal.aborted) {
        forget();
        return;
      }
      call.signal.addEventListener("abort", forget);
      this.attach();
    } catch (err) {
      if (call.signal.aborted) return;
      console.warn("echolocal call failed", err);
      this.ended("failed");
    }
  }

  private async heard(signal: Signal) {
    switch (signal.type) {
      case "ringing":
        this.phase = "ringing";
        return;
      case "answer":
        try {
          await this.pc?.setRemoteDescription({ type: "answer", sdp: signal.sdp });
          this.phase = "talking";
          this.attach();
        } catch (err) {
          console.warn("echolocal call answer rejected", err);
          this.ended("failed");
        }
        return;
      case "end":
        this.ended(signal.reason || "hangup");
    }
  }

  private attach() {
    void this.updateComplete.then(() => {
      if (this.far && this.remote && this.far.srcObject !== this.remote) {
        this.far.srcObject = this.remote;
      }
      if (this.near && this.local && this.near.srcObject !== this.local) {
        this.near.srcObject = this.local;
      }
      if (this.far?.srcObject && this.far.paused) this.play();
    });
  }

  // Android WebView refuses unmuted playback without a tap unless the app allows autoplay.
  private play() {
    this.far
      ?.play()
      .then(() => {
        this.blocked = false;
      })
      .catch((err: DOMException) => {
        if (err.name === "NotAllowedError") this.blocked = true;
      });
  }

  private release() {
    this.call?.abort();
    this.call = undefined;
    this.blocked = false;
    this.pc?.close();
    this.pc = undefined;
    for (const track of this.local?.getTracks() ?? []) track.stop();
    this.local = undefined;
    this.remote = undefined;
  }

  private ended(reason: string) {
    this.release();
    this.reason = reason === "dropped" && !this.connected ? "unreached" : reason;
    this.phase = "ended";
  }

  private toggleMute() {
    this.muted = !this.muted;
    for (const track of this.local?.getAudioTracks() ?? []) track.enabled = !this.muted;
  }

  private toggleCamera() {
    this.blind = !this.blind;
    for (const track of this.local?.getVideoTracks() ?? []) track.enabled = !this.blind;
  }

  private toggleFull() {
    if (this.full) {
      void document.exitFullscreen();
      return;
    }
    this.sheet?.requestFullscreen().catch((err) => console.warn("echolocal fullscreen refused", err));
  }

  private close() {
    if (this.full) void document.exitFullscreen();
    this.release();
    this.dispatchEvent(new CustomEvent("closed", { bubbles: true, composed: true }));
  }

  private status(): string {
    switch (this.phase) {
      case "calling":
        return "Calling…";
      case "ringing":
        return "Ringing…";
      case "talking":
        return this.video ? "Video call" : "On a call";
      case "ended":
        return ENDED[this.reason] ?? "Call ended";
    }
    return "";
  }

  render() {
    const live = this.phase === "calling" || this.phase === "ringing" || this.phase === "talking";

    return html`
      <ha-dialog open hideActions width=${this.video ? "large" : "medium"} @closed=${this.close}>
        <div class="sheet">
          <div class="head">
            <div class="crest"><ha-icon icon="mdi:phone"></ha-icon></div>
            <div class="titles">
              <div class="title">${this.name}</div>
              <div class="subtitle">${this.status()}</div>
            </div>
          </div>

          ${live
            ? html`<div
                class="stage"
                data-video=${String(this.camera || this.video)}
                @dblclick=${this.video ? this.toggleFull : nothing}
              >
                <video id="far" autoplay playsinline></video>
                ${this.video ? html`<video id="near" autoplay playsinline muted></video>` : nothing}
              </div>`
            : nothing}

          <div class="controls">
            ${this.phase === "choose" || this.phase === "ended"
              ? html`
                  <button class="round go" @click=${() => this.start(false)}>
                    <ha-icon icon="mdi:phone"></ha-icon><span>Call</span>
                  </button>
                  ${this.camera
                    ? html`<button class="round go" @click=${() => this.start(true)}>
                        <ha-icon icon="mdi:video"></ha-icon><span>Video</span>
                      </button>`
                    : nothing}
                `
              : html`
                  ${this.blocked
                    ? html`<button class="round go" @click=${this.play}>
                        <ha-icon icon="mdi:play"></ha-icon><span>Play</span>
                      </button>`
                    : nothing}
                  <button class="round" data-on=${String(this.muted)} @click=${this.toggleMute}>
                    <ha-icon icon=${this.muted ? "mdi:microphone-off" : "mdi:microphone"}></ha-icon>
                  </button>
                  ${this.video
                    ? html`<button
                        class="round"
                        data-on=${String(this.blind)}
                        @click=${this.toggleCamera}
                      >
                        <ha-icon icon=${this.blind ? "mdi:video-off" : "mdi:video"}></ha-icon>
                      </button>`
                    : nothing}
                  ${this.video
                    ? html`<button class="round" @click=${this.toggleFull}>
                        <ha-icon icon=${this.full ? "mdi:fullscreen-exit" : "mdi:fullscreen"}></ha-icon>
                      </button>`
                    : nothing}
                  <button class="round stop" @click=${this.close}>
                    <ha-icon icon="mdi:phone-hangup"></ha-icon>
                  </button>
                `}
          </div>
        </div>
      </ha-dialog>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "echolocal-call": EchoLocalCall;
  }
}
