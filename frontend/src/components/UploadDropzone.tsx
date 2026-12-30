import { AlertTriangle, ArrowUpRight, Camera, ImagePlus, Loader2, RefreshCw } from "lucide-react";
import { useRef, useState } from "react";
import type { HealthResponse, ScanSummary, Wishlist } from "../types/api";

interface UploadDropzoneProps {
  wishlists: Wishlist[];
  selectedWishlistId: string | null;
  onSelectWishlistId: (id: string | null) => void;
  onUploadFiles: (files: File[], wishlistId: string | null) => Promise<void>;
  uploading: boolean;
  health: HealthResponse | null;
  activeScans: ScanSummary[];
  recentFailedScans: ScanSummary[];
  onInspectScan: (scanId: string) => void;
  onRetryScan: (scanId: string) => void;
  compact?: boolean;
}

const STAGES = [
  { key: "preprocessing", label: "Tile" },
  { key: "detecting", label: "Extract" },
  { key: "refining", label: "Curved Crop" },
  { key: "matching", label: "Match" },
] as const;

function stageOrder(status: string): number {
  switch (status) {
    case "queued":
      return 0;
    case "preprocessing":
      return 1;
    case "detecting":
      return 2;
    case "refining":
      return 3;
    case "matching":
      return 4;
    case "completed":
      return 5;
    default:
      return 0;
  }
}

