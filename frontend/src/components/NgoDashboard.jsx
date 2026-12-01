import { CircleMarker, MapContainer, Popup, TileLayer, useMap } from "react-leaflet";
import { useEffect, useState } from "react";
import "leaflet/dist/leaflet.css";
import { API_BASE_URL } from "../config/api";
import { subscribeToNgoEvents } from "../services/socketClient";
import {
  addNgoEvent,
  removeNgoSessionEvents,
} from "../services/ngoEventHistory";
import StressMeter from "./StressMeter";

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

function connectionLabel(status) {
  if (status === "connected") return "● Connected";
  if (status === "connecting") return "◌ Connecting";
  if (status === "disconnected") return "○ Disconnected";
  return "○ Reconnecting";
}

function latencyValue(value) {
  return Number.isFinite(value) ? `${value} ms` : "—";
}

export default function NgoDashboard({ embedded = false, visible = true }) {
  const [events, setEvents] = useState([]);
  const [lastWipe, setLastWipe] = useState("");
  const [connectionStatus, setConnectionStatus] = useState("disconnected");
  const [dispatch, setDispatch] = useState(null);
  const [ramSessions, setRamSessions] = useState(null);
  const [healthError, setHealthError] = useState("");
  const latest = events[0];
  const currentState = latest?.current_state || latest?.state || "NORMAL";
  const status = lastWipe
    ? { label: "SESSION WIPED", style: "bg-slate-400/15 text-slate-300 ring-slate-300/20" }
    : statusFor(currentState);
  const stateProgress = currentState === "CONFIRMED" || currentState === "SAFE_ABORT"
    ? 100
    : currentState === "CHECK_IN" ? 50 : 0;

  useEffect(() => subscribeToNgoEvents((event) => {
    if (event.event === "SESSION_WIPED" || event.event_type === "SESSION_WIPED") {
      setLastWipe(event.session_id);
      setEvents((current) => removeNgoSessionEvents(current, event.session_id));
      return;
    }
    if (event.session_id) {
      setLastWipe("");
      setEvents((current) => addNgoEvent(current, event));
    }
  }, setConnectionStatus), []);

  useEffect(() => {
    let active = true;
    async function refreshHealth() {
      try {
        const response = await fetch(`${API_BASE_URL}/health`, { cache: "no-store" });
        if (!response.ok) throw new Error(`Health check failed (${response.status}).`);
        const health = await response.json();
        if (active) {
          setRamSessions(health.active_ram_sessions);
          setHealthError("");
        }
      } catch (error) {
        if (active) {
          setHealthError("Backend health unavailable.");
          console.error("Could not read backend session count.", error);
        }
      }
    }
    refreshHealth();
    const interval = window.setInterval(refreshHealth, 10000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, []);

  function recordMockDispatch() {
    const digits = new Uint16Array(1);
    window.crypto?.getRandomValues?.(digits);
    const caseNumber = digits[0] || Math.floor(Math.random() * 10000);
    setDispatch({
      caseReference: `DL-181-${String(caseNumber % 10000).padStart(4, "0")}`,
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
            <p className="mt-2 text-sm text-slate-400">RAM-only session activity and check-in details.</p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <span className={`rounded-full px-3 py-1.5 text-xs font-semibold ${connectionStatus === "connected" ? "bg-emerald-500/15 text-emerald-300" : "bg-slate-500/20 text-slate-300"}`}>
              {connectionLabel(connectionStatus)}
            </span>
            <span className={`rounded-full px-4 py-2 text-xs font-bold tracking-wider ring-1 ${status.style}`}>{status.label}</span>
          </div>
        </header>

        {currentState === "CONFIRMED" && !lastWipe && (
          <div role="status" className="mt-5 animate-pulse rounded-xl border border-rose-400/40 bg-rose-600/20 p-4 text-center font-semibold tracking-wide text-rose-100">
            CONFIRMED CHECK-IN — responder attention requested
          </div>
        )}

        <section className="mt-6 rounded-2xl border border-slate-700 bg-slate-800/70 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="font-semibold">Live session & guardrail progress</h2>
            <span className="font-mono text-xs text-slate-400">Active session: {latest?.session_id || "—"}</span>
          </div>
          <div className="mt-4 flex items-center gap-2 text-xs font-mono text-slate-400">
            <span>NORMAL</span><span aria-hidden="true">→</span>
            <span>CHECK_IN</span><span aria-hidden="true">→</span>
            <span>CONFIRMED / SAFE_ABORT</span>
          </div>
          <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-700">
            <div className="h-full rounded-full bg-gradient-to-r from-emerald-400 via-amber-300 to-rose-500 transition-all" style={{ width: `${stateProgress}%` }} />
          </div>
        </section>

        <section className="mt-6 grid gap-5 lg:grid-cols-[1.4fr_1fr]">
          <div className="rounded-2xl border border-slate-700 bg-slate-800/70 p-5">
            <div className="flex items-center justify-between">
              <h2 className="font-semibold">Spoken vs. decoded audit</h2>
              <span className="text-xs text-slate-400">{events.length} recent event{events.length === 1 ? "" : "s"}</span>
            </div>
            <div className="mt-4 overflow-x-auto">
              <table className="w-full min-w-[820px] text-left text-sm">
                <thead className="border-b border-slate-700 text-xs uppercase tracking-wide text-slate-400">
                  <tr>
                    <th className="py-3 pr-4">Time</th>
                    <th className="py-3 pr-4">Room audio (cover)</th>
                    <th className="py-3 pr-4">Decoded meaning & code</th>
                    <th className="py-3 pr-4">Confidence</th>
                    <th className="py-3 pr-4">Guardrail reason</th>
                    <th className="py-3">State</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-700/70">
                  {events.map((event) => (
                    <tr key={`${event.session_id}-${event.timestamp}`} className="align-top">
                      <td className="whitespace-nowrap py-3 pr-4 font-mono text-xs text-slate-400">{new Date(event.timestamp).toLocaleTimeString()}</td>
                      <td className="max-w-[200px] py-3 pr-4 text-slate-200">{event.spoken_text}</td>
                      <td className="max-w-[240px] py-3 pr-4 text-slate-300">
                        {event.decoded_meaning || "—"}
                        {event.matched_code && <span className="mt-1 block font-mono text-xs text-amber-200">{event.matched_code}</span>}
                      </td>
                      <td className="whitespace-nowrap py-3 pr-4 text-slate-300">{event.alert_confidence ?? event.confidence ?? 0}%</td>
                      <td className="max-w-[240px] py-3 pr-4 text-xs text-slate-400">{event.telemetry?.guardrail_note || "—"}</td>
                      <td className="whitespace-nowrap py-3 text-slate-300">{event.current_state || event.state}</td>
                    </tr>
                  ))}
                  {events.length === 0 && <tr><td colSpan="6" className="py-10 text-center text-slate-500">{lastWipe ? "Session cleared." : "Waiting for kitchen sessions…"}</td></tr>}
                </tbody>
              </table>
            </div>
          </div>

          <div className="space-y-5">
            <StressMeter acoustic={latest?.acoustic} />
            <section className="rounded-2xl border border-slate-700 bg-slate-800/70 p-5">
              <h2 className="font-semibold">Guardrail & pipeline inspector</h2>
              <p className="mt-3 min-h-10 text-sm text-slate-300">
                {latest?.telemetry?.guardrail_note || "Waiting for the first turn."}
              </p>
              <div className="mt-3 grid grid-cols-2 gap-2 font-mono text-xs">
                <span className="rounded-lg bg-slate-900/70 p-2">STT {latencyValue(latest?.telemetry?.stt_ms)}</span>
                <span className="rounded-lg bg-slate-900/70 p-2">LLM {latencyValue(latest?.telemetry?.llm_ms)}</span>
                <span className="rounded-lg bg-slate-900/70 p-2">TTS {latencyValue(latest?.telemetry?.tts_ms)}</span>
                <span className="rounded-lg bg-slate-900/70 p-2">Total {latencyValue(latest?.telemetry?.total_ms)}</span>
              </div>
              <p className="mt-3 text-xs text-slate-400">
                STT logprob: {latest?.telemetry?.stt_logprob ?? "—"}
              </p>
            </section>
          </div>
        </section>

        <section className="mt-5 grid gap-5 lg:grid-cols-2">
          <section className="overflow-hidden rounded-2xl border border-slate-700 bg-slate-800/70">
            <div className="p-5 pb-3"><h2 className="font-semibold">Responder map</h2></div>
            {latest?.location_status === "OPTED_IN" && latest.location ? (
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

          <section className="rounded-2xl border border-slate-700 bg-slate-800/70 p-5">
            <h2 className="font-semibold">Civic action & zero-trace memory</h2>
            <p className="mt-2 text-sm text-slate-400">The 181 action is a local demo card only; it does not contact the helpline.</p>
            <button onClick={recordMockDispatch} className="mt-4 rounded-xl bg-rose-600 px-5 py-3 text-sm font-semibold text-white transition hover:bg-rose-500">
              Escalate to 181 Women Helpline
            </button>
            {dispatch && (
              <div aria-live="polite" className="mt-4 rounded-xl border border-rose-400/30 bg-rose-500/10 p-4 text-sm">
                <h3 className="font-semibold text-rose-200">Mock dispatch recorded</h3>
                <p className="mt-1 font-mono text-slate-300">Case {dispatch.caseReference}</p>
                <p className="mt-1 text-xs text-slate-400">{new Date(dispatch.timestamp).toLocaleString()}</p>
              </div>
            )}
            <div className="mt-5 rounded-xl bg-slate-900/70 p-4 font-mono text-sm">
              RAM Sessions: {ramSessions ?? "—"} <span className="mx-2 text-slate-600">|</span> Disk Logs: 0
              {healthError && <p role="status" className="mt-2 text-xs text-amber-200">{healthError}</p>}
            </div>
          </section>
        </section>
      </div>
    </main>
  );
}
