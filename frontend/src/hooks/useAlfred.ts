import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  cancelComputerActions,
  cancelPending,
  confirmAction,
  isAbortError,
  sendChatMessage,
  synthesizeSpeech,
  transcribeAudio,
} from "../services/api";
<<<<<<< HEAD
import { ReminderVoice } from "../audio/reminderVoice";
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
import type { OrbController } from "../orb/orbController";
import type {
  ActivityEvent,
  AlfredState,
  ChatResponse,
  LedgerEntry,
  LedgerImage,
  PendingConfirmation,
<<<<<<< HEAD
  ScheduledConfirmation,
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
  SentImage,
  TraceStep,
} from "../types";
import { applyTrace } from "../utils/activity";
<<<<<<< HEAD
import { replyText } from "../utils/permission";
import { ConfirmationSpeaker, problemNote, replyDuplicatesConfirmation } from "../utils/scheduling";
import { recordSubmission, submissionTimestamp } from "../utils/history";
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
import { runningAudioContext, startMeter, type LevelMeter } from "../utils/audioLevel";
import { askedWhichImage, spokenVisualReply, usedWorkspaceImage } from "../utils/images";
import { useVoiceRecorder } from "./useVoiceRecorder";

let entryCounter = 0;
function nextId(): string {
  entryCounter += 1;
  return `entry-${entryCounter}`;
}

interface ListenOptions {
  /** Silence ends the recording (hands-free). Default true. */
  auto?: boolean;
  /** Listening for a yes/no: wait a little longer before giving up. */
  confirmation?: boolean;
}

/**
 * The conversation state machine: idle -> listening -> processing -> thinking ->
 * executing -> speaking -> idle. Everything that can interrupt it (key,
 * orb press) goes through `cancelInteraction`, which stops the microphone, the
 * speaker and any request in flight. `turnRef` invalidates stale async work.
 */
