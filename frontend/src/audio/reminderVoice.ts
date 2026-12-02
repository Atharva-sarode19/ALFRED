import { synthesizeSpeech } from "../services/api";
import { AudioBlockedError } from "../utils/speech";

/** A 0.1 s silent WAV: playing it from a click/key press is what lets the page play audio on its own later. */
const SILENCE =
  "data:audio/wav;base64,UklGRjQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YRAAAACAgICAgICAgICAgICAgICAgICAgICAgICAgIA=";

/**
 * Plays reminder speech through the same `/api/voice/synthesize` endpoint (and so the same TTS provider and voice)
 * as ALFRED's replies, in its own audio element: it needs neither the voice panel nor the orb, and it never touches
 * the voice interaction's state. A `NotAllowedError` (no user gesture yet) is reported as `AudioBlockedError`.
 */
export class ReminderVoice {
  private readonly audio = new Audio();
  private unlocked = false;
  private controller: AbortController | null = null;

  /** True once the browser will let this page start audio (a gesture happened). */
  get allowed(): boolean {
    const activation = (navigator as Navigator & { userActivation?: { hasBeenActive: boolean } }).userActivation;
    return this.unlocked || activation?.hasBeenActive === true;
  }

  /** Call from a click / key press: primes the element so later programmatic playback is allowed. */
  unlock(): void {
    if (this.unlocked) return;
    this.unlocked = true;
    try {
      this.audio.muted = true;
      this.audio.src = SILENCE;
      void this.audio
        .play()
        .then(() => {
          this.audio.pause();
          this.audio.muted = false;
        })
        .catch(() => {
          this.unlocked = false; // not allowed after all: the next gesture tries again
          this.audio.muted = false;
        });
    } catch {
      this.unlocked = false;
    }
  }

  async play(text: string): Promise<void> {
    if (!this.allowed) throw new AudioBlockedError();
    this.controller = new AbortController();
    const blob = await synthesizeSpeech(text, this.controller.signal);
    const url = URL.createObjectURL(blob);
    try {
      this.audio.muted = false;
      this.audio.src = url;
      await new Promise<void>((resolve, reject) => {
        this.audio.onended = () => resolve();
        this.audio.onerror = () => reject(new Error("The browser could not play the reminder audio."));
        this.audio.play().catch(reject);
      });
    } finally {
      this.audio.onended = null;
      this.audio.onerror = null;
      URL.revokeObjectURL(url);
      this.controller = null;
    }
  }

  dispose(): void {
    this.controller?.abort();
    this.audio.pause();
    this.audio.removeAttribute("src");
  }
}
