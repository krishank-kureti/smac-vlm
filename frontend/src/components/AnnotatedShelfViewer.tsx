import { X } from "lucide-react";
import { type CSSProperties, useEffect, useId, useMemo, useRef, useState } from "react";
import { formatBottlePriceInr } from "../lib/currency";
import type { DetectedBottle, MatchType, ScanMatch } from "../types/api";

export type OverlayMode = "all" | "matches" | "clean";

export interface AnnotatedShelfViewerProps {
  imageUrl: string;
  filename: string;
  imageWidth: number;
  imageHeight: number;
  bottles: DetectedBottle[];
  matches: ScanMatch[];
  matchIndexByBottleId: Map<string, { index: number; matchType: MatchType; wishlistName: string }>;
  hoveredBottleId: string | null;
  selectedBottleId: string | null;
  onHoverBottle: (id: string | null) => void;
  onSelectBottle: (id: string | null) => void;
}

interface BoxAccent {
  stroke: string;
  subtleStroke: string;
  fill: string;
  label: string;
  badgeBg: string;
  badgeText: string;
  badgeBorder: string;
  dashed: boolean;
}

function getBoxAccent(matchType: MatchType | undefined): BoxAccent {
  if (matchType === "exact") {
    return {
      stroke: "#4cc38a",
      subtleStroke: "rgba(76, 195, 138, 0.65)",
      fill: "rgba(76, 195, 138, 0.08)",
      label: "Exact match",
      badgeBg: "var(--match-exact-bg)",
      badgeText: "var(--match-exact)",
      badgeBorder: "var(--match-exact-border)",
      dashed: false,
    };
  }
  if (matchType === "likely") {
    return {
      stroke: "#e09f3e",
      subtleStroke: "rgba(224, 159, 62, 0.65)",
      fill: "rgba(224, 159, 62, 0.08)",
      label: "Likely match",
      badgeBg: "var(--match-likely-bg)",
      badgeText: "var(--match-likely)",
      badgeBorder: "var(--match-likely-border)",
      dashed: false,
    };
  }
  if (matchType === "near_miss") {
    return {
      stroke: "#e07a47",
      subtleStroke: "rgba(224, 122, 71, 0.62)",
      fill: "rgba(224, 122, 71, 0.07)",
      label: "Near miss",
      badgeBg: "var(--match-near-bg)",
      badgeText: "var(--match-near)",
      badgeBorder: "var(--match-near-border)",
      dashed: true,
    };
  }
  return {
    stroke: "#d4a054",
    subtleStroke: "rgba(237, 237, 237, 0.34)",
    fill: "rgba(212, 160, 84, 0.06)",
    label: "",
    badgeBg: "var(--accent-brass-soft)",
    badgeText: "var(--accent-brass)",
    badgeBorder: "var(--accent-brass-border)",
    dashed: false,
  };
}

