import { ArrowUpRight, Loader2, RefreshCw, Trash2 } from "lucide-react";
import { IN_FLIGHT_STATUSES, type ScanSummary } from "../types/api";

interface ScanHistoryViewProps {
  scans: ScanSummary[];
  onOpenScan: (scanId: string) => void;
  onRetryScan: (scanId: string) => void;
  onDeleteScan: (scanId: string) => void;
}

function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function ScanHistoryView({
  scans,
  onOpenScan,
  onRetryScan,
  onDeleteScan,
}: ScanHistoryViewProps) {
  return (
    <div className="mx-auto max-w-[1440px] px-4 sm:px-6 py-6 space-y-4">
      <div className="flex items-baseline justify-between border-b border-[var(--border-hairline)] pb-3">
        <div>
          <h1 className="text-base font-medium tracking-tight text-[var(--ink-primary)]">
            Scan History
          </h1>
          <p className="text-xs text-[var(--ink-muted)]">
            Persisted shelf photos, extracted bottle inventories, and wishlist matches
          </p>
        </div>
        <span className="font-mono-tabular text-xs text-[var(--ink-muted)]">
          {scans.length} {scans.length === 1 ? "scan" : "scans"}
        </span>
      </div>

      {scans.length === 0 ? (
        <div className="border border-dashed border-[var(--border-hairline)] bg-[var(--bg-surface)] p-14 text-center space-y-1.5">
          <p className="text-xs font-medium text-[var(--ink-primary)]">No shelf scans yet</p>
          <p className="text-[11px] text-[var(--ink-muted)]">
            Upload a bar or store shelf photo from the Scan tab to start building your history.
          </p>
        </div>
      ) : (
        <div className="border border-[var(--border-hairline)] bg-[var(--bg-surface)] divide-y divide-[var(--border-hairline)]">
          {scans.map((scan) => {
            const running = IN_FLIGHT_STATUSES.has(scan.status);
            const totalMatches = scan.exact_match_count + scan.likely_match_count;
            return (
              <div
                key={scan.id}
                onClick={() => onOpenScan(scan.id)}
                className="group flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-4 hover:bg-[var(--bg-canvas)] transition-colors cursor-pointer"
              >
                <div className="flex items-center gap-4 min-w-0">
                  <img
                    src={scan.thumbnail_url}
                    alt={scan.original_filename}
                    className="h-14 w-20 shrink-0 object-cover border border-[var(--border-hairline)] bg-[var(--bg-subtle)]"
                  />
                  <div className="min-w-0 space-y-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <p className="truncate text-sm font-medium text-[var(--ink-primary)]">
                        {scan.original_filename}
                      </p>
                      {running && (
                        <span className="inline-flex items-center gap-1 font-mono-tabular text-[10px] uppercase px-1.5 py-0.5 border border-[var(--match-likely-border)] bg-[var(--match-likely-bg)] text-[var(--match-likely)]">
                          <Loader2 className="h-2.5 w-2.5 animate-spin" />
                          {scan.progress_pct}%
                        </span>
                      )}
                      {scan.status === "failed" && (
                        <span className="font-mono-tabular text-[10px] uppercase px-1.5 py-0.5 border border-[var(--danger-border)] bg-[var(--danger-bg)] text-[var(--danger)]">
                          Failed
                        </span>
                      )}
                    </div>
                    <p className="font-mono-tabular text-[11px] text-[var(--ink-muted)]">
                      {formatTimestamp(scan.created_at)} · Scope:{" "}
                      {scan.wishlist_name ?? "All Wishlists"}
                      {scan.processing_ms != null &&
                        ` · ${(scan.processing_ms / 1000).toFixed(1)}s`}
                    </p>
                    {scan.status === "failed" && scan.error_message && (
                      <p className="text-xs text-[var(--danger)] truncate max-w-xl">
                        {scan.error_message}
                      </p>
                    )}
                    {running && (
                      <p className="text-xs text-[var(--ink-secondary)] truncate">
                        {scan.progress_message}
                      </p>
                    )}
                  </div>
                </div>

                <div className="flex items-center justify-between sm:justify-end gap-5 shrink-0">
                  {scan.status === "completed" && (
                    <div className="flex items-center gap-4 font-mono-tabular text-xs">
                      <div className="text-right">
                        <p className="text-[10px] uppercase text-[var(--ink-muted)]">Matched</p>
                        <p className="font-medium text-[var(--match-exact)]">{totalMatches}</p>
                      </div>
                      <div className="text-right">
                        <p className="text-[10px] uppercase text-[var(--ink-muted)]">Near</p>
                        <p className="font-medium text-[var(--match-near)]">
                          {scan.near_miss_count}
                        </p>
                      </div>
                      <div className="text-right">
                        <p className="text-[10px] uppercase text-[var(--ink-muted)]">Bottles</p>
                        <p className="font-medium text-[var(--ink-primary)]">{scan.bottle_count}</p>
                      </div>
                    </div>
                  )}

                  <div className="flex items-center gap-1.5">
                    {scan.status === "failed" && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onRetryScan(scan.id);
                        }}
                        className="flex items-center gap-1 border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)] cursor-pointer"
                      >
                        <RefreshCw className="h-3 w-3" />
                        <span>Retry</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onOpenScan(scan.id);
                      }}
                      className="flex h-8 w-8 items-center justify-center border border-[var(--border-hairline)] text-[var(--ink-secondary)] group-hover:border-[var(--border-strong)] group-hover:text-[var(--ink-primary)] cursor-pointer"
                      title="Inspect scan"
                    >
                      <ArrowUpRight className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteScan(scan.id);
                      }}
                      className="flex h-8 w-8 items-center justify-center border border-[var(--border-hairline)] text-[var(--ink-muted)] hover:border-[var(--danger)] hover:text-[var(--danger)] cursor-pointer"
                      title="Delete scan"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