export function UploadDropzone({
  wishlists,
  selectedWishlistId,
  onSelectWishlistId,
  onUploadFiles,
  uploading,
  health,
  activeScans,
  recentFailedScans,
  onInspectScan,
  onRetryScan,
  compact = false,
}: UploadDropzoneProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const cameraInputRef = useRef<HTMLInputElement>(null);
  const [isDragging, setIsDragging] = useState(false);

  const handleFiles = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    const files = Array.from(fileList).filter(
      (f) => f.type.startsWith("image/") || /\.(heic|heif|jpg|jpeg|png|webp)$/i.test(f.name)
    );
    if (files.length === 0) return;
    await onUploadFiles(files, selectedWishlistId);
    if (fileInputRef.current) fileInputRef.current.value = "";
    if (cameraInputRef.current) cameraInputRef.current.value = "";
  };

  return (
    <div className="space-y-4">
      {health && !health.gemini_configured && (
        <div className="flex items-start gap-3 border border-[var(--match-likely-border)] bg-[var(--match-likely-bg)] px-4 py-3 text-xs text-[var(--ink-primary)]">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--match-likely)]" />
          <div className="space-y-1">
            <p className="font-medium">Gemini API key not configured yet</p>
            <p className="text-[var(--ink-secondary)]">
              Copy <code className="font-mono-tabular">backend/.env.example</code> to{" "}
              <code className="font-mono-tabular">backend/.env</code>, add your{" "}
              <code className="font-mono-tabular">GEMINI_API_KEY</code>, and restart the backend to
              run live scans. You can build and organize your wishlists right now.
            </p>
          </div>
        </div>
      )}

      {/* Main hairline dropzone frame */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragging(true);
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setIsDragging(false);
          void handleFiles(e.dataTransfer.files);
        }}
        className={`border transition-colors bg-[var(--bg-surface)] ${
          isDragging
            ? "border-[var(--border-strong)] bg-[var(--bg-subtle)]"
            : "border-dashed border-[var(--border-hairline)] hover:border-[var(--ink-muted)]"
        }`}
      >
        <div
          className={`flex flex-col ${
            compact
              ? "sm:flex-row sm:items-center sm:justify-between gap-4 px-5 py-4"
              : "items-center justify-center text-center px-6 py-12 sm:py-16"
          }`}
        >
          <div className={compact ? "flex items-center gap-3.5" : "flex flex-col items-center"}>
            <div
              className={`flex items-center justify-center border border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-primary)] ${
                compact ? "h-10 w-10 shrink-0" : "h-12 w-12 mb-4"
              }`}
            >
              {uploading ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <ImagePlus className="h-5 w-5 stroke-[1.5]" />
              )}
            </div>
            <div className={compact ? "text-left" : "space-y-1.5 max-w-md"}>
              <h2 className={compact ? "text-sm font-medium" : "text-base font-medium tracking-tight"}>
                {compact ? "Scan another shelf photo" : "Drop a shelf photo to scan in the background"}
              </h2>
              <p className="text-xs text-[var(--ink-secondary)]">
                {compact
                  ? "Multi-pass curved-label extraction runs asynchronously while you inspect results."
                  : "JPEG, PNG, WebP, or iPhone HEIC. Wide bar & store shelves are automatically tiled and zoomed for curved labels."}
              </p>
            </div>
          </div>

          <div
            className={`flex flex-wrap items-center gap-2 ${
              compact ? "justify-end" : "justify-center mt-6"
            }`}
          >
            {/* Scope selector */}
            <label className="flex items-center border border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-xs">
              <span className="px-2.5 py-2 text-[11px] uppercase tracking-[0.06em] text-[var(--ink-muted)] border-r border-[var(--border-hairline)]">
                Match
              </span>
              <select
                value={selectedWishlistId ?? ""}
                onChange={(e) => onSelectWishlistId(e.target.value || null)}
                className="bg-transparent px-2.5 py-2 text-xs text-[var(--ink-primary)] focus:outline-none cursor-pointer"
                aria-label="Target wishlist for scan"
              >
                <option value="">All Wishlists</option>
                {wishlists.map((wl) => (
                  <option key={wl.id} value={wl.id}>
                    {wl.name} ({wl.wanted_count})
                  </option>
                ))}
              </select>
            </label>

            <button
              type="button"
              disabled={uploading}
              onClick={() => fileInputRef.current?.click()}
              className="flex items-center gap-2 border border-[var(--border-strong)] bg-[var(--accent-ink)] px-4 py-2 text-xs font-medium text-[var(--accent-ink-fg)] hover:opacity-90 disabled:opacity-50 transition-opacity cursor-pointer"
            >
              <ImagePlus className="h-3.5 w-3.5" />
              <span>{uploading ? "Uploading…" : "Select Photo"}</span>
            </button>

            <button
              type="button"
              disabled={uploading}
              onClick={() => cameraInputRef.current?.click()}
              className="sm:hidden flex items-center gap-1.5 border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
            >
              <Camera className="h-3.5 w-3.5" />
              <span>Camera</span>
            </button>
          </div>
        </div>

        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept="image/*,.heic,.heif"
          className="hidden"
          onChange={(e) => void handleFiles(e.target.files)}
        />
        <input
          ref={cameraInputRef}
          type="file"
          accept="image/*"
          capture="environment"
          className="hidden"
          onChange={(e) => void handleFiles(e.target.files)}
        />
      </div>

      {/* Live background queue */}
      {activeScans.length > 0 && (
        <div className="border border-[var(--border-hairline)] bg-[var(--bg-surface)] divide-y divide-[var(--border-hairline)]">
          <div className="flex items-center justify-between px-4 py-2 bg-[var(--bg-subtle)]">
            <span className="font-mono-tabular text-[11px] uppercase tracking-[0.08em] text-[var(--ink-secondary)]">
              Background Queue ({activeScans.length})
            </span>
            <span className="text-[11px] text-[var(--ink-muted)]">
              Safe to switch tabs or edit wishlists while running
            </span>
          </div>

          {activeScans.map((scan) => {
            const currentOrd = stageOrder(scan.status);
            return (
              <div key={scan.id} className="px-4 py-3 space-y-2.5">
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-center gap-3 min-w-0">
                    <img
                      src={scan.thumbnail_url}
                      alt={scan.original_filename}
                      className="h-9 w-12 object-cover border border-[var(--border-hairline)] shrink-0 bg-[var(--bg-subtle)]"
                    />
                    <div className="min-w-0">
                      <p className="truncate text-xs font-medium text-[var(--ink-primary)]">
                        {scan.original_filename}
                      </p>
                      <p className="truncate text-[11px] text-[var(--ink-secondary)]">
                        {scan.progress_message}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-3 shrink-0">
                    <span className="font-mono-tabular text-xs font-medium text-[var(--ink-primary)]">
                      {scan.progress_pct}%
                    </span>
                    <button
                      type="button"
                      onClick={() => onInspectScan(scan.id)}
                      className="flex items-center gap-1 border border-[var(--border-hairline)] px-2 py-1 text-[11px] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
                    >
                      <span>View</span>
                      <ArrowUpRight className="h-3 w-3" />
                    </button>
                  </div>
                </div>

                {/* Hairline progress bar */}
                <div className="h-[2px] w-full bg-[var(--border-hairline)] overflow-hidden relative">
                  <div
                    className="h-full bg-[var(--ink-primary)] transition-all duration-300"
                    style={{ width: `${Math.max(4, scan.progress_pct)}%` }}
                  />
                </div>

                {/* Stage stepper */}
                <div className="grid grid-cols-4 gap-2 pt-0.5">
                  {STAGES.map((stage, i) => {
                    const ord = i + 1;
                    const done = currentOrd > ord;
                    const active = currentOrd === ord;
                    return (
                      <div
                        key={stage.key}
                        className={`flex items-center gap-1.5 text-[11px] font-mono-tabular ${
                          active
                            ? "text-[var(--ink-primary)] font-medium"
                            : done
                              ? "text-[var(--match-exact)]"
                              : "text-[var(--ink-muted)]"
                        }`}
                      >
                        <span
                          className={`h-1.5 w-1.5 rounded-full ${
                            active
                              ? "bg-[var(--ink-primary)] animate-pulse"
                              : done
                                ? "bg-[var(--match-exact)]"
                                : "bg-[var(--border-hairline)]"
                          }`}
                        />
                        <span>{stage.label}</span>
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Recent failed scans quick retry strip */}
      {recentFailedScans.length > 0 && !compact && (
        <div className="border border-[var(--danger-border)] bg-[var(--danger-bg)] divide-y divide-[var(--danger-border)]">
          {recentFailedScans.slice(0, 2).map((scan) => (
            <div key={scan.id} className="flex items-center justify-between gap-3 px-4 py-2.5 text-xs">
              <div className="min-w-0">
                <p className="font-medium text-[var(--danger)] truncate">{scan.original_filename}</p>
                <p className="text-[11px] text-[var(--ink-secondary)] truncate">
                  {scan.error_message || "Scan failed"}
                </p>
              </div>
              <button
                type="button"
                onClick={() => onRetryScan(scan.id)}
                className="flex shrink-0 items-center gap-1.5 border border-[var(--danger-border)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
              >
                <RefreshCw className="h-3 w-3" />
                <span>Retry</span>
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
