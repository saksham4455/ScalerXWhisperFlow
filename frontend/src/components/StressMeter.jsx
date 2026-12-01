function MetricBar({ label, value, display }) {
  const width = Math.max(0, Math.min(100, value));
  return (
    <div>
      <div className="mb-1 flex justify-between text-xs text-slate-400">
        <span>{label}</span>
        <span className="font-mono text-slate-300">{display}</span>
      </div>
      <div
        className="h-1.5 overflow-hidden rounded-full bg-slate-700"
        role="meter"
        aria-label={label}
        aria-valuemin="0"
        aria-valuemax="100"
        aria-valuenow={Math.round(width)}
      >
        <div
          className="h-full rounded-full bg-gradient-to-r from-emerald-400 via-amber-300 to-rose-500 transition-all"
          style={{ width: `${width}%` }}
        />
      </div>
    </div>
  );
}

export default function StressMeter({ acoustic }) {
  const stress = acoustic?.stress_score ?? 0;
  const jitter = acoustic?.rms_jitter ?? 0;
  const pace = acoustic?.words_per_sec ?? 0;
  const hesitation = acoustic?.pause_ratio ?? 0;

  return (
    <section className="rounded-2xl border border-slate-700 bg-slate-800/70 p-5">
      <div className="flex items-center justify-between">
        <h2 className="font-semibold">Acoustic stress telemetry</h2>
        <span className="text-2xl font-semibold tabular-nums">
          {acoustic ? stress : "—"}
          <span className="ml-1 text-sm font-normal text-slate-400">/ 100</span>
        </span>
      </div>
      <div className="mt-4 space-y-3">
        <MetricBar label="Overall stress" value={stress} display={`${stress}/100`} />
        <MetricBar
          label="RMS tremor"
          value={jitter * 500}
          display={jitter.toFixed(3)}
        />
        <MetricBar
          label="Speaking pace"
          value={pace * 25}
          display={`${pace.toFixed(2)} words/s`}
        />
        <MetricBar
          label="Hesitation ratio"
          value={hesitation * 100}
          display={`${Math.round(hesitation * 100)}%`}
        />
      </div>
      <p className="mt-3 text-xs text-slate-400">
        Acoustic signals are approximate and are not a clinical assessment.
      </p>
    </section>
  );
}
