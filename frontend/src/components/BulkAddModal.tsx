import { X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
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

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !submitting) {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, submitting]);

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
      role="dialog"
      aria-modal="true"
      aria-labelledby="bulk-add-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--spotlight-dim)] backdrop-blur-sm p-4"
      onClick={() => !submitting && onClose()}
    >
      <div
        className="w-full max-w-lg rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)] overflow-hidden animate-cellar-reveal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-[var(--border-hairline)] px-6 py-4">
          <div className="space-y-1 min-w-0">
            <h3
              id="bulk-add-title"
              className="text-base font-medium text-[var(--ink-primary)] leading-tight"
            >
              Bulk add bottles
            </h3>
            <p className="text-xs text-[var(--ink-secondary)]">
              One bottle per line into{" "}
              <span className="font-medium text-[var(--ink-primary)]">{wishlistName}</span>
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            aria-label="Close dialog"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-elevated)] text-[var(--ink-secondary)] transition-colors duration-150 ease-unslop hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] cursor-pointer disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
          >
            <X strokeWidth={1.5} className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="p-6 space-y-4">
          <div className="space-y-2">
            <label
              htmlFor="bulk-add-textarea"
              className="block text-xs font-medium text-[var(--ink-secondary)]"
            >
              Bottle list
            </label>
            <textarea
              id="bulk-add-textarea"
              value={rawText}
              onChange={(e) => setRawText(e.target.value)}
              rows={8}
              autoFocus
              placeholder={
                "Lagavulin 16 Year Old\nBlanton's Single Barrel\nWeller Antique 107\nCaymus Cabernet Sauvignon 2021\nFortaleza Reposado"
              }
              className="w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3 text-sm leading-relaxed text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] transition-colors duration-150 ease-unslop focus:border-[var(--border-strong)] focus:outline-none resize-y"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <label className="block space-y-2">
              <span className="block text-xs font-medium text-[var(--ink-secondary)]">
                Default priority
              </span>
              <select
                value={priority}
                onChange={(e) => setPriority(e.target.value as Priority)}
                className="h-10 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-sm text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none cursor-pointer"
              >
                <option value="high">High priority</option>
                <option value="medium">Medium priority</option>
                <option value="low">Low priority</option>
              </select>
            </label>

            <label className="block space-y-2">
              <span className="block text-xs font-medium text-[var(--ink-secondary)]">
                Category (optional)
              </span>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className="h-10 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-sm text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none cursor-pointer"
              >
                {CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {c ? c.charAt(0).toUpperCase() + c.slice(1) : "Any category"}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-4 border-t border-[var(--border-hairline)]">
            <span className="font-mono text-xs text-[var(--ink-muted)]">
              {parsedLines.length > 0 ? (
                <>
                  <span className="font-medium text-[var(--ink-primary)]">
                    {parsedLines.length}
                  </span>{" "}
                  {parsedLines.length === 1 ? "bottle" : "bottles"} ready
                </>
              ) : (
                "Paste one bottle per line"
              )}
            </span>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onClose}
                disabled={submitting}
                className="h-9 rounded-lg border border-[var(--border-hairline)] bg-transparent px-4 text-xs font-medium text-[var(--ink-secondary)] transition-colors duration-150 ease-unslop hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)] cursor-pointer disabled:opacity-40"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting || parsedLines.length === 0}
                className="h-9 rounded-lg bg-[var(--btn-primary-bg)] px-4 text-xs font-medium text-[var(--btn-primary-fg)] shadow-[var(--highlight-top)] transition-[background-color,transform,opacity] duration-150 ease-unslop hover:bg-[var(--btn-primary-hover)] active:scale-[0.98] disabled:opacity-40 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
              >
                {submitting
                  ? "Adding bottles"
                  : parsedLines.length > 0
                    ? `Add ${parsedLines.length} ${parsedLines.length === 1 ? "bottle" : "bottles"}`
                    : "Add bottles"}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}
