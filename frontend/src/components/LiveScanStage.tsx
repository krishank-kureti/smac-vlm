import { X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { ScanStatus } from "../types/api";

export interface LiveScanStageProps {
  imageUrl: string;
  filename: string;
  imageWidth?: number;
  imageHeight?: number;
  status: ScanStatus;
  progressPct: number;
  progressMessage: string;
  bottleCount: number;
  previewBoxes: [number, number, number, number][];
  onCancelNewScan?: () => void;
}

function buildLivePhaseText(
  status: ScanStatus,
  progressMessage: string,
  previewBoxCount: number,
  bottleCount: number
): string {
  const cleanMsg = progressMessage.replace(/[.…]+$/, "");
  if (status === "failed") {
    return cleanMsg || "Scan could not be completed";
  }

  const detectedCount = Math.max(bottleCount, previewBoxCount);
  if (previewBoxCount > 0) {
    const noun = detectedCount === 1 ? "bottle" : "bottles";
    if (status === "matching") {
      return `Located ${detectedCount} ${noun}, checking wishlists`;
    }
    if (status === "refining") {
      return `Located ${detectedCount} ${noun}, reading curved labels`;
    }
    return `Located ${detectedCount} ${noun}, reading labels`;
  }

  switch (status) {
    case "queued":
      return cleanMsg || "Preparing shelf photo";
    case "preprocessing":
      return "Preparing high-resolution shelf image";
    case "detecting":
      return "Locating bottles on the shelf";
    case "refining":
      return "Reading bottle labels";
    case "matching":
      return "Checking against wishlists";
    case "completed":
      return "Opening shelf results";
    default:
      return cleanMsg || "Scanning shelf";
  }
}

export function LiveScanStage({
  imageUrl,
  filename,
  imageWidth,
  imageHeight,
  status,
  progressPct,
  progressMessage,
  bottleCount,
  previewBoxes,
  onCancelNewScan,
}: LiveScanStageProps) {
  const stageRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [stageSize, setStageSize] = useState<{ w: number; h: number }>({ w: 0, h: 0 });
  const [naturalSize, setNaturalSize] = useState<{ w: number; h: number } | null>(() =>
    imageWidth && imageWidth > 0 && imageHeight && imageHeight > 0
      ? { w: imageWidth, h: imageHeight }
      : null
  );

  useEffect(() => {
    if (imageWidth && imageWidth > 0 && imageHeight && imageHeight > 0) {
      setNaturalSize({ w: imageWidth, h: imageHeight });
      return;
    }
    const img = imgRef.current;
    if (img && img.complete && img.naturalWidth > 0 && img.naturalHeight > 0) {
      setNaturalSize({ w: img.naturalWidth, h: img.naturalHeight });
    } else {
      setNaturalSize(null);
    }
  }, [imageUrl, imageWidth, imageHeight]);

  useEffect(() => {
    const el = stageRef.current;
    if (!el) return;

    const update = (w: number, h: number) => {
      setStageSize((prev) =>
        prev.w === Math.floor(w) && prev.h === Math.floor(h)
          ? prev
          : { w: Math.floor(w), h: Math.floor(h) }
      );
    };

    update(el.clientWidth, el.clientHeight);

    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      update(entry.contentRect.width, entry.contentRect.height);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const natW = naturalSize?.w ?? (imageWidth && imageWidth > 0 ? imageWidth : 0);
  const natH = naturalSize?.h ?? (imageHeight && imageHeight > 0 ? imageHeight : 0);
  const hasFit = stageSize.w > 0 && stageSize.h > 0 && natW > 0 && natH > 0;

  const { fitW, fitH } = useMemo(() => {
    if (!hasFit) return { fitW: 0, fitH: 0 };
    const scale = Math.min(stageSize.w / natW, stageSize.h / natH);
    return {
      fitW: Math.max(1, Math.floor(natW * scale)),
      fitH: Math.max(1, Math.floor(natH * scale)),
    };
  }, [hasFit, stageSize.w, stageSize.h, natW, natH]);

  const orderedBoxes = useMemo(() => {
    return [...previewBoxes].sort((a, b) => {
      const bandA = Math.floor((a[0] + a[2]) / 2 / 140);
      const bandB = Math.floor((b[0] + b[2]) / 2 / 140);
      if (bandA !== bandB) return bandA - bandB;
      return a[1] - b[1];
    });
  }, [previewBoxes]);

  const clampedPct = Math.round(Math.max(0, Math.min(100, progressPct)));
  const phaseText = buildLivePhaseText(status, progressMessage, previewBoxes.length, bottleCount);
  const showFullScanBeam = previewBoxes.length === 0 && status !== "failed";
  const showAmbientSheen =
    previewBoxes.length > 0 &&
    (status === "matching" || status === "refining" || status === "detecting");

  return (
    <section
      aria-label="Live shelf scan"
      className="h-[calc(100dvh-56px)] w-full bg-[var(--stage-backdrop)] flex flex-col items-center justify-center relative overflow-hidden p-4 sm:p-8 pb-20 sm:pb-24 select-none"
    >
      {/* Zero-scroll measurement stage */}
      <div ref={stageRef} className="w-full h-full min-h-0 flex items-center justify-center">
        <div
          className="relative rounded-xl overflow-hidden border border-[var(--border-hairline)] bg-[var(--bg-surface)]"
          style={
            hasFit
              ? { width: fitW, height: fitH }
              : { maxWidth: "100%", maxHeight: "100%" }
          }
        >
          <img
            ref={imgRef}
            src={imageUrl}
            alt={filename}
            draggable={false}
            onLoad={(e) => {
              const img = e.currentTarget;
              if (img.naturalWidth > 0 && img.naturalHeight > 0) {
                setNaturalSize({ w: img.naturalWidth, h: img.naturalHeight });
              }
            }}
            className={
              hasFit
                ? "block w-full h-full"
                : "block max-w-full max-h-full w-auto h-auto"
            }
          />

          {/* Signature 4-corner 1.5px optical rangefinder ticks */}
          <div aria-hidden="true" className="pointer-events-none absolute inset-0">
            <span className="absolute top-3 left-3 h-3 w-3 border-t-[1.5px] border-l-[1.5px] border-[var(--accent-brass)]/80" />
            <span className="absolute top-3 right-3 h-3 w-3 border-t-[1.5px] border-r-[1.5px] border-[var(--accent-brass)]/80" />
            <span className="absolute bottom-3 left-3 h-3 w-3 border-b-[1.5px] border-l-[1.5px] border-[var(--accent-brass)]/80" />
            <span className="absolute bottom-3 right-3 h-3 w-3 border-b-[1.5px] border-r-[1.5px] border-[var(--accent-brass)]/80" />
          </div>

          {/* Primary optical scanning sweep while locating bottles */}
          {showFullScanBeam && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-x-0 top-0 h-[10%] animate-scan-beam"
              style={{
                background:
                  "linear-gradient(180deg, transparent 0%, rgba(212, 160, 84, 0.16) 85%, rgba(212, 160, 84, 0.42) 98%, transparent 100%)",
              }}
            >
              <div className="absolute inset-x-0 bottom-0 h-[1.5px] bg-[var(--accent-brass)]" />
            </div>
          )}

          {/* Subtle pass while reading labels after boxes draw */}
          {showAmbientSheen && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-x-0 top-0 h-[10%] animate-scan-beam opacity-30"
              style={{
                background:
                  "linear-gradient(180deg, transparent 0%, rgba(212, 160, 84, 0.18) 90%, transparent 100%)",
              }}
            />
          )}

          {/* Real-time staggered SVG bottle bounding boxes */}
          {orderedBoxes.length > 0 && (
            <svg
              viewBox="0 0 1000 1000"
              preserveAspectRatio="none"
              className="absolute inset-0 w-full h-full pointer-events-none"
              aria-hidden="true"
            >
              {orderedBoxes.map(([ymin, xmin, ymax, xmax], i) => {
                const x = Math.max(0, Math.min(1000, xmin));
                const y = Math.max(0, Math.min(1000, ymin));
                const w = Math.max(2, Math.min(1000 - x, xmax - xmin));
                const h = Math.max(2, Math.min(1000 - y, ymax - ymin));
                return (
                  <rect
                    key={`${ymin}-${xmin}-${ymax}-${xmax}-${i}`}
                    x={x}
                    y={y}
                    width={w}
                    height={h}
                    rx={4}
                    ry={4}
                    fill="rgba(212, 160, 84, 0.08)"
                    stroke="#d4a054"
                    strokeWidth={1.5}
                    vectorEffect="non-scaling-stroke"
                    pathLength={100}
                    className="animate-box-draw"
                    style={{ animationDelay: `${Math.min(i * 40, 800)}ms` }}
                  />
                );
              })}
            </svg>
          )}
        </div>
      </div>

      {/* Floating bottom status bar (12px radius, transform-based progress) */}
      <div
        role="status"
        aria-live="polite"
        className="absolute bottom-6 left-1/2 -translate-x-1/2 z-20 max-w-[calc(100%-2rem)]"
      >
        <div className="flex h-11 items-center gap-3 rounded-xl border border-[var(--border-hairline)] bg-[var(--glass-bg)] backdrop-blur-md px-4 shadow-[var(--shadow-float)]">
          <span
            aria-hidden="true"
            className={`h-2 w-2 rounded-full shrink-0 ${
              status === "failed"
                ? "bg-[var(--danger)]"
                : "bg-[var(--accent-brass)] animate-cellar-breathe"
            }`}
          />

          <span className="truncate text-sm font-normal text-[var(--ink-primary)]">
            {phaseText}
          </span>

          <div
            aria-hidden="true"
            className="hidden sm:block w-24 h-1 rounded-[2px] bg-[var(--ink-primary)]/12 overflow-hidden shrink-0"
          >
            <div
              className="h-full w-full origin-left bg-[var(--accent-brass)] transition-transform duration-300 ease-unslop"
              style={{ transform: `scaleX(${Math.max(0.04, clampedPct / 100)})` }}
            />
          </div>

          <span className="font-mono text-xs text-[var(--ink-secondary)] shrink-0">
            {clampedPct}%
          </span>

          {onCancelNewScan && (
            <button
              type="button"
              onClick={onCancelNewScan}
              aria-label="Cancel scan and choose another photo"
              title="Choose another photo"
              className="flex h-6 w-6 items-center justify-center rounded-[6px] text-[var(--ink-muted)] transition-colors duration-150 ease-unslop hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
            >
              <X strokeWidth={1.5} className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>
    </section>
  );
}