export function useAlfred(controller: OrbController) {
  const [state, setState] = useState<AlfredState>("idle");
  const [ledger, setLedger] = useState<LedgerEntry[]>([]);
  const [trace, setTrace] = useState<TraceStep[]>([]);
  const [activity, setActivity] = useState<ActivityEvent[]>([]);
  // Bumped when a turn's trace reports that memory context was actually retrieved.
  const [recallKey, setRecallKey] = useState(0);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [pendingConfirmation, setPendingConfirmation] = useState<PendingConfirmation | null>(null);
  // Bumped after every agent turn so the workspace panel reloads files and reminders.
  const [refreshKey, setRefreshKey] = useState(0);

  const sessionIdRef = useRef<string | null>(null);
  const turnRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const stopSpeakingRef = useRef<(() => void) | null>(null);
  const pendingRef = useRef<PendingConfirmation | null>(null);
  const finishListeningRef = useRef<() => Promise<void>>(async () => {});
  const recorder = useVoiceRecorder();
<<<<<<< HEAD
  const stateRef = useRef<AlfredState>(state);
  stateRef.current = state;
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc

  useEffect(() => {
    pendingRef.current = pendingConfirmation;
  }, [pendingConfirmation]);

<<<<<<< HEAD
  /** Adds an entry and returns its id. `at` (Phase 8): when the user submitted it -- user messages only. */
  const appendLedger = useCallback((role: LedgerEntry["role"], text: string, images?: LedgerImage[], at?: string): string => {
    const id = nextId();
    const entry: LedgerEntry = { id, role, text };
    if (images && images.length > 0) entry.images = images;
    if (at) entry.at = at;
    setLedger((prev) => [...prev, entry]);
    return id;
  }, []);

  // Spoken confirmations of saved reminders and scheduled tasks. A channel of their own (their own audio element,
  // the same TTS endpoint and voice): they never change `state`, and they wait while a voice interaction is under
  // way instead of talking over it. A problem is reported in the History; the saved item is never touched.
  const confirmationVoiceRef = useRef<ReminderVoice | null>(null);
  const speakerRef = useRef<ConfirmationSpeaker | null>(null);
  if (speakerRef.current === null) {
    speakerRef.current = new ConfirmationSpeaker({
      play: (text) => {
        if (confirmationVoiceRef.current === null) confirmationVoiceRef.current = new ReminderVoice();
        return confirmationVoiceRef.current.play(text);
      },
      canSpeak: () => stateRef.current === "idle" || stateRef.current === "error",
      storage: (() => {
        try {
          return window.localStorage;
        } catch {
          return null;
        }
      })(),
      log: (message, detail) => (detail === undefined ? console.info("[ALFRED schedule]", message) : console.info("[ALFRED schedule]", message, detail)),
      onProblem: (problem) => {
        console.warn("[ALFRED schedule] confirmation not spoken:", problem.kind, problem.error);
        appendLedger("system", problemNote(problem));
      },
    });
  }

  useEffect(() => {
    // Browsers allow audio only after a gesture: the next click or key press primes it and releases a blocked one.
    const unlock = () => {
      if (confirmationVoiceRef.current === null) confirmationVoiceRef.current = new ReminderVoice();
      confirmationVoiceRef.current.unlock();
      speakerRef.current?.unblock();
    };
    window.addEventListener("pointerdown", unlock);
    window.addEventListener("keydown", unlock);
    return () => {
      window.removeEventListener("pointerdown", unlock);
      window.removeEventListener("keydown", unlock);
      confirmationVoiceRef.current?.dispose();
      confirmationVoiceRef.current = null;
    };
  }, []);

  // The voice interaction ended: say any confirmation that was waiting for it.
  useEffect(() => {
    if (state === "idle" || state === "error") speakerRef.current?.resume();
  }, [state]);

  /** Say the confirmation of a reminder or task saved outside a chat turn (for example from the Proactive panel). */
  const announceScheduled = useCallback((confirmation: ScheduledConfirmation) => {
    speakerRef.current?.enqueue([confirmation]);
=======
  const appendLedger = useCallback((role: LedgerEntry["role"], text: string, images?: LedgerImage[]) => {
    setLedger((prev) => [...prev, images && images.length > 0 ? { id: nextId(), role, text, images } : { id: nextId(), role, text }]);
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
  }, []);

  /** Start a new unit of work; anything still running from before is cancelled. */
  const beginTurn = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = new AbortController();
    turnRef.current += 1;
    return { turn: turnRef.current, signal: abortRef.current.signal };
  }, []);

  const speak = useCallback(
    async (text: string, turn: number, signal: AbortSignal): Promise<boolean> => {
      setState("speaking");
      let audioUrl: string | null = null;
      let meter: LevelMeter | null = null;
      let failed = false;
      try {
        const audioBlob = await synthesizeSpeech(text, signal);
        if (turn !== turnRef.current) return false;
        audioUrl = URL.createObjectURL(audioBlob);
        const audio = new Audio(audioUrl);

        // Drive the orb from the actual speech amplitude. Only route the audio through
        // Web Audio if the context is running, otherwise the element would go silent.
        try {
          const context = await runningAudioContext();
          if (context) {
            const source = context.createMediaElementSource(audio);
            meter = startMeter(context, source, (rms) => controller.setLevel(Math.min(1, rms * 4)), 40, true);
          }
        } catch (meterError) {
          console.warn("[ALFRED] Speech level meter unavailable; playing without it:", meterError);
        }

        await new Promise<void>((resolve, reject) => {
          stopSpeakingRef.current = () => {
            audio.pause();
            resolve();
          };
          audio.onended = () => resolve();
          audio.onerror = () => reject(new Error("The browser could not play the synthesized audio."));
          audio.play().catch(reject);
        });
      } catch (error) {
        if (isAbortError(error)) return false;
        failed = true;
        const detail = error instanceof Error ? error.message : String(error);
        console.error("[ALFRED] Speech synthesis or playback failed:", error);
        setErrorMessage(`Speech playback failed: ${detail}`);
      } finally {
        meter?.stop();
        controller.setLevel(0);
        stopSpeakingRef.current = null;
        if (audioUrl) URL.revokeObjectURL(audioUrl);
      }
      if (failed) {
        setState("error");
        return false;
      }
      return turn === turnRef.current;
    },
    [controller]
  );

  const startListening = useCallback(
    async (options: ListenOptions = {}) => {
      const { auto = true, confirmation = false } = options;
      setErrorMessage(null);
      const failure = await recorder.start({
        onLevel: (level) => controller.setLevel(level),
        autoStop: auto
          ? {
              noSpeechMs: confirmation ? 8000 : 6000,
              onSilence: () => void finishListeningRef.current(),
              // Nobody spoke: discard the recording. Silence is never an answer.
              onNoSpeech: () => {
                recorder.cancel();
                controller.setLevel(0);
                setState("idle");
              },
            }
          : undefined,
      });
      if (failure) {
        setErrorMessage(failure);
        appendLedger("system", `Error: ${failure}`);
        setState("error");
        return;
      }
      setState("listening");
    },
    [appendLedger, controller, recorder]
  );

  /** Shared by normal turns and confirmation answers. `visual` (Phase 6): the request carried images. */
  const handleResult = useCallback(
    async (result: ChatResponse, voice: boolean, turn: number, signal: AbortSignal, visual = false) => {
      sessionIdRef.current = result.session_id;
      setTrace(result.trace);
<<<<<<< HEAD
      const seenAt = new Date().toISOString();
      setActivity((prev) => applyTrace(prev, result.trace, `turn-${turnRef.current}`, seenAt));
=======
      setActivity((prev) => applyTrace(prev, result.trace, `turn-${turnRef.current}`));
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
      if (result.trace.some((step) => step.stage === "memory_retrieved")) setRecallKey((key) => key + 1);
      setRefreshKey((key) => key + 1);

      setState("executing");

<<<<<<< HEAD
      // Saved reminders and tasks are confirmed aloud on their own channel, once each by key, whatever else this
      // turn did (the item is stored even if a later step failed).
      speakerRef.current?.enqueue(result.scheduled);

=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
      const agentError = result.trace.find((step) => step.stage === "error");
      if (agentError) {
        setPendingConfirmation(null);
        appendLedger("alfred", result.response);
        setErrorMessage(`Backend reported an agent error: ${agentError.detail}`);
        setState("error");
        return;
      }

      setPendingConfirmation(result.pending_confirmation);
<<<<<<< HEAD
      // While a permission prompt is open only sentences are shown and spoken, never serialized tool data.
      const reply = replyText(result.response, result.pending_confirmation);
      appendLedger("alfred", reply);
      if (replyDuplicatesConfirmation(result)) {
        // The reply is in the History; reading it as well would say the confirmation twice. The scheduling
        // confirmation is spoken separately (above), and the voice state returns to idle right away.
        setState("idle");
        return;
      }
      // An answer about an image (a transcription, say) can be long: speak its start; the ledger has it all.
      const spoken = await speak(visual ? spokenVisualReply(reply) : reply, turn, signal);
=======
      appendLedger("alfred", result.response);
      // An answer about an image (a transcription, say) can be long: speak its start; the ledger has it all.
      const spoken = await speak(visual ? spokenVisualReply(result.response) : result.response, turn, signal);
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
      if (!spoken) return; // cancelled, or speech failed (state already set)

      if ((result.pending_confirmation || askedWhichImage(result.trace)) && voice) {
        // ALFRED asked "Shall I go ahead, Sir?" (or which Workspace image was meant) aloud: listen for the answer.
        await startListening({ auto: true, confirmation: true });
        return;
      }
      setState("idle");
    },
    [appendLedger, speak, startListening]
  );

  const reportError = useCallback(
    (err: unknown, fallback: string) => {
      const detail = err instanceof Error ? err.message : fallback;
      console.error("[ALFRED] Chat turn failed:", err);
      setErrorMessage(detail);
      appendLedger("system", `Error: ${detail}`);
      setState("error");
    },
    [appendLedger]
  );

  const runTurn = useCallback(
<<<<<<< HEAD
    async (
      message: string,
      voice: boolean,
      imageIds: string[] = [],
      workspaceImageIds: string[] = [],
      submittedAt?: string,
      entryId: string | null = null
    ) => {
      const { turn, signal } = beginTurn();
      setState("thinking");
      try {
        const result = await sendChatMessage(message, sessionIdRef.current, signal, imageIds, workspaceImageIds, submittedAt);
        // Phase 8: the History shows the submission time and model the server recorded for this message.
        setLedger((prev) => recordSubmission(prev, entryId, result));
=======
    async (message: string, voice: boolean, imageIds: string[] = [], workspaceImageIds: string[] = []) => {
      const { turn, signal } = beginTurn();
      setState("thinking");
      try {
        const result = await sendChatMessage(message, sessionIdRef.current, signal, imageIds, workspaceImageIds);
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
        if (turn !== turnRef.current) return;
        const visual = imageIds.length > 0 || workspaceImageIds.length > 0 || usedWorkspaceImage(result.trace);
        await handleResult(result, voice, turn, signal, visual);
      } catch (err) {
        if (isAbortError(err) || turn !== turnRef.current) return;
        reportError(err, "Something went wrong.");
      }
    },
    [beginTurn, handleResult, reportError]
  );

  const answerPending = useCallback(
    async (approve: boolean) => {
      const sessionId = sessionIdRef.current;
<<<<<<< HEAD
      const shown = pendingRef.current;
      if (!sessionId || !shown) return;
=======
      if (!sessionId || !pendingRef.current) return;
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
      const { turn, signal } = beginTurn();
      setPendingConfirmation(null);
      setState("thinking");
      try {
<<<<<<< HEAD
        // The answer names the exact prompt on screen: the server applies it only to that call.
        const result = await confirmAction(sessionId, approve, signal, shown.call_id);
=======
        const result = await confirmAction(sessionId, approve, signal);
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
        if (turn !== turnRef.current) return;
        await handleResult(result, false, turn, signal);
      } catch (err) {
        if (isAbortError(err) || turn !== turnRef.current) return;
        reportError(err, "Something went wrong.");
      }
    },
    [beginTurn, handleResult, reportError]
  );

  const stopListeningAndSend = useCallback(async () => {
<<<<<<< HEAD
    const submittedAt = submissionTimestamp(); // the user finished speaking now, not after transcription
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
    const blob = await recorder.stop();
    controller.setLevel(0);
    if (!blob) {
      setState("idle");
      return;
    }

    setState("processing");
    const { turn, signal } = beginTurn();
    try {
      const text = await transcribeAudio(blob, signal);
      if (turn !== turnRef.current) return;
      console.info("[ALFRED] Sending STT result to /api/chat:", text);
<<<<<<< HEAD
      const entryId = appendLedger("user", text, undefined, submittedAt);
      await runTurn(text, true, [], [], submittedAt, entryId);
=======
      appendLedger("user", text);
      await runTurn(text, true);
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
    } catch (err) {
      if (isAbortError(err) || turn !== turnRef.current) return;
      if (err instanceof ApiError && err.status === 422) {
        // "No speech detected": a false trigger or a cough, not an error worth a banner.
        setState("idle");
        return;
      }
      reportError(err, "Transcription failed.");
    }
  }, [appendLedger, beginTurn, controller, recorder, reportError, runTurn]);

  useEffect(() => {
    finishListeningRef.current = stopListeningAndSend;
  }, [stopListeningAndSend]);

  /**
   * Stop whatever is happening: microphone, speech playback and requests in flight.
   * A pending confirmation is dropped (declined) -- cancelling can never approve anything.
   * Returns true if there was something to cancel.
   */
  const cancelInteraction = useCallback((): boolean => {
    const hadPending = pendingRef.current !== null;
    const wasBusy = state !== "idle";
    if (!hadPending && !wasBusy) return false;

    turnRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    recorder.cancel();
    stopSpeakingRef.current?.();
    controller.setLevel(0);

    if (hadPending) {
      const sessionId = sessionIdRef.current;
      setPendingConfirmation(null);
      setActivity((prev) =>
        prev.map((e) => (e.status === "waiting" ? { ...e, status: "failed", approval: "declined", detail: "Cancelled" } : e))
      );
      appendLedger("system", "Cancelled. Nothing was changed.");
      if (sessionId) void cancelPending(sessionId).catch(() => {});
    }
    if (state === "thinking") {
      // Phase 7: the request in flight may be operating the computer; stop that on the server too.
      void cancelComputerActions()
        .then((result) => {
          if (!result.cancelled) return;
<<<<<<< HEAD
          const seenAt = new Date().toISOString();
          setActivity((prev) => applyTrace(prev, result.trace, `cancel-${turnRef.current}`, seenAt));
=======
          setActivity((prev) => applyTrace(prev, result.trace, `cancel-${turnRef.current}`));
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
          appendLedger("system", "Cancelled. Computer actions were stopped.");
        })
        .catch(() => {});
    }
    setErrorMessage(null);
    setState("idle");
    return true;
  }, [appendLedger, controller, recorder, state]);

  const sendTextMessage = useCallback(
    async (message: string, images: SentImage[] = []) => {
      if (!message.trim() && images.length === 0) return;
<<<<<<< HEAD
      const submittedAt = submissionTimestamp();
      const entryId = appendLedger("user", message, images.map(({ previewUrl, name }) => ({ url: previewUrl, name })), submittedAt);
      await runTurn(message, false, images.map((image) => image.id), [], submittedAt, entryId);
=======
      appendLedger("user", message, images.map(({ previewUrl, name }) => ({ url: previewUrl, name })));
      await runTurn(message, false, images.map((image) => image.id));
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
    },
    [appendLedger, runTurn]
  );

  /** The Workspace "Ask" button: ALFRED describes that image; follow-ups (typed or spoken) keep it in view. */
  const askAboutWorkspaceImage = useCallback(
    async (image: { id: string; name: string; url: string }) => {
<<<<<<< HEAD
      const submittedAt = submissionTimestamp();
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
      let preview: LedgerImage[] | undefined;
      try {
        // A local copy for the history, so the thumbnail survives the image leaving the Workspace.
        const response = await fetch(image.url);
        if (response.ok) preview = [{ url: URL.createObjectURL(await response.blob()), name: image.name }];
      } catch {
        /* the history shows the name instead */
      }
<<<<<<< HEAD
      const entryId = appendLedger("user", preview ? "" : `(${image.name})`, preview, submittedAt);
      await runTurn("", false, [], [image.id], submittedAt, entryId);
=======
      appendLedger("user", preview ? "" : `(${image.name})`, preview);
      await runTurn("", false, [], [image.id]);
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
    },
    [appendLedger, runTurn]
  );

  const confirmPendingTool = useCallback(() => answerPending(true), [answerPending]);
  const declinePendingTool = useCallback(() => answerPending(false), [answerPending]);

  const dismissError = useCallback(() => {
    setErrorMessage(null);
    setState("idle");
  }, []);

  return {
    state,
    ledger,
    trace,
    activity,
    recallKey,
    errorMessage,
    pendingConfirmation,
    refreshKey,
    startListening,
    stopListeningAndSend,
    cancelInteraction,
    sendTextMessage,
    askAboutWorkspaceImage,
<<<<<<< HEAD
    announceScheduled,
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
    confirmPendingTool,
    declinePendingTool,
    dismissError,
  };
}
