import { useEffect, useMemo, useState } from "react";
import { API_BASE_URL } from "../config/api";
import { getStressScore, startMicCapture, stopMicCapture } from "../services/audioEngine";
import TapFallback from "./TapFallback";

function getSessionId() {
  const existing = window.sessionStorage.getItem("rasoi-session-id");
  if (existing) return existing;
  const id = window.crypto?.randomUUID?.() || `session-${Date.now()}`;
  window.sessionStorage.setItem("rasoi-session-id", id);
  return id;
}

export default function CoverView({ fallbackOpen = false }) {
  const sessionId = useMemo(getSessionId, []);
  const [text, setText] = useState("");
  const [reply, setReply] = useState("");
  const [steps, setSteps] = useState([]);
  const [busy, setBusy] = useState(false);
  const [listening, setListening] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [locationConsented, setLocationConsented] = useState(false);
  const [location, setLocation] = useState(null);
  const [notice, setNotice] = useState("");

  useEffect(() => () => {
    stopMicCapture().catch((error) => console.error("Could not stop microphone.", error));
  }, []);

  async function submitTurn(transcript = text) {
    const cleanTranscript = transcript.trim();
    if (!cleanTranscript || busy) return;
    setBusy(true);
    setNotice("");
    try {
      const response = await fetch(`${API_BASE_URL}/api/turn`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: sessionId,
          transcript: cleanTranscript,
          stress_score: 18,
          location,
          location_consented: locationConsented,
        }),
      });
      if (!response.ok) throw new Error(`Turn request failed (${response.status}).`);
      const data = await response.json();
      setReply(data.dadi_reply_text);
      setSteps(data.recipe_steps);
      setText("");
    } catch (error) {
      setNotice(error.message || "Couldn't reach Dadi just now. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  async function toggleMic() {
    if (listening) {
      await stopMicCapture();
      setListening(false);
      setNotice("Microphone demo stopped. You can type a recipe request below.");
      return;
    }
    try {
      const { analyser } = await startMicCapture();
      const samples = new Float32Array(analyser.fftSize);
      analyser.getFloatTimeDomainData(samples);
      const score = getStressScore(samples);
      setListening(true);
      setNotice(`Listening demo is ready (sample stress score: ${score}). Type your request to continue.`);
    } catch (error) {
      setNotice(error.message || "Microphone permission was not available.");
    }
  }

  async function clearRecipe() {
    try {
      const response = await fetch(`${API_BASE_URL}/api/wipe/${encodeURIComponent(sessionId)}`, {
        method: "POST",
      });
      if (!response.ok) throw new Error(`Could not clear this recipe (${response.status}).`);
      setReply("");
      setSteps([]);
      setText("");
      setNotice("Recipe cleared.");
    } catch (error) {
      setNotice(error.message);
    }
  }

  function updateLocationConsent(checked) {
    setLocationConsented(checked);
    if (!checked) {
      setLocation(null);
      return;
    }
    if (!navigator.geolocation) {
      setNotice("Location is not available in this browser.");
      setLocationConsented(false);
      return;
    }
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => setLocation({ lat: coords.latitude, lng: coords.longitude }),
      (error) => {
        setNotice(`Location wasn't shared: ${error.message}`);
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
          <button onClick={() => setSettingsOpen(true)} className="mt-4 text-sm text-stone-500 underline decoration-stone-300 underline-offset-4 hover:text-charcoal">
            Kitchen settings
          </button>
        </header>

        <section className="rounded-[2rem] border border-[#E9DFD2] bg-white/80 p-6 shadow-[0_16px_50px_rgba(80,57,38,0.07)] sm:p-9">
          <button
            type="button"
            onClick={toggleMic}
            className={`flex w-full items-center justify-center gap-3 rounded-2xl px-6 py-5 text-lg font-semibold text-white shadow-sm transition hover:-translate-y-0.5 ${listening ? "bg-[#9B5B36]" : "bg-terracotta hover:bg-[#C65D20]"}`}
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
        </section>

        {(reply || steps.length > 0) && (
          <section className="mt-7 rounded-[2rem] border border-[#E9DFD2] bg-[#F3E9DC] p-6 sm:p-8">
            <div className="flex items-start justify-between gap-4">
              <div>
                <p className="text-xs font-semibold uppercase tracking-[0.18em] text-terracotta">From Dadi's kitchen</p>
                <h2 className="mt-2 font-serif text-2xl font-semibold">Today's recipe</h2>
              </div>
              <button onClick={clearRecipe} className="shrink-0 rounded-full border border-[#D8C8B6] px-4 py-2 text-sm text-stone-600 hover:bg-white/60">Clear Recipe</button>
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
              <h2 id="settings-title" className="font-serif text-2xl font-semibold">Kitchen settings</h2>
              <button onClick={() => setSettingsOpen(false)} aria-label="Close settings" className="rounded-full px-3 py-1 text-xl text-stone-500 hover:bg-stone-200">×</button>
            </div>
            <label className="mt-6 flex cursor-pointer items-start gap-3 rounded-2xl bg-white/70 p-4">
              <input type="checkbox" checked={locationConsented} onChange={(event) => updateLocationConsent(event.target.checked)} className="mt-1 accent-terracotta" />
              <span>
                <span className="block font-medium">Local mandi ingredient availability</span>
                <span className="mt-1 block text-sm leading-5 text-stone-500">Share approximate location to tailor ingredient suggestions. This is optional.</span>
              </span>
            </label>
            {location && <p className="mt-3 text-xs text-stone-500">Location is ready to share for this session.</p>}
            <button onClick={() => setSettingsOpen(false)} className="mt-6 w-full rounded-xl bg-terracotta px-4 py-3 font-semibold text-white hover:bg-[#C65D20]">Done</button>
          </section>
        </div>
      )}
      <TapFallback open={fallbackOpen} onSelect={submitTurn} />
    </main>
  );
}
