import { ArrowUpRight, Camera, RefreshCw, Trash2 } from "lucide-react";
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
    <div className="mx-auto w-full max-w-[1280px] px-4 sm:px-8 py-8 space-y-6 animate-cellar-reveal">
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[var(--border-hairline)] pb-5">
        <div className="space-y-1">
          <h1 className="text-2xl font-medium tracking-[-0.02em] text-[var(--ink-primary)] leading-tight">
            Scan history
          </h1>
          <p className="text-sm text-[var(--ink-secondary)]">
            Photographed shelves, extracted bottle labels, and wishlist sightings
          </p>
        </div>

        <span className="font-mono text-xs text-[var(--ink-muted)]">
          <span className="font-medium text-[var(--ink-primary)]">{scans.length}</span>{" "}
          {scans.length === 1 ? "shelf scan" : "shelf scans"}
        </span>
      </div>

      {scans.length === 0 ? (
        <div className="rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-6 py-16 text-center space-y-3">
          <div className="mx-auto flex h-10 w-10 items-center justify-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-elevated)] text-[var(--ink-secondary)]">
            <Camera strokeWidth={1.5} className="h-5 w-5" />
          </div>
          <div className="space-y-1 max-w-md mx-auto">
            <h2 className="text-base font-medium text-[var(--ink-primary)]">
              No shelves photographed yet
            </h2>
            <p className="text-sm text-[var(--ink-secondary)] leading-relaxed">
              Upload a bar back or spirits shop photo in Scan to catalog bottles and check your
              wishlists
            </p>
          </div>
        </div>
      ) : (
        <div className="space-y-2">
          {scans.map((scan) => {
            const running = IN_FLIGHT_STATUSES.has(scan.status);
            const enriching =
              scan.status === "completed" && scan.enrichment_status === "enriching";
            const totalMatches = scan.exact_match_count + scan.likely_match_count;

            return (
              <div
                key={scan.id}
                onClick={() => onOpenScan(scan.id)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onOpenScan(scan.id);
                  }
                }}
                className="group flex flex-col md:flex-row md:items-center justify-between gap-4 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 transition-colors duration-150 ease-unslop hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)]/50 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
              >
                <div className="flex items-start sm:items-center gap-4 min-w-0">
                  <div className="relative h-20 w-28 shrink-0 overflow-hidden rounded-lg border border-[var(--border-hairline)] bg-[var(--stage-backdrop)]">
                    <img
                      src={scan.thumbnail_url}
                      alt={scan.original_filename}
                      className="h-full w-full object-cover"
                    />
                  </div>

                  <div className="min-w-0 space-y-2">
                    <div className="flex items-center gap-3 flex-wrap">
                      <h2 className="font-mono text-sm font-medium leading-snug text-[var(--ink-primary)] truncate max-w-[260px] sm:max-w-md">
                        {scan.original_filename}
                      </h2>

                      {running && (
                        <span className="inline-flex items-center gap-1.5 font-mono text-xs text-[var(--accent-brass)]">
                          <span className="h-1.5 w-1.5 rounded-full bg-[var(--accent-brass)] animate-cellar-breathe" />
                          <span>Scanning {scan.progress_pct}%</span>
                        </span>
                      )}

                      {enriching && (
                        <span className="inline-flex items-center gap-1.5 text-xs text-[var(--ink-secondary)]">
                          <span className="h-1.5 w-1.5 rounded-full bg-[var(--accent-brass)] animate-cellar-breathe" />
                          <span>Enriching notes</span>
                        </span>
                      )}

                      {scan.status === "completed" && !enriching && (
                        <span className="inline-flex items-center gap-1.5 text-xs text-[var(--ink-muted)]">
                          <span className="h-1.5 w-1.5 rounded-full bg-[var(--match-exact)]" />
                          <span>Completed</span>
                        </span>
                      )}

                      {scan.status === "failed" && (
                        <span className="inline-flex items-center gap-1.5 text-xs text-[var(--danger)]">
                          <span className="h-1.5 w-1.5 rounded-full bg-[var(--danger)]" />
                          <span>Failed</span>
                        </span>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--ink-muted)]">
                      <span className="font-mono">{formatTimestamp(scan.created_at)}</span>
                      <span aria-hidden="true">·</span>
                      <span className="text-[var(--ink-secondary)]">
                        {scan.wishlist_name
                          ? `Checked against ${scan.wishlist_name}`
                          : "Checked against all wishlists"}
                      </span>
                      {scan.processing_ms != null && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span className="font-mono">{(scan.processing_ms / 1000).toFixed(1)}s</span>
                        </>
                      )}
                    </div>

                    {scan.status === "failed" && scan.error_message && (
                      <p className="text-xs text-[var(--danger)] line-clamp-1 max-w-xl">
                        {scan.error_message}
                      </p>
                    )}

                    {running && scan.progress_message && (
                      <p className="text-xs text-[var(--ink-secondary)] line-clamp-1 max-w-xl">
                        {scan.progress_message.replace(/[.…]+$/, "")}
                      </p>
                    )}
                  </div>
                </div>

                <div className="flex items-center justify-between md:justify-end gap-6 shrink-0 pt-3 md:pt-0 border-t md:border-t-0 border-[var(--border-hairline)]">
                  {scan.status === "completed" && (
                    <div className="flex items-center gap-5">
                      <div className="w-14 text-right">
                        <p className="font-mono text-base font-medium text-[var(--ink-primary)] leading-tight">
                          {scan.bottle_count}
                        </p>
                        <p className="text-xs text-[var(--ink-muted)]">
                          {scan.bottle_count === 1 ? "Bottle" : "Bottles"}
                        </p>
                      </div>

                      <div className="w-14 text-right">
                        <p
                          className={`font-mono text-base font-medium leading-tight ${
                            totalMatches > 0
                              ? "text-[var(--match-exact)]"
                              : "text-[var(--ink-muted)]"
                          }`}
                        >
                          {totalMatches}
                        </p>
                        <p className="text-xs text-[var(--ink-muted)]">
                          {totalMatches === 1 ? "Match" : "Matches"}
                        </p>
                      </div>

                      <div className="w-12 text-right">
                        <p
                          className={`font-mono text-base font-medium leading-tight ${
                            scan.near_miss_count > 0
                              ? "text-[var(--match-near)]"
                              : "text-[var(--ink-muted)]"
                          }`}
                        >
                          {scan.near_miss_count}
                        </p>
                        <p className="text-xs text-[var(--ink-muted)]">Near</p>
                      </div>
                    </div>
                  )}

                  <div className="flex items-center gap-2">
                    {scan.status === "failed" && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onRetryScan(scan.id);
                        }}
                        className="inline-flex h-9 items-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-3 text-xs font-medium text-[var(--ink-primary)] transition-colors duration-150 ease-unslop hover:border-[var(--border-strong)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
                      >
                        <RefreshCw strokeWidth={1.5} className="h-4 w-4 text-[var(--ink-secondary)]" />
                        <span>Retry</span>
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onOpenScan(scan.id);
                      }}
                      className="flex h-9 w-9 items-center justify-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-secondary)] transition-colors duration-150 ease-unslop group-hover:border-[var(--border-strong)] group-hover:text-[var(--ink-primary)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
                      aria-label={`Inspect ${scan.original_filename}`}
                      title="Inspect scan"
                    >
                      <ArrowUpRight strokeWidth={1.5} className="h-4 w-4" />
                    </button>

                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteScan(scan.id);
                      }}
                      className="flex h-9 w-9 items-center justify-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-muted)] transition-colors duration-150 ease-unslop hover:border-[var(--danger-border)] hover:bg-[var(--danger-bg)] hover:text-[var(--danger)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--danger)]"
                      aria-label={`Delete ${scan.original_filename}`}
                      title="Delete scan"
                    >
                      <Trash2 strokeWidth={1.5} className="h-4 w-4" />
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
