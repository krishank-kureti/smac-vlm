import { Maximize2, ZoomIn, ZoomOut } from "lucide-react";
import { useMemo, useState } from "react";
import type { DetectedBottle, MatchType, ScanMatch } from "../types/api";

export type OverlayMode = "matches" | "near" | "all";

interface AnnotatedShelfViewerProps {
  imageUrl: string;
  filename: string;
  bottles: DetectedBottle[];
  matches: ScanMatch[];
  matchIndexByBottleId: Map<string, { index: number; matchType: MatchType; wishlistName: string }>;
  hoveredBottleId: string | null;
  selectedBottleId: string | null;
  onHoverBottle: (id: string | null) => void;
  onSelectBottle: (id: string | null) => void;
}

const ZOOM_STEPS = [1, 1.35, 1.85, 2.5];

export function AnnotatedShelfViewer({
  imageUrl,
  filename,
  bottles,
  matchIndexByBottleId,
  hoveredBottleId,
  selectedBottleId,
  onHoverBottle,
  onSelectBottle,
}: AnnotatedShelfViewerProps) {
  const [overlayMode, setOverlayMode] = useState<OverlayMode>("matches");
  const [zoomIdx, setZoomIdx] = useState(0);

  const zoom = ZOOM_STEPS[zoomIdx];
  const focusedId = hoveredBottleId ?? selectedBottleId;

  const visibleBottles = useMemo(() => {
    return bottles.filter((b) => {
      if (b.id === selectedBottleId || b.id === hoveredBottleId) return true;
      const meta = matchIndexByBottleId.get(b.id);
      if (overlayMode === "all") return true;
      if (!meta) return false;
      if (overlayMode === "near") return true;
      return meta.matchType === "exact" || meta.matchType === "likely";
    });
  }, [bottles, matchIndexByBottleId, overlayMode, selectedBottleId, hoveredBottleId]);

  const focusedBottle = useMemo(
    () => bottles.find((b) => b.id === focusedId) ?? null,
    [bottles, focusedId]
  );
  const focusedMeta = focusedBottle ? matchIndexByBottleId.get(focusedBottle.id) : undefined;

  return (
    <div className="flex flex-col h-full bg-[var(--bg-surface)]">
      {/* Viewer toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-4 py-2.5">
        <div className="flex items-center border border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[11px]">
          {(
            [
              { id: "matches", label: "Matches" },
              { id: "near", label: "+ Near Misses" },
              { id: "all", label: `All (${bottles.length})` },
            ] as const
          ).map((opt) => (
            <button
              key={opt.id}
              type="button"
              onClick={() => setOverlayMode(opt.id)}
              className={`px-2.5 py-1 transition-colors cursor-pointer ${
                overlayMode === opt.id
                  ? "bg-[var(--accent-ink)] text-[var(--accent-ink-fg)] font-medium"
                  : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={zoomIdx === 0}
            onClick={() => setZoomIdx((z) => Math.max(0, z - 1))}
            className="flex h-7 w-7 items-center justify-center border border-[var(--border-hairline)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] disabled:opacity-35 cursor-pointer"
            title="Zoom out"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setZoomIdx(0)}
            className="h-7 px-2 border border-[var(--border-hairline)] font-mono-tabular text-[11px] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] cursor-pointer"
            title="Reset zoom to fit"
          >
            {Math.round(zoom * 100)}%
          </button>
          <button
            type="button"
            disabled={zoomIdx === ZOOM_STEPS.length - 1}
            onClick={() => setZoomIdx((z) => Math.min(ZOOM_STEPS.length - 1, z + 1))}
            className="flex h-7 w-7 items-center justify-center border border-[var(--border-hairline)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] disabled:opacity-35 cursor-pointer"
            title="Zoom in"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
          {zoomIdx > 0 && (
            <button
              type="button"
              onClick={() => setZoomIdx(0)}
              className="flex h-7 w-7 items-center justify-center border border-[var(--border-hairline)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] cursor-pointer"
              title="Fit to viewport"
            >
              <Maximize2 className="h-3 w-3" />
            </button>
          )}
        </div>
      </div>

      {/* Scrollable annotated image canvas */}
      <div className="relative flex-1 overflow-auto bg-[var(--bg-subtle)] min-h-[360px] max-h-[72vh] flex items-start justify-center p-4">
        <div
          className="relative inline-block select-none transition-[width] duration-200"
          style={{ width: `${zoom * 100}%`, maxWidth: zoom === 1 ? "100%" : "none" }}
          onClick={() => onSelectBottle(null)}
        >
          <img
            src={imageUrl}
            alt={filename}
            className="block w-full h-auto border border-[var(--border-hairline)] bg-[var(--bg-canvas)]"
            draggable={false}
          />

          {/* Normalized 0..1000 bounding-box overlay layer */}
          <div className="pointer-events-none absolute inset-0">
            {visibleBottles.map((bottle) => {
              const [ymin, xmin, ymax, xmax] = bottle.box_2d;
              const meta = matchIndexByBottleId.get(bottle.id);
              const isFocused = bottle.id === focusedId;

              let strokeColor = "rgba(255, 255, 255, 0.72)";
              let fillColor = "transparent";
              let borderStyle = "solid";
              let tagBg = "var(--accent-ink)";
              let tagFg = "var(--accent-ink-fg)";

              if (meta?.matchType === "exact") {
                strokeColor = "#16a34a";
                fillColor = isFocused ? "rgba(22, 163, 74, 0.22)" : "rgba(22, 163, 74, 0.08)";
                tagBg = "#15803d";
                tagFg = "#ffffff";
              } else if (meta?.matchType === "likely") {
                strokeColor = "#d97706";
                fillColor = isFocused ? "rgba(217, 119, 6, 0.22)" : "rgba(217, 119, 6, 0.08)";
                tagBg = "#b45309";
                tagFg = "#ffffff";
              } else if (meta?.matchType === "near_miss") {
                strokeColor = "#ea580c";
                fillColor = isFocused ? "rgba(234, 88, 12, 0.20)" : "rgba(234, 88, 12, 0.05)";
                borderStyle = "dashed";
                tagBg = "#c2410c";
                tagFg = "#ffffff";
              } else if (isFocused) {
                strokeColor = "#ffffff";
                fillColor = "rgba(17, 17, 16, 0.22)";
              }

              return (
                <button
                  key={bottle.id}
                  type="button"
                  onMouseEnter={() => onHoverBottle(bottle.id)}
                  onMouseLeave={() => onHoverBottle(null)}
                  onClick={(e) => {
                    e.stopPropagation();
                    onSelectBottle(bottle.id === selectedBottleId ? null : bottle.id);
                  }}
                  style={{
                    top: `${ymin / 10}%`,
                    left: `${xmin / 10}%`,
                    height: `${Math.max(1.2, (ymax - ymin) / 10)}%`,
                    width: `${Math.max(1.2, (xmax - xmin) / 10)}%`,
                    borderColor: strokeColor,
                    borderStyle,
                    borderWidth: isFocused ? "2px" : "1.5px",
                    backgroundColor: fillColor,
                    boxShadow: isFocused
                      ? "0 0 0 1px rgba(0,0,0,0.65)"
                      : "0 0 0 1px rgba(0,0,0,0.28)",
                  }}
                  className={`pointer-events-auto absolute transition-all cursor-pointer focus:outline-none ${
                    isFocused ? "z-20" : meta ? "z-10" : "z-0"
                  }`}
                  title={`${bottle.canonical_name} (${Math.round(bottle.confidence * 100)}%)`}
                >
                  {meta && (
                    <span
                      style={{ backgroundColor: tagBg, color: tagFg }}
                      className="absolute -top-5 left-0 px-1.5 py-0.5 font-mono-tabular text-[10px] leading-none font-medium whitespace-nowrap shadow-xs"
                    >
                      #{meta.index}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>

        {/* Floating zoomed crop loupe for active bottle inspection */}
        {focusedBottle && (
          <div className="pointer-events-none fixed sm:sticky bottom-3 left-3 z-30 mt-auto self-end mr-auto flex items-center gap-3 border border-[var(--border-strong)] bg-[var(--bg-surface)]/95 backdrop-blur-sm p-2.5 max-w-[320px] shadow-sm">
            {focusedBottle.crop_url && (
              <img
                src={focusedBottle.crop_url}
                alt={focusedBottle.canonical_name}
                className="h-16 w-12 object-cover border border-[var(--border-hairline)] shrink-0 bg-[var(--bg-subtle)]"
              />
            )}
            <div className="min-w-0 space-y-0.5 text-left">
              <div className="flex items-center gap-1.5">
                {focusedMeta && (
                  <span className="font-mono-tabular text-[10px] px-1 py-0.5 bg-[var(--accent-ink)] text-[var(--accent-ink-fg)]">
                    #{focusedMeta.index}
                  </span>
                )}
                <p className="truncate text-xs font-medium text-[var(--ink-primary)]">
                  {focusedBottle.canonical_name}
                </p>
              </div>
              {focusedBottle.raw_visible_text && (
                <p className="truncate font-mono-tabular text-[10px] text-[var(--ink-secondary)]">
                  "{focusedBottle.raw_visible_text}"
                </p>
              )}
              <div className="flex items-center gap-2 font-mono-tabular text-[10px] text-[var(--ink-muted)]">
                <span>{Math.round(focusedBottle.confidence * 100)}% conf</span>
                {focusedBottle.refined_via_crop && <span>· zoom-refined</span>}
                {focusedBottle.curved_or_occluded && <span>· curved</span>}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
