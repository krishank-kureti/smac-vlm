import { X } from "lucide-react";
import { useMemo, useState } from "react";
import type { Priority } from "../types/api";

interface BulkAddModalProps {
  wishlistName: string;
  onClose: () => void;
  onSubmit: (payload: {
    raw_text: string;
    category: string | null;
    priority: Priority;
  }) => Promise<void>;
}

const CATEGORIES = [
  "",
  "bourbon",
  "scotch",
  "whiskey",
  "rye",
  "wine",
  "champagne",
  "tequila",
  "mezcal",
  "gin",
  "rum",
  "cognac",
  "liqueur",
];

export function BulkAddModal({ wishlistName, onClose, onSubmit }: BulkAddModalProps) {
  const [rawText, setRawText] = useState("");
  const [category, setCategory] = useState("");
  const [priority, setPriority] = useState<Priority>("medium");
  const [submitting, setSubmitting] = useState(false);

  const parsedLines = useMemo(() => {
    return rawText
      .split(/\r?\n/)
      .map((line) => line.replace(/^\s*(?:[-*•]+|\d+[.)])\s*/, "").trim())
      .filter(Boolean);
  }, [rawText]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (parsedLines.length === 0) return;
    setSubmitting(true);
    try {
      await onSubmit({
        raw_text: rawText,
        category: category || null,
        priority,
      });
      onClose();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg border border-[var(--border-strong)] bg-[var(--bg-surface)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-5 py-3.5">
          <div>
            <h3 className="text-sm font-medium text-[var(--ink-primary)]">Bulk Add Bottles</h3>
            <p className="text-[11px] text-[var(--ink-muted)]">
              Adding to <span className="text-[var(--ink-secondary)]">{wishlistName}</span> · one
              bottle per line
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-7 w-7 items-center justify-center border border-[var(--border-hairline)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="p-5 space-y-4">
          <textarea
            value={rawText}
            onChange={(e) => setRawText(e.target.value)}
            rows={8}
            autoFocus
            placeholder={
              "Lagavulin 16 Year Old\nBlanton's Single Barrel\nWeller Antique 107\nCaymus Cabernet Sauvignon 2021\nFortaleza Reposado"
            }
            className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3 font-mono-tabular text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)] focus:outline-none resize-y"
          />

          <div className="grid grid-cols-2 gap-3">
            <label className="space-y-1 text-xs">
              <span className="block text-[11px] uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                Default Priority
              </span>
              <select
                value={priority}
                onChange={(e) => setPriority(e.target.value as Priority)}
                className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-2 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none"
              >
                <option value="high">High</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
              </select>
            </label>

            <label className="space-y-1 text-xs">
              <span className="block text-[11px] uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                Category (optional)
              </span>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-2 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none"
              >
                {CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {c ? c.charAt(0).toUpperCase() + c.slice(1) : "Any / Unspecified"}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="flex items-center justify-between pt-2 border-t border-[var(--border-hairline)]">
            <span className="font-mono-tabular text-[11px] text-[var(--ink-muted)]">
              {parsedLines.length} {parsedLines.length === 1 ? "bottle" : "bottles"} ready
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onClose}
                className="border border-[var(--border-hairline)] px-3.5 py-2 text-xs text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting || parsedLines.length === 0}
                className="border border-[var(--border-strong)] bg-[var(--accent-ink)] px-4 py-2 text-xs font-medium text-[var(--accent-ink-fg)] hover:opacity-90 disabled:opacity-45 cursor-pointer"
              >
                {submitting ? "Adding…" : `Add ${parsedLines.length || ""}`}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}
