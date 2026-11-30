import { useEffect, useRef, useState } from "react";
import { API_BASE_URL } from "../config/api";
import {
  registerDadiAudioElement,
  startMicCapture,
  stopDadiAudio,
  stopMicCapture,
} from "../services/audioEngine";
import { createTurnQueue } from "../services/turnQueue";
import TapFallback from "./TapFallback";

function createSessionId() {
  return window.crypto?.randomUUID?.() || `session-${Date.now()}`;
}

function clearLegacySessionId() {
  for (const storageName of ["sessionStorage", "localStorage"]) {
    try {
      window[storageName]?.removeItem("rasoi-session-id");
    } catch (error) {
      console.error(`Could not clear the legacy session key from ${storageName}.`, error);
    }
  }
}

function sendWipeBeacon(sessionId) {
  const url = `${API_BASE_URL}/api/wipe/${encodeURIComponent(sessionId)}`;
  if (
    typeof navigator.sendBeacon === "function"
    && navigator.sendBeacon(url, new Blob([], { type: "text/plain" }))
  ) {
    return;
  }
  fetch(url, { method: "POST", keepalive: true }).catch((error) => {
    console.error("Could not send the session wipe beacon.", error);
  });
}

export default function CoverView({
  fallbackOpen = false,
  onMicrophoneUnavailable,
  onDismissFallback,
}) {
  const [sessionId, setSessionId] = useState(createSessionId);
  const [text, setText] = useState("");
  const [reply, setReply] = useState("");
  const [steps, setSteps] = useState([]);
  const [dishTitle, setDishTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [listening, setListening] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [locationConsented, setLocationConsented] = useState(false);
  const [location, setLocation] = useState(null);
  const [notice, setNotice] = useState("");
  const captureRef = useRef(null);
  const audioRef = useRef(null);
  const fillerTimerRef = useRef(null);
  const discardRecordingRef = useRef(false);
  const pendingTurnsRef = useRef(createTurnQueue());
  const pendingWipesRef = useRef(new Set());
  const flushingQueueRef = useRef(false);
  const flushRequestedRef = useRef(false);
  const sessionActiveRef = useRef(false);
  const flushQueuedTurnsRef = useRef(null);
  const activeRequestsRef = useRef(new Map());
  const activeSessionIdRef = useRef(sessionId);
  activeSessionIdRef.current = sessionId;

  useEffect(() => {
    registerDadiAudioElement(audioRef.current);
    function onOnline() {
      flushQueuedTurnsRef.current?.();
    }
    function onPageHide() {
      pendingTurnsRef.current.clear();
      pendingWipesRef.current.forEach(sendWipeBeacon);
      if (sessionActiveRef.current) sendWipeBeacon(sessionId);
    }
    window.addEventListener("online", onOnline);
    window.addEventListener("pagehide", onPageHide);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("pagehide", onPageHide);
      discardRecordingRef.current = true;
      window.clearTimeout(fillerTimerRef.current);
      stopDadiAudio();
      stopMicCapture().catch((error) => console.error("Could not stop microphone.", error));
      registerDadiAudioElement(null);
    };
  }, [sessionId]);

  function speakInBrowser(textToSpeak) {
    if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) return false;
    window.speechSynthesis.cancel();
    const utterance = new window.SpeechSynthesisUtterance(textToSpeak);
    utterance.lang = "en-IN";
    window.speechSynthesis.speak(utterance);
    return true;
  }

  function playDadiAudio(source, fallbackText = "") {
    const audio = audioRef.current;
    if (!audio || !source) return;
    stopDadiAudio();
    let fallbackStarted = false;
    const handlePlaybackError = (error) => {
      if (fallbackStarted) return;
      fallbackStarted = true;
      audio.onerror = null;
      if (fallbackText && speakInBrowser(fallbackText)) return;
      console.error("Could not play Dadi audio.", error);
    };
    audio.onerror = handlePlaybackError;
    audio.src = source;
    audio.play().catch(handlePlaybackError);
  }

  function trackSessionRequest(requestSessionId, request) {
    let requests = activeRequestsRef.current.get(requestSessionId);
    if (!requests) {
      requests = new Set();
      activeRequestsRef.current.set(requestSessionId, requests);
    }
    const pending = Promise.resolve().then(request);
    requests.add(pending);
    pending.finally(() => {
      requests.delete(pending);
      if (requests.size === 0) activeRequestsRef.current.delete(requestSessionId);
    }).catch(() => {});
    return pending;
  }

  async function sendTextTurn(payload) {
    return trackSessionRequest(payload.session_id, async () => {
      const response = await fetch(`${API_BASE_URL}/api/turn`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!response.ok) throw new Error(`Turn request failed (${response.status}).`);
      return response.json();
    });
  }

  function showTextTurn(data, transcript, responseSessionId) {
    if (responseSessionId !== activeSessionIdRef.current) return;
    setReply(data.dadi_reply_text);
    setSteps(data.recipe_steps);
    setDishTitle(transcript);
    setText("");
    setNotice("");
    sessionActiveRef.current = true;
    if (data.audio_base64) {
      playDadiAudio(`data:audio/mpeg;base64,${data.audio_base64}`);
    }
  }

  async function flushQueuedTurns() {
    if (!navigator.onLine) return;
    if (flushingQueueRef.current) {
      flushRequestedRef.current = true;
      return;
    }
    if (pendingTurnsRef.current.size === 0 && pendingWipesRef.current.size === 0) return;
    flushingQueueRef.current = true;
    const flushSessionId = activeSessionIdRef.current;
    setBusy(true);
    try {
      for (const queuedSessionId of [...pendingWipesRef.current]) {
        const activeRequests = activeRequestsRef.current.get(queuedSessionId);
        if (activeRequests?.size) await Promise.allSettled([...activeRequests]);
        const response = await fetch(
          `${API_BASE_URL}/api/wipe/${encodeURIComponent(queuedSessionId)}`,
          { method: "POST" },
        );
        if (!response.ok) throw new Error(`Session wipe failed (${response.status}).`);
        pendingWipesRef.current.delete(queuedSessionId);
      }

      const hadQueuedTurns = pendingTurnsRef.current.size > 0;
      await pendingTurnsRef.current.flush(async (payload) => {
        if (payload.kind === "audio") {
          const data = await sendAudioTurn(payload);
          showAudioTurn(data, payload.session_id);
          return;
        }
        const data = await sendTextTurn(payload);
        showTextTurn(data, payload.transcript, payload.session_id);
      });
      if (hadQueuedTurns && flushSessionId === activeSessionIdRef.current) {
        setNotice("Connection restored. Your saved recipe request was sent.");
      }
    } catch (error) {
      console.error("Could not flush queued requests.", error);
      if (flushSessionId === activeSessionIdRef.current) {
        setNotice("Connection returned, but Dadi couldn't send the saved request yet.");
      }
    } finally {
      flushingQueueRef.current = false;
      setBusy(false);
      if (flushRequestedRef.current) {
        flushRequestedRef.current = false;
        queueMicrotask(() => flushQueuedTurnsRef.current?.());
      }
    }
  }
  flushQueuedTurnsRef.current = flushQueuedTurns;

  async function submitTurn(transcript = text) {
    const cleanTranscript = transcript.trim();
    if (!cleanTranscript || busy) return;
    const payload = {
      session_id: sessionId,
      transcript: cleanTranscript,
      stress_score: 18,
      location,
      location_consented: locationConsented,
    };
    if (!navigator.onLine) {
      pendingTurnsRef.current.enqueue(payload);
      setText("");
      setNotice("Connection lost. Your request is saved in memory and will send when you reconnect.");
      return;
    }

    setBusy(true);
    setNotice("");
    try {
      const data = await sendTextTurn(payload);
      showTextTurn(data, cleanTranscript, payload.session_id);
    } catch (error) {
      console.error("Could not send recipe request.", error);
      if (payload.session_id !== activeSessionIdRef.current) return;
      if (!navigator.onLine) {
        pendingTurnsRef.current.enqueue(payload);
        setText("");
        setNotice("Connection lost. Your request is saved in memory and will send when you reconnect.");
      } else {
        setNotice("Dadi couldn't answer just now. Please try again.");
      }
    } finally {
      setBusy(false);
    }
  }

  function createAudioPayload(recording) {
    return {
      kind: "audio",
      session_id: sessionId,
      blob: recording.blob,
      duration_seconds: recording.durationSeconds,
      metrics: recording.metrics,
      location: locationConsented ? location : null,
    };
  }

  async function sendAudioTurn(payload) {
    fillerTimerRef.current = window.setTimeout(() => {
      playDadiAudio(
        "/audio/filler_tadka.mp3",
        "Ek minute beta, let the tadka splutter properly...",
      );
    }, 3000);
    try {
      return await trackSessionRequest(payload.session_id, async () => {
        const formData = new FormData();
        const filename = payload.blob.type.includes("webm") ? "turn.webm" : "turn.audio";
        formData.append("audio", payload.blob, filename);
        formData.append("session_id", payload.session_id);
        formData.append("stress_score", String(payload.metrics.stressScore));
        formData.append("duration_seconds", String(payload.duration_seconds));
        formData.append("rms_jitter", String(payload.metrics.rmsJitter));
        formData.append("pause_ratio", String(payload.metrics.pauseRatio));
        if (payload.location) {
          formData.append("lat", String(payload.location.lat));
          formData.append("lng", String(payload.location.lng));
        }

        const response = await fetch(`${API_BASE_URL}/api/audio-turn`, {
          method: "POST",
          body: formData,
        });
        if (!response.ok) {
          const errorData = await response.json().catch(() => ({}));
          throw new Error(errorData.detail || `Audio turn failed (${response.status}).`);
        }
        return response.json();
      });
    } finally {
      window.clearTimeout(fillerTimerRef.current);
    }
  }

  function showAudioTurn(data, responseSessionId) {
    if (responseSessionId !== activeSessionIdRef.current) return;
    if (data.needs_reprompt) {
      setReply("");
      setSteps([]);
      setDishTitle("");
      setNotice(data.dadi_reply_text);
      if (data.audio_base64) {
        playDadiAudio(`data:audio/mpeg;base64,${data.audio_base64}`);
      } else {
        playDadiAudio(
          "/audio/noisy_cooker.mp3",
          "The pressure cooker is loud today beta, tell me that ingredient once more.",
        );
      }
    } else {
      setReply(data.dadi_reply_text);
      setSteps(data.recipe_steps);
      setDishTitle(data.transcript);
      setNotice("");
      sessionActiveRef.current = true;
      if (data.audio_base64) {
        playDadiAudio(`data:audio/mpeg;base64,${data.audio_base64}`);
      }
    }
  }

  async function submitAudioTurn(recording) {
    if (busy) return;
    const payload = createAudioPayload(recording);
    if (!navigator.onLine) {
      pendingTurnsRef.current.enqueue(payload);
      setNotice("Connection lost. Your recording is saved in memory and will send when you reconnect.");
      return;
    }
    setBusy(true);
    setNotice("");
    try {
      const data = await sendAudioTurn(payload);
      showAudioTurn(data, payload.session_id);
    } catch (error) {
      console.error("Could not send audio turn.", error);
      if (payload.session_id !== activeSessionIdRef.current) return;
      if (!navigator.onLine) {
        pendingTurnsRef.current.enqueue(payload);
        setNotice("Connection lost. Your recording is saved in memory and will send when you reconnect.");
      } else {
        setNotice("Dadi couldn't hear that recording clearly. Please try again.");
      }
    } finally {
      window.clearTimeout(fillerTimerRef.current);
      setBusy(false);
    }
  }

  async function toggleMic() {
    if (listening) {
      captureRef.current?.stop();
      return;
    }
    try {
      const capture = await startMicCapture();
      captureRef.current = capture;
      discardRecordingRef.current = false;
      setListening(true);
      setNotice("Listening… recording stops after 1.2 seconds of silence.");
      capture.finished.then(async (recording) => {
        captureRef.current = null;
        setListening(false);
        if (discardRecordingRef.current) {
          discardRecordingRef.current = false;
          return;
        }
        if (!recording.speechDetected || !recording.blob.size) {
          setNotice("No speech detected. Try again or type your recipe request.");
          return;
        }
        await submitAudioTurn(recording);
      }).catch((error) => {
        captureRef.current = null;
        setListening(false);
        console.error("Microphone recording failed.", error);
        onMicrophoneUnavailable?.();
        setNotice("Microphone isn't available. Choose a recipe suggestion below or type your request.");
      });
    } catch (error) {
      console.error("Microphone access failed.", error);
      onMicrophoneUnavailable?.();
      setNotice("Microphone isn't available. Choose a recipe suggestion below or type your request.");
    }
  }

  async function clearRecipe() {
    const clearedSessionId = sessionId;
    const nextSessionId = createSessionId();
    activeSessionIdRef.current = nextSessionId;
    discardRecordingRef.current = true;
    pendingTurnsRef.current.clear();
    window.clearTimeout(fillerTimerRef.current);
    stopDadiAudio();
    clearLegacySessionId();
    sessionActiveRef.current = false;
    setSessionId(nextSessionId);
    setReply("");
    setSteps([]);
    setDishTitle("");
    setText("");
    setBusy(false);
    setListening(false);
    setLocation(null);
    setLocationConsented(false);
    setSettingsOpen(false);
    onDismissFallback?.();

    try {
      await stopMicCapture();
      captureRef.current = null;
    } catch (error) {
      console.error("Could not stop microphone during clear.", error);
    } finally {
      captureRef.current = null;
    }

    try {
      if (!navigator.onLine) throw new Error("Browser is offline.");
      const activeRequests = activeRequestsRef.current.get(clearedSessionId);
      if (activeRequests?.size) await Promise.allSettled([...activeRequests]);
      const response = await fetch(
        `${API_BASE_URL}/api/wipe/${encodeURIComponent(clearedSessionId)}`,
        { method: "POST", keepalive: true },
      );
      if (!response.ok) throw new Error(`Session wipe failed (${response.status}).`);
      pendingWipesRef.current.delete(clearedSessionId);
      setNotice("Recipe cleared.");
    } catch (error) {
      console.error("Could not confirm session wipe.", error);
      pendingWipesRef.current.add(clearedSessionId);
      setNotice("Recipe cleared here. Server cleanup will retry when the connection returns.");
    }
  }

  function updateLocationConsent(checked) {
    setLocationConsented(checked);
    if (!checked) {
      setLocation(null);
      return;
    }
    if (!navigator.geolocation) {
      setNotice("Location isn't available here. The recipe will still work.");
      setLocationConsented(false);
      return;
    }
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => setLocation({ lat: coords.latitude, lng: coords.longitude }),
      (error) => {
        console.warn("Location was not shared.", error);
        setNotice("Location wasn't shared. The recipe will still work.");
        setLocationConsented(false);
      },
      { timeout: 8000 },
    );
  }

  return (
    <main className="min-h-screen bg-cream px-5 pb-12 pt-24 text-charcoal sm:px-8">
      <div className="mx-auto max-w-3xl">
        <header className="mb-12 text-center">
          <div className="mx-auto mb-4 grid h-16 w-16 place-items-center rounded-full bg-[#F0E2D0] text-3xl" aria-hidden="true">🥣</div>
          <p className="text-sm font-semibold uppercase tracking-[0.22em] text-terracotta">Rasoi Radio</p>
          <h1 className="mt-3 font-serif text-4xl font-semibold sm:text-5xl">A little kitchen company</h1>
          <p className="mx-auto mt-4 max-w-md leading-7 text-stone-600">Pull up a stool, dear. Tell Dadi what you feel like cooking today.</p>
          <button
            type="button"
            aria-label="Kitchen Preferences"
            onClick={() => setSettingsOpen(true)}
            className="mt-4 rounded-full p-2 text-lg text-stone-500 transition hover:bg-[#F0E2D0] hover:text-charcoal"
          >
            ⚙
          </button>
        </header>

        <section className="rounded-[2rem] border border-[#E9DFD2] bg-white/80 p-6 shadow-[0_16px_50px_rgba(80,57,38,0.07)] sm:p-9">
          <button
            type="button"
            onClick={toggleMic}
            className={`flex w-full items-center justify-center gap-3 rounded-2xl px-6 py-5 text-lg font-semibold text-white shadow-sm transition hover:-translate-y-0.5 ${listening ? "animate-pulse bg-[#9B5B36]" : "bg-terracotta hover:bg-[#C65D20]"}`}
          >
            <span aria-hidden="true">{listening ? "Ⅱ" : "🎙️"}</span>
            {listening ? "Finish talking to Dadi" : "Talk to Dadi"}
          </button>
          <p className="mt-3 text-center text-xs text-stone-500">Or type a recipe question below</p>
          <form onSubmit={(event) => { event.preventDefault(); submitTurn(); }} className="mt-5">
            <label htmlFor="recipe-request" className="sr-only">What would you like to cook?</label>
            <textarea
              id="recipe-request"
              value={text}
              onChange={(event) => setText(event.target.value)}
              placeholder="What are we making today?"
              rows={3}
              className="w-full resize-none rounded-2xl border border-[#E5D9CA] bg-[#FFFDFA] p-4 leading-6 outline-none transition focus:border-terracotta focus:ring-2 focus:ring-terracotta/15"
            />
            <button disabled={busy || !text.trim()} className="mt-3 w-full rounded-xl bg-[#F2E8DC] px-5 py-3 font-semibold text-[#674832] transition hover:bg-[#E9D9C6] disabled:cursor-not-allowed disabled:opacity-50">
              {busy ? "Dadi is thinking…" : "Ask Dadi"}
            </button>
          </form>
          {notice && <p role="status" className="mt-4 text-center text-sm text-stone-600">{notice}</p>}
          <div className="mt-4 text-center">
            <button
              type="button"
              onClick={clearRecipe}
              className="rounded-full px-4 py-2 text-sm text-stone-500 transition hover:bg-[#F2E8DC] hover:text-charcoal"
            >
              Clear Recipe
            </button>
          </div>
        </section>

        {(reply || steps.length > 0) && (
          <section className="mt-7 rounded-[2rem] border border-[#E9DFD2] bg-[#F3E9DC] p-6 sm:p-8">
            <div>
              <p className="text-xs font-semibold uppercase tracking-[0.18em] text-terracotta">From Dadi's kitchen</p>
              <h2 className="mt-2 font-serif text-2xl font-semibold">{dishTitle || "Today's recipe"}</h2>
            </div>
            {reply && <p className="mt-5 leading-7 text-stone-700">{reply}</p>}
            {steps.length > 0 && <ol className="mt-4 list-inside list-decimal space-y-2 text-stone-700">{steps.map((step, index) => <li key={`${index}-${step}`}>{step}</li>)}</ol>}
          </section>
        )}

        <footer className="mt-8 text-center text-xs text-stone-400">Made with warmth, one recipe at a time.</footer>
      </div>

      {settingsOpen && (
        <div className="fixed inset-0 z-30 grid place-items-center bg-charcoal/35 p-4" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setSettingsOpen(false); }}>
          <section role="dialog" aria-modal="true" aria-labelledby="settings-title" className="w-full max-w-md rounded-3xl bg-cream p-7 shadow-2xl">
            <div className="flex items-center justify-between gap-4">
              <h2 id="settings-title" className="font-serif text-2xl font-semibold">Kitchen Preferences</h2>
              <button onClick={() => setSettingsOpen(false)} aria-label="Close settings" className="rounded-full px-3 py-1 text-xl text-stone-500 hover:bg-stone-200">×</button>
            </div>
            <label className="mt-6 flex cursor-pointer items-start gap-3 rounded-2xl bg-white/70 p-4">
              <input type="checkbox" checked={locationConsented} onChange={(event) => updateLocationConsent(event.target.checked)} className="mt-1 accent-terracotta" />
              <span>
                <span className="block font-medium">Check local sabji mandi ingredient availability</span>
                <span className="mt-1 block text-sm leading-5 text-stone-500">Share approximate location to tailor ingredient suggestions. This is optional.</span>
              </span>
            </label>
            {location && <p className="mt-3 text-xs text-stone-500">Location is ready to share for this session.</p>}
            <button onClick={() => setSettingsOpen(false)} className="mt-6 w-full rounded-xl bg-terracotta px-4 py-3 font-semibold text-white hover:bg-[#C65D20]">Done</button>
          </section>
        </div>
      )}
      <audio ref={audioRef} hidden />
      <TapFallback
        open={fallbackOpen}
        onSelect={(phrase) => {
          onDismissFallback?.();
          submitTurn(phrase);
        }}
      />
    </main>
  );
}
