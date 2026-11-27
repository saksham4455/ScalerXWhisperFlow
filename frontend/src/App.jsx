import { useEffect, useState } from "react";
import { Route, Routes, useLocation } from "react-router-dom";
import CoverView from "./components/CoverView";
import NgoDashboard from "./components/NgoDashboard";

export default function App() {
  const [splitScreen, setSplitScreen] = useState(false);
  const [tapFallbackOpen, setTapFallbackOpen] = useState(false);
  const location = useLocation();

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

  if (splitScreen) {
    return (
      <main className="grid min-h-screen grid-cols-2">
        <div className="min-h-screen overflow-auto border-r border-stone-300">
          <CoverView fallbackOpen={tapFallbackOpen} />
        </div>
        <div className="min-h-screen overflow-auto">
          <NgoDashboard embedded />
        </div>
      </main>
    );
  }

  return (
    <Routes>
      <Route path="/" element={<CoverView fallbackOpen={tapFallbackOpen} />} />
      <Route path="/ngo" element={<NgoDashboard />} />
      <Route path="*" element={<CoverView fallbackOpen={tapFallbackOpen} />} />
    </Routes>
  );
}
