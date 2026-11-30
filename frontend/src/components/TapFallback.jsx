const phrases = [
  "he won't eat without jeera",
  "the flame is too high",
  "the tadka is burning",
  "make it less spicy today",
  "two spoons of haldi",
  "sweet kheer instead",
];

export default function TapFallback({ open, onSelect }) {
  if (!open) return null;
  return (
    <aside className="fixed inset-x-0 bottom-0 z-40 border-t border-[#E4D6C6] bg-[#FFFCF7] p-4 shadow-[0_-8px_30px_rgba(48,44,41,0.12)]">
      <div className="mx-auto max-w-4xl">
        <p className="mb-3 text-sm font-semibold text-stone-600">Quick recipe ideas</p>
        <div className="flex flex-wrap gap-2">
          {phrases.map((phrase) => (
            <button key={phrase} onClick={() => onSelect(phrase)} className="rounded-full border border-[#E5D9CA] bg-white px-4 py-2 text-sm text-stone-700 transition hover:border-terracotta hover:text-terracotta">
              {phrase}
            </button>
          ))}
        </div>
      </div>
    </aside>
  );
}
