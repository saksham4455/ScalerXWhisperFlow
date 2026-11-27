import { useEffect, useState } from "react";
import { subscribeToNgoEvents } from "../services/socketClient";

function statusFor(state) {
  if (state === "CONFIRMED") return { label: "RED ALERT", style: "bg-rose-500/15 text-rose-300 ring-rose-400/30" };
  if (state === "CHECK_IN") return { label: "MONITORING", style: "bg-amber-400/15 text-amber-200 ring-amber-300/30" };
  return { label: "IDLE", style: "bg-slate-400/15 text-slate-300 ring-slate-300/20" };
}

export default function NgoDashboard({ embedded = false }) {
  const [events, setEvents] = useState([]);
  const [lastWipe, setLastWipe] = useState("");
  const [escalated, setEscalated] = useState(false);
  const latest = events[0];
  const status = statusFor(latest?.state);

  useEffect(() => subscribeToNgoEvents((event) => {
    if (event.event === "SESSION_WIPED") {
      setLastWipe(event.session_id);
      setEvents((current) => current.filter((entry) => entry.session_id !== event.session_id));
      return;
    }
    if (event.session_id) {
      setLastWipe("");
      setEvents((current) => [event, ...current.filter((entry) => entry.session_id !== event.session_id)].slice(0, 40));
    }
  }), []);

  return (
    <main className={`min-h-screen bg-[#111827] px-5 pb-10 pt-24 text-slate-100 sm:px-8 ${embedded ? "lg:pt-12" : ""}`}>
      <div className="mx-auto max-w-6xl">
        <header className="flex flex-wrap items-end justify-between gap-5">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.2em] text-slate-400">Rasoi Radio · Responder view</p>
            <h1 className="mt-2 text-3xl font-semibold tracking-tight">Live support dashboard</h1>
            <p className="mt-2 text-sm text-slate-400">Real-time session activity and check-in details.</p>
          </div>
          <span className={`rounded-full px-4 py-2 text-xs font-bold tracking-wider ring-1 ${status.style}`}>{status.label}</span>
        </header>

        <section className="mt-8 grid gap-5 lg:grid-cols-[1.4fr_1fr]">
          <div className="rounded-2xl border border-slate-700 bg-slate-800/70 p-5">
            <div className="flex items-center justify-between">
              <h2 className="font-semibold">Spoken vs. decoded</h2>
              <span className="text-xs text-slate-400">{events.length} recent event{events.length === 1 ? "" : "s"}</span>
            </div>
            <div className="mt-4 overflow-x-auto">
              <table className="w-full min-w-[560px] text-left text-sm">
                <thead className="border-b border-slate-700 text-xs uppercase tracking-wide text-slate-400">
                  <tr><th className="py-3 pr-4">Time</th><th className="py-3 pr-4">Spoken</th><th className="py-3 pr-4">Decoded meaning</th><th className="py-3">State</th></tr>
                </thead>
                <tbody className="divide-y divide-slate-700/70">
                  {events.map((event) => (
                    <tr key={`${event.session_id}-${event.timestamp}`} className="align-top">
                      <td className="whitespace-nowrap py-3 pr-4 text-slate-400">{new Date(event.timestamp).toLocaleTimeString()}</td>
                      <td className="max-w-[200px] py-3 pr-4 text-slate-200">{event.spoken_text}</td>
                      <td className="max-w-[220px] py-3 pr-4 text-slate-300">{event.decoded_meaning || "—"}</td>
                      <td className="whitespace-nowrap py-3 text-slate-300">{event.state}</td>
                    </tr>
                  ))}
                  {events.length === 0 && <tr><td colSpan="4" className="py-10 text-center text-slate-500">{lastWipe ? "Session cleared." : "Waiting for kitchen sessions…"}</td></tr>}
                </tbody>
              </table>
            </div>
          </div>

          <div className="space-y-5">
            <section className="rounded-2xl border border-slate-700 bg-slate-800/70 p-5">
              <div className="flex items-center justify-between">
                <h2 className="font-semibold">Stress score</h2>
                <span className="text-2xl font-semibold tabular-nums">{latest?.stress_score ?? "—"}<span className="ml-1 text-sm font-normal text-slate-400">/ 100</span></span>
              </div>
              <div className="mt-4 h-2 overflow-hidden rounded-full bg-slate-700">
                <div className="h-full rounded-full bg-gradient-to-r from-emerald-400 via-amber-300 to-rose-500 transition-all" style={{ width: `${latest?.stress_score ?? 0}%` }} />
              </div>
              <p className="mt-3 text-xs text-slate-400">Placeholder signal only; not a clinical assessment.</p>
            </section>
            <section className="overflow-hidden rounded-2xl border border-slate-700 bg-slate-800/70">
              <div className="p-5 pb-3"><h2 className="font-semibold">Session location</h2></div>
              <div className="relative grid h-44 place-items-center bg-[#253446] text-sm text-slate-400">
                {latest?.location ? `${latest.location.lat.toFixed(3)}, ${latest.location.lng.toFixed(3)}` : "Location shared with consent only"}
                {/* TODO [TEAMMATE: MAP] Add Leaflet map and consent-aware location marker. */}
                <span className="absolute bottom-3 right-3 rounded bg-slate-900/60 px-2 py-1 text-[10px] uppercase tracking-wider">Map placeholder</span>
              </div>
            </section>
          </div>
        </section>

        <section className="mt-5 flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-700 bg-slate-800/70 p-5">
          <div>
            <h2 className="font-semibold">Additional support</h2>
            <p className="mt-1 text-sm text-slate-400">{escalated ? "Mock escalation noted for this dashboard." : "Use the mock action to record an escalation in this demo."}</p>
          </div>
          <button onClick={() => setEscalated(true)} className="rounded-xl bg-rose-600 px-5 py-3 text-sm font-semibold text-white transition hover:bg-rose-500">
            Escalate to 181 Helpline
          </button>
        </section>
      </div>
    </main>
  );
}
