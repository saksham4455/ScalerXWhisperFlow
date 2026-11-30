import { useEffect, useState } from "react";
import { Route, Routes, useLocation } from "react-router-dom";
import { API_BASE_URL } from "./config/api";
import CoverView from "./components/CoverView";
import NgoDashboard from "./components/NgoDashboard";

const HEALTH_PING_INTERVAL_MS = 5 * 60 * 1000;

function CoverExperience({ splitScreen, tapFallbackOpen, setTapFallbackOpen }) {
  return (
    <div className={splitScreen ? "grid min-h-screen grid-cols-2" : "min-h-screen"}>
      <div className={splitScreen ? "min-h-screen overflow-auto border-r border-stone-300" : ""}>
        <CoverView
          fallbackOpen={tapFallbackOpen}
          onMicrophoneUnavailable={() => setTapFallbackOpen(true)}
          onDismissFallback={() => setTapFallbackOpen(false)}
        />
      </div>
      <div
        hidden={!splitScreen}
        className={splitScreen ? "min-h-screen overflow-auto" : ""}
      >
        <NgoDashboard embedded visible={splitScreen} />
      </div>
    </div>
  );
}

export default function App() {
  const [splitScreen, setSplitScreen] = useState(false);
  const [tapFallbackOpen, setTapFallbackOpen] = useState(false);
  const location = useLocation();

  useEffect(() => {
    async function pingBackend() {
      if (document.visibilityState !== "visible") return;
      try {
        const response = await fetch(`${API_BASE_URL}/health`, { cache: "no-store" });
        if (!response.ok) {
          throw new Error(`Health check failed (${response.status}).`);
        }
      } catch (error) {
        console.error("Could not reach the backend health endpoint.", error);
      }
    }

    pingBackend();
    const interval = window.setInterval(pingBackend, HEALTH_PING_INTERVAL_MS);
    document.addEventListener("visibilitychange", pingBackend);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", pingBackend);
    };
  }, []);

  useEffect(() => {
    function onKeyDown(event) {
      if (!event.ctrlKey || !event.shiftKey || event.repeat) return;
      if (event.key.toLowerCase() === "d") {
        event.preventDefault();
        setSplitScreen((open) => !open);
      }
      if (event.key.toLowerCase() === "m") {
        event.preventDefault();
        setTapFallbackOpen((open) => !open);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => setSplitScreen(false), [location.pathname]);

  return (
    <Routes>
      <Route
        path="/"
        element={(
          <CoverExperience
            splitScreen={splitScreen}
            tapFallbackOpen={tapFallbackOpen}
            setTapFallbackOpen={setTapFallbackOpen}
          />
        )}
      />
      <Route path="/ngo" element={<NgoDashboard />} />
      <Route
        path="*"
        element={(
          <CoverExperience
            splitScreen={splitScreen}
            tapFallbackOpen={tapFallbackOpen}
            setTapFallbackOpen={setTapFallbackOpen}
          />
        )}
      />
    </Routes>
  );
}