export function AnnotatedShelfViewer({
  imageUrl,
  filename,
  imageWidth,
  imageHeight,
  bottles,
  matches,
  matchIndexByBottleId,
  hoveredBottleId,
  selectedBottleId,
  onHoverBottle,
  onSelectBottle,
}: AnnotatedShelfViewerProps) {
  const stageBoxRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const spotlightMaskId = useId();
  const [overlayMode, setOverlayMode] = useState<OverlayMode>("all");
  const [stageSize, setStageSize] = useState<{ w: number; h: number }>({ w: 0, h: 0 });
  const [naturalSize, setNaturalSize] = useState<{ w: number; h: number } | null>(() =>
    imageWidth > 0 && imageHeight > 0 ? { w: imageWidth, h: imageHeight } : null
  );

  const hasMatches = matches.length > 0 || matchIndexByBottleId.size > 0;
  const effectiveMode: OverlayMode =
    overlayMode === "matches" && !hasMatches ? "all" : overlayMode;

  useEffect(() => {
    if (imageWidth > 0 && imageHeight > 0) {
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
    const el = stageBoxRef.current;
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

  // Allow Escape key to unpin a selected bottle cleanly
  useEffect(() => {
    if (!selectedBottleId) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onSelectBottle(null);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [selectedBottleId, onSelectBottle]);

  const natW = naturalSize?.w ?? (imageWidth > 0 ? imageWidth : 0);
  const natH = naturalSize?.h ?? (imageHeight > 0 ? imageHeight : 0);
  const hasFit = stageSize.w > 0 && stageSize.h > 0 && natW > 0 && natH > 0;

  const { fitW, fitH } = useMemo(() => {
    if (!hasFit) return { fitW: 0, fitH: 0 };
    const scale = Math.min(stageSize.w / natW, stageSize.h / natH);
    return {
      fitW: Math.max(1, Math.floor(natW * scale)),
      fitH: Math.max(1, Math.floor(natH * scale)),
    };
  }, [hasFit, stageSize.w, stageSize.h, natW, natH]);

  const focusedId = hoveredBottleId ?? selectedBottleId;

  const focusedBottle = useMemo(
    () => bottles.find((b) => b.id === focusedId) ?? null,
    [bottles, focusedId]
  );

  const selectedBottle = useMemo(
    () => bottles.find((b) => b.id === selectedBottleId) ?? null,
    [bottles, selectedBottleId]
  );

  // Render larger boxes behind smaller boxes so narrow bottles stay effortlessly clickable
  const interactiveBottles = useMemo(() => {
    const filtered = bottles.filter((bottle) => {
      if (effectiveMode === "matches") {
        if (bottle.id === focusedId || bottle.id === selectedBottleId) return true;
        return matchIndexByBottleId.has(bottle.id);
      }
      return true;
    });

    return [...filtered].sort((a, b) => {
      const areaA = (a.box_2d[2] - a.box_2d[0]) * (a.box_2d[3] - a.box_2d[1]);
      const areaB = (b.box_2d[2] - b.box_2d[0]) * (b.box_2d[3] - b.box_2d[1]);
      return areaB - areaA;
    });
  }, [bottles, effectiveMode, focusedId, selectedBottleId, matchIndexByBottleId]);

  // Compute edge-aware callout placement anchored above (or below) focused bottle
  const calloutStyle = useMemo<CSSProperties | null>(() => {
    if (!focusedBottle || !hasFit) return null;
    const [ymin, xmin, ymax, xmax] = focusedBottle.box_2d;
    const centerX = ((xmin + xmax) / 2000) * fitW;
    const halfCard = Math.min(136, fitW / 2);
    const clampedX = Math.max(halfCard, Math.min(fitW - halfCard, centerX));

    const boxTopPx = (ymin / 1000) * fitH;
    const boxBottomPx = (ymax / 1000) * fitH;
    const placeBelow = ymin < 140 || boxTopPx < 76;

    if (placeBelow) {
      const spaceBelow = fitH - boxBottomPx;
      if (spaceBelow >= 68) {
        return {
          left: `${clampedX}px`,
          top: `${boxBottomPx + 8}px`,
          transform: "translateX(-50%)",
        };
      }
      return {
        left: `${clampedX}px`,
        top: `${Math.min(Math.max(12, boxTopPx + 12), Math.max(12, fitH - 72))}px`,
        transform: "translateX(-50%)",
      };
    }

    return {
      left: `${clampedX}px`,
      bottom: `${Math.max(8, fitH - boxTopPx + 8)}px`,
      transform: "translateX(-50%)",
    };
  }, [focusedBottle, hasFit, fitW, fitH]);

  const focusedMeta = focusedBottle ? matchIndexByBottleId.get(focusedBottle.id) : undefined;
  const focusedAccent = getBoxAccent(focusedMeta?.matchType);
  const focusedPriceInr = focusedBottle ? formatBottlePriceInr(focusedBottle) : null;

  const selectedMeta = selectedBottle ? matchIndexByBottleId.get(selectedBottle.id) : undefined;
  const selectedAccent = getBoxAccent(selectedMeta?.matchType);
  const selectedPriceInr = selectedBottle ? formatBottlePriceInr(selectedBottle) : null;

  const modeOptions: { id: OverlayMode; label: string }[] = hasMatches
    ? [
        { id: "all", label: "All" },
        { id: "matches", label: "Matches" },
        { id: "clean", label: "Clean" },
      ]
    : [
        { id: "all", label: "All" },
        { id: "clean", label: "Clean" },
      ];

  return (
    <div className="relative flex flex-col h-[52vh] lg:h-full w-full bg-[var(--stage-backdrop)] overflow-hidden select-none">
      {/* Zero-scroll full-fit photo canvas */}
      <div
        className="flex-1 min-h-0 w-full flex items-center justify-center p-4 sm:p-6 pb-16 overflow-hidden"
        onClick={() => onSelectBottle(null)}
      >
        <div ref={stageBoxRef} className="w-full h-full flex items-center justify-center">
          <div
            className="relative rounded-xl overflow-visible"
            style={
              hasFit
                ? { width: fitW, height: fitH }
                : { maxWidth: "100%", maxHeight: "100%" }
            }
          >
            {/* Clipped shelf photograph + hover spotlight dim mask */}
            <div className="relative w-full h-full rounded-xl overflow-hidden border border-[var(--border-hairline)] bg-[var(--bg-surface)]">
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

              {/* Spotlight mask dimming everything except the focused bottle */}
              <svg
                viewBox="0 0 1000 1000"
                preserveAspectRatio="none"
                aria-hidden="true"
                className={`pointer-events-none absolute inset-0 w-full h-full rounded-xl overflow-hidden transition-opacity duration-200 ease-unslop ${
                  focusedBottle ? "opacity-100" : "opacity-0"
                }`}
              >
                {focusedBottle && (
                  <>
                    <defs>
                      <mask id={spotlightMaskId}>
                        <rect x="0" y="0" width="1000" height="1000" fill="white" />
                        <rect
                          x={focusedBottle.box_2d[1]}
                          y={focusedBottle.box_2d[0]}
                          width={Math.max(8, focusedBottle.box_2d[3] - focusedBottle.box_2d[1])}
                          height={Math.max(8, focusedBottle.box_2d[2] - focusedBottle.box_2d[0])}
                          rx="4"
                          ry="4"
                          fill="black"
                        />
                      </mask>
                    </defs>
                    <rect
                      x="0"
                      y="0"
                      width="1000"
                      height="1000"
                      fill="var(--spotlight-dim)"
                      mask={`url(#${spotlightMaskId})`}
                    />
                  </>
                )}
              </svg>
            </div>

            {/* Interactive per-bottle overlay layer */}
            {hasFit && (
              <div className="pointer-events-none absolute inset-0">
                {interactiveBottles.map((bottle) => {
                  const [ymin, xmin, ymax, xmax] = bottle.box_2d;
                  const meta = matchIndexByBottleId.get(bottle.id);
                  const accent = getBoxAccent(meta?.matchType);
                  const isFocused = bottle.id === focusedId;
                  const isSelected = bottle.id === selectedBottleId;
                  const isHiddenOutline = effectiveMode === "clean" && !isFocused;

                  const borderColor = isHiddenOutline
                    ? "transparent"
                    : isFocused
                      ? accent.stroke
                      : accent.subtleStroke;

                  const borderWidth = isHiddenOutline
                    ? "1px"
                    : isFocused
                      ? "1.5px"
                      : meta
                        ? "1.5px"
                        : "1px";

                  const backgroundColor = isHiddenOutline
                    ? "transparent"
                    : isFocused
                      ? accent.fill
                      : "transparent";

                  const boxShadow = isHiddenOutline
                    ? "none"
                    : isFocused || meta
                      ? "0 0 0 1px rgba(0, 0, 0, 0.45)"
                      : "none";

                  return (
                    <button
                      key={bottle.id}
                      type="button"
                      aria-label={bottle.canonical_name}
                      aria-pressed={isSelected}
                      onMouseEnter={() => onHoverBottle(bottle.id)}
                      onMouseLeave={() => onHoverBottle(null)}
                      onFocus={() => onHoverBottle(bottle.id)}
                      onBlur={() => onHoverBottle(null)}
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectBottle(isSelected ? null : bottle.id);
                      }}
                      style={{
                        top: `${ymin / 10}%`,
                        left: `${xmin / 10}%`,
                        height: `${Math.max(1.2, (ymax - ymin) / 10)}%`,
                        width: `${Math.max(1.2, (xmax - xmin) / 10)}%`,
                        borderColor,
                        borderStyle: accent.dashed && !isHiddenOutline ? "dashed" : "solid",
                        borderWidth,
                        backgroundColor,
                        boxShadow,
                      }}
                      className={`pointer-events-auto absolute rounded-[4px] transition-colors duration-150 ease-unslop cursor-pointer focus:outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-primary)] ${
                        isFocused ? "z-20" : meta ? "z-10" : "z-0"
                      }`}
                    >
                      {/* Signature 4-corner 1.5px rangefinder ticks when focused */}
                      {isFocused && (
                        <>
                          <span
                            aria-hidden="true"
                            style={{ borderColor: accent.stroke }}
                            className="pointer-events-none absolute -top-[2px] -left-[2px] h-2 w-2 border-t-[1.5px] border-l-[1.5px]"
                          />
                          <span
                            aria-hidden="true"
                            style={{ borderColor: accent.stroke }}
                            className="pointer-events-none absolute -top-[2px] -right-[2px] h-2 w-2 border-t-[1.5px] border-r-[1.5px]"
                          />
                          <span
                            aria-hidden="true"
                            style={{ borderColor: accent.stroke }}
                            className="pointer-events-none absolute -bottom-[2px] -left-[2px] h-2 w-2 border-b-[1.5px] border-l-[1.5px]"
                          />
                          <span
                            aria-hidden="true"
                            style={{ borderColor: accent.stroke }}
                            className="pointer-events-none absolute -bottom-[2px] -right-[2px] h-2 w-2 border-b-[1.5px] border-r-[1.5px]"
                          />
                        </>
                      )}

                      {/* Match index badge (>= 11px floor, mono) */}
                      {meta && !isHiddenOutline && (
                        <span
                          style={{
                            backgroundColor: accent.stroke,
                            color: "#0f0f10",
                          }}
                          className={`pointer-events-none absolute left-1 rounded-[4px] px-1.5 py-0.5 font-mono text-[11px] font-medium leading-none ${
                            ymin < 45 ? "top-1" : "-top-3"
                          }`}
                        >
                          {meta.index}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            )}

            {/* Edge-aware floating callout card above/below focused bottle */}
            {focusedBottle && calloutStyle && (
              <div
                style={calloutStyle}
                className="pointer-events-none absolute z-30 w-max max-w-[264px] rounded-xl border border-[var(--border-strong)] bg-[var(--glass-bg)] backdrop-blur-md px-3 py-2 shadow-[var(--shadow-float)] transition-opacity duration-150 ease-unslop"
              >
                <div className="flex items-start gap-2">
                  {focusedMeta && (
                    <span
                      aria-hidden="true"
                      style={{ backgroundColor: focusedAccent.stroke }}
                      className="mt-1.5 h-2 w-2 rounded-full shrink-0"
                    />
                  )}
                  <div className="min-w-0">
                    <p className="text-sm font-medium leading-snug text-[var(--ink-primary)] line-clamp-2">
                      {focusedBottle.canonical_name}
                    </p>
                    {(focusedBottle.abv != null || focusedPriceInr) && (
                      <div className="mt-1 flex items-center gap-2 flex-wrap font-mono text-xs">
                        {focusedBottle.abv != null && (
                          <span className="text-[var(--ink-secondary)]">
                            {focusedBottle.abv.toFixed(1)}% ABV
                          </span>
                        )}
                        {focusedPriceInr && (
                          <span className="font-medium text-[var(--accent-brass)]">
                            {focusedPriceInr}
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Pinned bottle crop detail card (16px outer radius, 12px padding, 6px inner radius) */}
      {selectedBottle &&
        (() => {
          const originText = [selectedBottle.region, selectedBottle.country]
            .filter(Boolean)
            .join(", ");
          const originOrDistillery = originText || selectedBottle.distillery;

          return (
            <aside
              aria-label="Pinned bottle details"
              onClick={(e) => e.stopPropagation()}
              className="absolute bottom-16 left-4 z-30 w-[min(360px,calc(100%-2rem))] rounded-2xl border border-[var(--border-hairline)] bg-[var(--glass-bg)] backdrop-blur-md p-3 shadow-[var(--shadow-float)] animate-cellar-reveal"
            >
              <button
                type="button"
                onClick={() => onSelectBottle(null)}
                aria-label="Unpin bottle"
                title="Close details"
                className="absolute top-2 right-2 flex h-6 w-6 items-center justify-center rounded-[6px] text-[var(--ink-muted)] transition-colors duration-150 ease-unslop hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
              >
                <X strokeWidth={1.5} className="h-4 w-4" />
              </button>

              <div className="flex items-start gap-3">
                {selectedBottle.crop_url && (
                  <img
                    src={selectedBottle.crop_url}
                    alt={selectedBottle.canonical_name}
                    className="h-24 w-16 shrink-0 rounded-[6px] object-contain bg-[var(--bg-deep)] border border-[var(--border-hairline)] p-1"
                  />
                )}

                <div className="min-w-0 flex-1 pr-6 space-y-1 text-left">
                  <h3 className="text-sm font-medium leading-snug text-[var(--ink-primary)]">
                    {selectedBottle.canonical_name}
                  </h3>

                  {(selectedMeta || selectedBottle.low_confidence) && (
                    <div className="flex items-center gap-2 flex-wrap pt-0.5">
                      {selectedMeta && (
                        <span
                          style={{
                            backgroundColor: selectedAccent.badgeBg,
                            color: selectedAccent.badgeText,
                            borderColor: selectedAccent.badgeBorder,
                          }}
                          className="rounded-[6px] border px-2 py-0.5 text-xs font-medium"
                        >
                          {selectedAccent.label}
                        </span>
                      )}
                      {selectedBottle.low_confidence && (
                        <span className="rounded-[6px] border border-[var(--match-likely-border)] bg-[var(--match-likely-bg)] px-2 py-0.5 text-xs text-[var(--match-likely)]">
                          Low confidence
                        </span>
                      )}
                    </div>
                  )}

                  {(selectedBottle.abv != null || selectedPriceInr) && (
                    <div className="flex items-center gap-2 flex-wrap font-mono text-xs pt-0.5">
                      {selectedBottle.abv != null && (
                        <span className="text-[var(--ink-secondary)]">
                          {selectedBottle.abv.toFixed(1)}% ABV
                        </span>
                      )}
                      {selectedPriceInr && (
                        <span className="font-medium text-[var(--accent-brass)]">
                          {selectedPriceInr}
                        </span>
                      )}
                    </div>
                  )}

                  {(originOrDistillery || selectedBottle.cask_type) && (
                    <div className="space-y-0.5 text-xs leading-snug pt-0.5">
                      {originOrDistillery && (
                        <p className="text-[var(--ink-secondary)]">{originOrDistillery}</p>
                      )}
                      {selectedBottle.cask_type && (
                        <p className="text-[var(--ink-muted)]">{selectedBottle.cask_type}</p>
                      )}
                    </div>
                  )}

                  {selectedBottle.tasting_notes && (
                    <p className="text-xs text-[var(--ink-muted)] leading-relaxed line-clamp-2 pt-0.5">
                      {selectedBottle.tasting_notes}
                    </p>
                  )}
                </div>
              </div>
            </aside>
          );
        })()}

      {/* Floating bottom-center segmented mode control (8px outer, 2px pad, 6px inner) */}
      <div
        role="group"
        aria-label="Shelf overlay mode"
        onClick={(e) => e.stopPropagation()}
        className="absolute bottom-4 left-1/2 -translate-x-1/2 z-20"
      >
        <div className="inline-flex items-center gap-0.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--glass-bg)] backdrop-blur-md p-0.5 shadow-[var(--shadow-float)]">
          {modeOptions.map((opt) => {
            const active = effectiveMode === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                aria-pressed={active}
                onClick={() => setOverlayMode(opt.id)}
                className={`h-8 rounded-[6px] px-3 text-xs transition-colors duration-150 ease-unslop cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)] ${
                  active
                    ? "bg-[var(--bg-elevated)] font-medium text-[var(--ink-primary)] shadow-[var(--highlight-top)]"
                    : "font-normal text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                }`}
              >
                {opt.label}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
