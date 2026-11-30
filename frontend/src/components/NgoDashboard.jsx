import { CircleMarker, MapContainer, Popup, TileLayer, useMap } from "react-leaflet";
import { useEffect, useState } from "react";
import "leaflet/dist/leaflet.css";
import { subscribeToNgoEvents } from "../services/socketClient";
import {
  addNgoEvent,
  removeNgoSessionEvents,
} from "../services/ngoEventHistory";

function MapResizeHandler({ visible }) {
  const map = useMap();

  useEffect(() => {
    if (!visible) return undefined;
    const frame = window.requestAnimationFrame(() => map.invalidateSize());
    return () => window.cancelAnimationFrame(frame);
  }, [map, visible]);

  return null;
}

function statusFor(state) {
  if (state === "CONFIRMED") return { label: "RED ALERT", style: "bg-rose-500/15 text-rose-300 ring-rose-400/30" };
  if (state === "CHECK_IN") return { label: "MONITORING", style: "bg-amber-400/15 text-amber-200 ring-amber-300/30" };
  if (state === "SAFE_ABORT") return { label: "CANCELLED / SAFE", style: "bg-emerald-500/15 text-emerald-300 ring-emerald-400/30" };
  return { label: "IDLE", style: "bg-slate-400/15 text-slate-300 ring-slate-300/20" };
}

export default function NgoDashboard({ embedded = false, visible = true }) {
  const [events, setEvents] = useState([]);
  const [lastWipe, setLastWipe] = useState("");
  const [connectionStatus, setConnectionStatus] = useState("disconnected");
  const [dispatch, setDispatch] = useState(null);
  const latest = events[0];
  const status = lastWipe
    ? { label: "SESSION WIPED", style: "bg-slate-400/15 text-slate-300 ring-slate-300/20" }
    : statusFor(latest?.state);

  useEffect(() => subscribeToNgoEvents((event) => {
    if (event.event === "SESSION_WIPED") {
      setLastWipe(event.session_id);
      setEvents((current) => removeNgoSessionEvents(current, event.session_id));
      return;
    }
    if (event.session_id) {
      setLastWipe("");
      setEvents((current) => addNgoEvent(current, event));
    }
  }, setConnectionStatus), []);

  function recordMockDispatch() {
    const reference = window.crypto?.randomUUID?.() || `${Date.now()}`;
    setDispatch({
      caseReference: `RR-${reference.slice(0, 8).toUpperCase()}`,
      timestamp: new Date().toISOString(),
    });
  }

  return (
    <main className={`min-h-screen bg-[#111827] px-5 pb-10 pt-24 text-slate-100 sm:px-8 ${embedded ? "lg:pt-12" : ""}`}>
      <div className="mx-auto max-w-6xl">
        <header className="flex flex-wrap items-end justify-between gap-5">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.2em] text-slate-400">Rasoi Radio · Responder view</p>
            <h1 className="mt-2 text-3xl font-semibold tracking-tight">Live support dashboard</h1>
            <p className="mt-2 text-sm text-slate-400">Real-time session activity and check-in details.</p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <span className={`rounded-full px-3 py-1.5 text-xs font-semibold ${connectionStatus === "connected" ? "bg-emerald-500/15 text-emerald-300" : "bg-slate-500/20 text-slate-300"}`}>
              {connectionStatus === "connected" ? "● Connected" : connectionStatus === "connecting" ? "◌ Connecting" : "○ Reconnecting"}
            </span>
            <span className={`rounded-full px-4 py-2 text-xs font-bold tracking-wider ring-1 ${status.style}`}>{status.label}</span>
          </div>
        </header>

        <section className="mt-8 grid gap-5 lg:grid-cols-[1.4fr_1fr]">
          <div className="rounded-2xl border border-slate-700 bg-slate-800/70 p-5">
            <div className="flex items-center justify-between">
              <h2 className="font-semibold">Spoken vs. decoded</h2>
              <span className="text-xs text-slate-400">{events.length} recent event{events.length === 1 ? "" : "s"}</span>
            </div>
            <div className="mt-4 overflow-x-auto">
              <table className="w-full min-w-[680px] text-left text-sm">
                <thead className="border-b border-slate-700 text-xs uppercase tracking-wide text-slate-400">
                  <tr><th className="py-3 pr-4">Time</th><th className="py-3 pr-4">What She Said</th><th className="py-3 pr-4">Decoded Meaning</th><th className="py-3 pr-4">Stress</th><th className="py-3">State</th></tr>
                </thead>
                <tbody className="divide-y divide-slate-700/70">
                  {events.map((event) => (
                    <tr key={`${event.session_id}-${event.timestamp}`} className="align-top">
                      <td className="whitespace-nowrap py-3 pr-4 text-slate-400">{new Date(event.timestamp).toLocaleTimeString()}</td>
                      <td className="max-w-[200px] py-3 pr-4 text-slate-200">{event.spoken_text}</td>
                      <td className="max-w-[220px] py-3 pr-4 text-slate-300">{event.decoded_meaning || "—"}</td>
                      <td className="whitespace-nowrap py-3 pr-4 text-slate-300">{event.stress_score}/100</td>
                      <td className="whitespace-nowrap py-3 text-slate-300">{event.state}</td>
                    </tr>
                  ))}
                  {events.length === 0 && <tr><td colSpan="5" className="py-10 text-center text-slate-500">{lastWipe ? "Session cleared." : "Waiting for kitchen sessions…"}</td></tr>}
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
              {latest?.location ? (
                <MapContainer
                  key={`${latest.location.lat}-${latest.location.lng}`}
                  center={[latest.location.lat, latest.location.lng]}
                  zoom={14}
                  scrollWheelZoom={false}
                  className="h-56 w-full"
                >
                  <MapResizeHandler visible={visible} />
                  <TileLayer
                    attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
                    url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
                  />
                  <CircleMarker
                    center={[latest.location.lat, latest.location.lng]}
                    radius={9}
                    pathOptions={{ color: "#fb7185", fillColor: "#fb7185", fillOpacity: 0.8 }}
                  >
                    <Popup>Location shared with consent</Popup>
                  </CircleMarker>
                </MapContainer>
              ) : (
                <div className="grid h-44 place-items-center bg-[#253446] px-4 text-center">
                  <span className="rounded-full border border-emerald-400/30 bg-emerald-500/10 px-4 py-2 text-sm text-emerald-200">
                    Location Unavailable — Safe Alias Active
                  </span>
                </div>
              )}
            </section>
          </div>
        </section>

        <section className="mt-5 flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-700 bg-slate-800/70 p-5">
          <div>
            <h2 className="font-semibold">Additional support</h2>
            <p className="mt-1 text-sm text-slate-400">Record a mock dispatch confirmation for this demo.</p>
          </div>
          <button onClick={recordMockDispatch} className="rounded-xl bg-rose-600 px-5 py-3 text-sm font-semibold text-white transition hover:bg-rose-500">
            Escalate to 181 Helpline
          </button>
        </section>
        {dispatch && (
          <section aria-live="polite" className="mt-4 rounded-xl border border-rose-400/30 bg-rose-500/10 p-4 text-sm">
            <h2 className="font-semibold text-rose-200">Mock dispatch recorded</h2>
            <p className="mt-1 text-slate-300">Case {dispatch.caseReference} · {new Date(dispatch.timestamp).toLocaleString()}</p>
            <p className="mt-1 text-xs text-slate-400">This demo does not contact the helpline.</p>
          </section>
        )}
      </div>
    </main>
  );
}
