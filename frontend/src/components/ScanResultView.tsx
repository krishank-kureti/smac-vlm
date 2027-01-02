import {
  AlertCircle,
  AlertTriangle,
  Check,
  ExternalLink,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { formatBottlePriceInr, formatTargetPriceInr } from "../lib/currency";
import type {
  DetectedBottle,
  MatchType,
  ScanDetail,
  ScanMatch,
  Wishlist,
} from "../types/api";
import { AnnotatedShelfViewer } from "./AnnotatedShelfViewer";

interface ScanResultViewProps {
  scan: ScanDetail;
  wishlists: Wishlist[];
  onNewScan: () => void;
  onRematch: (scanId: string, wishlistId: string | null) => Promise<void>;
  onToggleFound: (wishlistItemId: string, currentlyFound: boolean) => Promise<void>;
  onQuickAddBottleToWishlist: (bottle: DetectedBottle, wishlistId: string) => Promise<void>;
  onDeleteScan: (scanId: string) => Promise<void>;
}

type InspectorTab = "bottles" | "matches" | "wishlist";

const MATCH_PRIORITY: Record<MatchType, number> = {
  exact: 0,
  likely: 1,
  near_miss: 2,
};

function formatAgeChip(ageOrVintage: string | null): string | null {
  if (!ageOrVintage) return null;
  const trimmed = ageOrVintage.trim();
  if (!trimmed) return null;
  return /^\d{1,2}$/.test(trimmed) ? `${trimmed} yr` : trimmed;
}

function isAgeAlreadyInName(name: string, ageOrVintage: string): boolean {
  const trimmed = ageOrVintage.trim();
  if (!trimmed) return false;
  const escaped = trimmed.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  if (new RegExp(`\\b${escaped}\\b`, "i").test(name)) return true;
  const numericAge = trimmed.match(/^(\d{1,2})\s*(?:yr|yrs|year|years|yo)?$/i);
  if (numericAge) {
    return new RegExp(`\\b${numericAge[1]}\\b`, "i").test(name);
  }
  return false;
}

function formatCategoryLabel(category: string): string {
  const trimmed = category.trim();
  if (trimmed === trimmed.toLowerCase()) {
    return trimmed.replace(/\b\w/g, (ch) => ch.toUpperCase());
  }
  return trimmed;
}

function formatEnrichmentSource(source: string): string {
  const trimmed = source.trim();
  const normalized = trimmed.toLowerCase().replace(/[\s_-]+/g, "_");
  switch (normalized) {
    case "cache":
    case "db_cache":
    case "sqlite_cache":
      return "Cached";
    case "dramlog":
    case "dramlog_api":
    case "dramlog_web":
      return "DramLog";
    case "dramlog+gemini":
    case "dramlog_gemini":
    case "dramlog_+_gemini":
      return "DramLog + Gemini";
    case "gemini":
    case "gemini_search":
    case "gemini_grounding":
      return "Gemini";
    default:
      return trimmed.replace(/\s*\+\s*/g, " + ").replace(/_/g, " ");
  }
}

function formatProviderModel(provider: string | null, modelUsed: string | null): string {
  const cleanModel = modelUsed ? modelUsed.replace(/^@cf\/cloudflare\//, "") : null;
  if (provider === "clairic_yolo") {
    return cleanModel ? `yolo11s + ${cleanModel}` : "yolo11s + clairic";
  }
  if (provider && cleanModel) {
    return `${provider} + ${cleanModel}`;
  }
  return cleanModel || provider || "Unknown";
}

function formatLatency(ms: number | null): string {
  if (ms == null || !Number.isFinite(ms)) return "—";
  return `${Math.round(ms).toLocaleString("en-IN")} ms`;
}

function formatTotalTime(ms: number | null): string {
  if (ms == null || !Number.isFinite(ms)) return "—";
  if (ms >= 10000) {
    return `${(ms / 1000).toFixed(1)} s`;
  }
  return `${Math.round(ms).toLocaleString("en-IN")} ms`;
}

function matchBadgeLabel(type: MatchType): string {
  if (type === "exact") return "Exact match";
  if (type === "likely") return "Likely match";
  return "Near miss";
}

function matchShortLabel(type: MatchType): string {
  if (type === "exact") return "Exact";
  if (type === "likely") return "Likely";
  return "Near miss";
}

function matchTagClasses(type: MatchType): string {
  if (type === "exact") {
    return "border-[var(--match-exact-border)] bg-[var(--match-exact-bg)] text-[var(--match-exact)]";
  }
  if (type === "likely") {
    return "border-[var(--match-likely-border)] bg-[var(--match-likely-bg)] text-[var(--match-likely)]";
  }
  return "border-dashed border-[var(--match-near-border)] bg-[var(--match-near-bg)] text-[var(--match-near)]";
}

export function ScanResultView({
  scan,
  wishlists,
  onNewScan,
  onRematch,
  onToggleFound,
  onQuickAddBottleToWishlist,
  onDeleteScan,
}: ScanResultViewProps) {
  const [activeTab, setActiveTab] = useState<InspectorTab>("bottles");
  const [hoveredBottleId, setHoveredBottleId] = useState<string | null>(null);
  const [selectedBottleId, setSelectedBottleId] = useState<string | null>(null);
  const [shelfSearch, setShelfSearch] = useState("");
  const [wishlistStatusFilter, setWishlistStatusFilter] = useState<"all" | "wanted" | "found">(
    "all"
  );
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const [rematchScope, setRematchScope] = useState<string>(scan.wishlist_id ?? "");
  const [rematching, setRematching] = useState(false);
  const [togglingIds, setTogglingIds] = useState<Set<string>>(new Set());
  const [addingBottleIds, setAddingBottleIds] = useState<Set<string>>(new Set());
  const [addedBottleIds, setAddedBottleIds] = useState<Set<string>>(new Set());

  const detailsContainerRef = useRef<HTMLDivElement>(null);
  const bottleCardRefs = useRef<Map<string, HTMLDivElement>>(new Map());
  const matchCardRefs = useRef<Map<string, HTMLDivElement>>(new Map());

  useEffect(() => {
    setRematchScope(scan.wishlist_id ?? "");
  }, [scan.id, scan.wishlist_id]);

  // Close details popover on outside click or Escape
  useEffect(() => {
    if (!detailsOpen) {
      setConfirmDelete(false);
      return;
    }
    const handlePointerDown = (event: MouseEvent) => {
      if (
        detailsContainerRef.current &&
        !detailsContainerRef.current.contains(event.target as Node)
      ) {
        setDetailsOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setDetailsOpen(false);
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [detailsOpen]);

  const primaryMatches = useMemo(
    () => scan.matches.filter((m) => m.match_type === "exact" || m.match_type === "likely"),
    [scan.matches]
  );
  const nearMisses = useMemo(
    () => scan.matches.filter((m) => m.match_type === "near_miss"),
    [scan.matches]
  );
  const orderedMatches = useMemo(
    () => [...primaryMatches, ...nearMisses],
    [primaryMatches, nearMisses]
  );

  // Map wishlist_item_id -> strongest match so Wishlist tab shows live spotted tags
  const bestMatchByWishlistItemId = useMemo(() => {
    const map = new Map<string, ScanMatch>();
    for (const m of orderedMatches) {
      const existing = map.get(m.wishlist_item_id);
      if (
        !existing ||
        MATCH_PRIORITY[m.match_type] < MATCH_PRIORITY[existing.match_type] ||
        (m.match_type === existing.match_type && m.confidence > existing.confidence)
      ) {
        map.set(m.wishlist_item_id, m);
      }
    }
    return map;
  }, [orderedMatches]);

  // Deterministic #1, #2... marker numbers for shelf overlay & cards
  const matchIndexByBottleId = useMemo(() => {
    const map = new Map<string, { index: number; matchType: MatchType; wishlistName: string }>();
    let idx = 1;
    for (const m of orderedMatches) {
      if (!map.has(m.detected_bottle_id)) {
        map.set(m.detected_bottle_id, {
          index: idx++,
          matchType: m.match_type,
          wishlistName: m.wishlist_item_name,
        });
      }
    }
    return map;
  }, [orderedMatches]);

  const filteredShelfBottles = useMemo(() => {
    const q = shelfSearch.trim().toLowerCase();
    if (!q) return scan.detected_bottles;
    return scan.detected_bottles.filter(
      (b) =>
        b.canonical_name.toLowerCase().includes(q) ||
        (b.brand?.toLowerCase().includes(q) ?? false) ||
        (b.expression?.toLowerCase().includes(q) ?? false) ||
        (b.raw_visible_text?.toLowerCase().includes(q) ?? false) ||
        (b.category?.toLowerCase().includes(q) ?? false) ||
        (b.distillery?.toLowerCase().includes(q) ?? false) ||
        (b.region?.toLowerCase().includes(q) ?? false) ||
        (b.country?.toLowerCase().includes(q) ?? false) ||
        (b.cask_type?.toLowerCase().includes(q) ?? false) ||
        (b.tasting_notes?.toLowerCase().includes(q) ?? false)
    );
  }, [scan.detected_bottles, shelfSearch]);

  const filteredWishlistItems = useMemo(() => {
    if (wishlistStatusFilter === "all") return scan.wishlist_items;
    return scan.wishlist_items.filter((item) => item.status === wishlistStatusFilter);
  }, [scan.wishlist_items, wishlistStatusFilter]);

  const defaultAddWishlistId = scan.wishlist_id || wishlists[0]?.id || "";

  // Scroll the selected bottle card into view smoothly when selected from the left photo
  useEffect(() => {
    if (!selectedBottleId) return;
    const raf = window.requestAnimationFrame(() => {
      if (activeTab === "bottles") {
        const el = bottleCardRefs.current.get(selectedBottleId);
        el?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      } else if (activeTab === "matches") {
        const firstMatch = orderedMatches.find((m) => m.detected_bottle_id === selectedBottleId);
        if (firstMatch) {
          const el = matchCardRefs.current.get(firstMatch.id);
          el?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      }
    });
    return () => window.cancelAnimationFrame(raf);
  }, [selectedBottleId, activeTab, orderedMatches]);

  const handleSelectBottleFromStage = (bottleId: string | null) => {
    setSelectedBottleId(bottleId);
    if (!bottleId) return;

    if (activeTab === "matches") {
      const hasMatch = orderedMatches.some((m) => m.detected_bottle_id === bottleId);
      if (!hasMatch) {
        setActiveTab("bottles");
        if (
          shelfSearch.trim() &&
          !filteredShelfBottles.some((b) => b.id === bottleId)
        ) {
          setShelfSearch("");
        }
      }
      return;
    }

    if (activeTab === "wishlist") {
      setActiveTab("bottles");
    }

    if (
      shelfSearch.trim() &&
      !filteredShelfBottles.some((b) => b.id === bottleId)
    ) {
      setShelfSearch("");
    }
  };

  const handleRematch = async (newScope: string) => {
    setRematchScope(newScope);
    setRematching(true);
    try {
      await onRematch(scan.id, newScope || null);
    } finally {
      setRematching(false);
    }
  };

  const handleToggleFound = async (itemId: string, currentlyFound: boolean) => {
    setTogglingIds((prev) => new Set(prev).add(itemId));
    try {
      await onToggleFound(itemId, currentlyFound);
    } finally {
      setTogglingIds((prev) => {
        const next = new Set(prev);
        next.delete(itemId);
        return next;
      });
    }
  };

  const handleAddDetected = async (bottle: DetectedBottle) => {
    if (!defaultAddWishlistId || addingBottleIds.has(bottle.id) || addedBottleIds.has(bottle.id)) {
      return;
    }
    setAddingBottleIds((prev) => new Set(prev).add(bottle.id));
    try {
      await onQuickAddBottleToWishlist(bottle, defaultAddWishlistId);
      setAddedBottleIds((prev) => new Set(prev).add(bottle.id));
    } finally {
      setAddingBottleIds((prev) => {
        const next = new Set(prev);
        next.delete(bottle.id);
        return next;
      });
    }
  };

  const handleConfirmDelete = async () => {
    setDeleting(true);
    try {
      await onDeleteScan(scan.id);
    } finally {
      setDeleting(false);
    }
  };

  const uniqueSubtitle =
    scan.raw_bottle_count > scan.bottle_count
      ? `${scan.bottle_count} unique / ${scan.raw_bottle_count} raw`
      : `${scan.bottle_count} ${scan.bottle_count === 1 ? "bottle" : "bottles"}`;

  const isEnriching = scan.enrichment_status === "enriching";
  const hasMatches = orderedMatches.length > 0;

  const telemetryRows: { label: string; value: string; warn?: boolean }[] = [
    { label: "YOLO latency", value: formatLatency(scan.yolo_latency_ms) },
    { label: "Clairic latency", value: formatLatency(scan.clairic_latency_ms) },
    { label: "Total time", value: formatTotalTime(scan.processing_ms) },
    {
      label: "Unique / raw bottles",
      value: `${scan.bottle_count} / ${Math.max(scan.raw_bottle_count, scan.bottle_count)}`,
    },
    { label: "Clairic passes", value: scan.vlm_passes != null ? String(scan.vlm_passes) : "—" },
    { label: "Truncated", value: scan.vlm_truncated ? "Yes" : "No", warn: scan.vlm_truncated },
    {
      label: "Input tokens",
      value:
        scan.vlm_input_tokens != null ? scan.vlm_input_tokens.toLocaleString("en-IN") : "—",
    },
    {
      label: "Image tokens",
      value:
        scan.vlm_image_tokens != null ? scan.vlm_image_tokens.toLocaleString("en-IN") : "—",
    },
  ];

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1.85fr)_minmax(380px,456px)] lg:h-[calc(100dvh-56px)] lg:overflow-hidden bg-[var(--bg-canvas)] animate-cellar-reveal">
      {/* Left Stage: Full-viewport non-scrolling annotated shelf photo */}
      <div className="h-[52vh] min-h-[340px] lg:min-h-0 lg:h-full lg:overflow-hidden bg-[var(--stage-backdrop)]">
        <AnnotatedShelfViewer
          imageUrl={scan.image_url}
          filename={scan.original_filename}
          imageWidth={scan.image_width}
          imageHeight={scan.image_height}
          bottles={scan.detected_bottles}
          matches={scan.matches}
          matchIndexByBottleId={matchIndexByBottleId}
          hoveredBottleId={hoveredBottleId}
          selectedBottleId={selectedBottleId}
          onHoverBottle={setHoveredBottleId}
          onSelectBottle={handleSelectBottleFromStage}
        />
      </div>

      {/* Right Column: Tabbed Inspector */}
      <aside className="flex flex-col min-h-[520px] lg:min-h-0 lg:h-full lg:overflow-hidden border-t lg:border-t-0 lg:border-l border-[var(--border-hairline)] bg-[var(--bg-surface)]">
        {/* Compact Top Bar */}
        <div
          ref={detailsContainerRef}
          className="relative shrink-0 border-b border-[var(--border-hairline)] px-4 py-3"
        >
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 flex-1 space-y-1">
              <h1
                className="truncate font-mono text-xs font-medium text-[var(--ink-primary)]"
                title={scan.original_filename}
              >
                {scan.original_filename}
              </h1>
              <div className="flex flex-wrap items-center gap-3">
                <span className="font-mono text-xs text-[var(--ink-muted)]">
                  {uniqueSubtitle}
                </span>
                {isEnriching && (
                  <span className="inline-flex items-center gap-2 text-xs text-[var(--ink-secondary)]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--accent-brass)] animate-cellar-breathe" />
                    <span>Fetching notes &amp; prices</span>
                  </span>
                )}
              </div>
            </div>

            <button
              type="button"
              onClick={() => setDetailsOpen((open) => !open)}
              aria-expanded={detailsOpen}
              className={`relative shrink-0 flex h-8 items-center gap-2 rounded-lg border px-3 text-xs font-medium transition-colors duration-150 ease-unslop cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)] ${
                detailsOpen
                  ? "border-[var(--border-strong)] bg-[var(--bg-elevated)] text-[var(--ink-primary)]"
                  : "border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
              }`}
            >
              <SlidersHorizontal strokeWidth={1.5} className="h-4 w-4 shrink-0" />
              <span>Details</span>
              {scan.vlm_truncated && (
                <span
                  aria-label="Output truncated warning"
                  className="h-2 w-2 rounded-full bg-[var(--match-likely)]"
                />
              )}
            </button>
          </div>

          {/* 1-click Details Popover with aligned telemetry table */}
          {detailsOpen && (
            <div className="absolute right-4 top-full z-40 mt-2 w-[344px] max-w-[calc(100vw-2rem)] rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-float)] space-y-4">
              <div className="flex items-start justify-between gap-2">
                <div className="space-y-0.5">
                  <h2 className="text-sm font-medium text-[var(--ink-primary)]">Scan details</h2>
                  <p className="font-mono text-xs text-[var(--ink-muted)]">
                    {formatProviderModel(scan.provider, scan.model_used)}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setDetailsOpen(false)}
                  className="flex h-6 w-6 items-center justify-center rounded-[6px] text-[var(--ink-muted)] transition-colors duration-150 ease-unslop hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)] cursor-pointer"
                  aria-label="Close details"
                >
                  <X strokeWidth={1.5} className="h-4 w-4" />
                </button>
              </div>

              <div className="divide-y divide-[var(--border-hairline)] rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3">
                {telemetryRows.map((row) => (
                  <div
                    key={row.label}
                    className="flex h-8 items-center justify-between gap-3 text-xs"
                  >
                    <span className="text-[var(--ink-secondary)]">{row.label}</span>
                    <span
                      className={`font-mono ${
                        row.warn ? "font-medium text-[var(--match-likely)]" : "text-[var(--ink-primary)]"
                      }`}
                    >
                      {row.value}
                    </span>
                  </div>
                ))}
              </div>

              {scan.vlm_truncated && (
                <div className="flex items-start gap-2 rounded-lg border border-[var(--match-likely-border)] bg-[var(--match-likely-bg)] p-3 text-xs text-[var(--ink-secondary)]">
                  <AlertTriangle
                    strokeWidth={1.5}
                    className="mt-0.5 h-4 w-4 shrink-0 text-[var(--match-likely)]"
                  />
                  <p className="leading-relaxed">
                    <span className="font-medium text-[var(--ink-primary)]">Output truncated:</span>{" "}
                    A batch reached the model limit. Lower{" "}
                    <span className="font-mono text-[var(--ink-primary)]">
                      CLAIRIC_CROP_BATCH_SIZE
                    </span>{" "}
                    or{" "}
                    <span className="font-mono text-[var(--ink-primary)]">
                      CLAIRIC_CROP_MAX_HEIGHT
                    </span>{" "}
                    in backend settings if bottles are missing.
                  </p>
                </div>
              )}

              {/* Wishlist scope & re-match inside Details */}
              <div className="space-y-2">
                <label className="block text-xs text-[var(--ink-muted)]">Wishlist match scope</label>
                <div className="flex items-center gap-2">
                  <select
                    value={rematchScope}
                    disabled={rematching}
                    onChange={(e) => void handleRematch(e.target.value)}
                    className="h-8 flex-1 min-w-0 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none cursor-pointer"
                  >
                    <option value="">All wishlists</option>
                    {wishlists.map((wl) => (
                      <option key={wl.id} value={wl.id}>
                        {wl.name}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    disabled={rematching}
                    onClick={() => void handleRematch(rematchScope)}
                    className="shrink-0 flex h-8 items-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-3 text-xs font-medium text-[var(--ink-primary)] transition-colors duration-150 ease-unslop hover:border-[var(--border-strong)] disabled:opacity-50 cursor-pointer"
                  >
                    {rematching ? (
                      <Loader2 strokeWidth={1.5} className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <RefreshCw strokeWidth={1.5} className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                    )}
                    <span>Re-match</span>
                  </button>
                </div>
              </div>

              {/* Footer actions */}
              <div className="flex items-center justify-between gap-2 border-t border-[var(--border-hairline)] pt-3">
                <button
                  type="button"
                  onClick={() => {
                    setDetailsOpen(false);
                    onNewScan();
                  }}
                  className="text-xs font-medium text-[var(--ink-secondary)] transition-colors duration-150 ease-unslop hover:text-[var(--ink-primary)] cursor-pointer"
                >
                  Scan another photo
                </button>

                {confirmDelete ? (
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={deleting}
                      onClick={() => setConfirmDelete(false)}
                      className="h-8 rounded-lg px-2 text-xs text-[var(--ink-muted)] hover:text-[var(--ink-primary)] cursor-pointer"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      disabled={deleting}
                      onClick={() => void handleConfirmDelete()}
                      className="flex h-8 items-center gap-2 rounded-lg border border-[var(--danger-border)] bg-[var(--danger-bg)] px-3 text-xs font-medium text-[var(--danger)] transition-colors duration-150 ease-unslop hover:bg-[var(--danger)]/15 disabled:opacity-50 cursor-pointer"
                    >
                      {deleting ? (
                        <Loader2 strokeWidth={1.5} className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Trash2 strokeWidth={1.5} className="h-3.5 w-3.5" />
                      )}
                      <span>Confirm delete</span>
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmDelete(true)}
                    className="flex h-8 items-center gap-2 rounded-lg px-2 text-xs text-[var(--ink-muted)] transition-colors duration-150 ease-unslop hover:bg-[var(--danger-bg)] hover:text-[var(--danger)] cursor-pointer"
                  >
                    <Trash2 strokeWidth={1.5} className="h-4 w-4" />
                    <span>Delete scan</span>
                  </button>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Segmented Control Tabs (8px outer, 2px pad, 6px inner, mono counts) */}
        <div className="shrink-0 px-4 pt-3 pb-3">
          <div
            role="tablist"
            aria-label="Shelf inspection views"
            className="grid grid-cols-3 gap-0.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-deep)] p-0.5"
          >
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "bottles"}
              onClick={() => setActiveTab("bottles")}
              className={`flex h-8 items-center justify-center gap-2 rounded-[6px] px-2 text-xs transition-colors duration-150 ease-unslop cursor-pointer ${
                activeTab === "bottles"
                  ? "bg-[var(--bg-elevated)] font-medium text-[var(--ink-primary)] shadow-[var(--highlight-top)]"
                  : "font-normal text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
              }`}
            >
              <span>Bottles</span>
              <span className="font-mono text-xs text-[var(--ink-muted)]">
                {scan.detected_bottles.length}
              </span>
            </button>

            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "matches"}
              onClick={() => setActiveTab("matches")}
              className={`flex h-8 items-center justify-center gap-2 rounded-[6px] px-2 text-xs transition-colors duration-150 ease-unslop cursor-pointer ${
                activeTab === "matches"
                  ? "bg-[var(--bg-elevated)] font-medium text-[var(--ink-primary)] shadow-[var(--highlight-top)]"
                  : "font-normal text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
              }`}
            >
              <span>Matches</span>
              <span
                className={`font-mono text-xs ${
                  hasMatches ? "font-medium text-[var(--match-exact)]" : "text-[var(--ink-muted)]"
                }`}
              >
                {orderedMatches.length}
              </span>
            </button>

            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "wishlist"}
              onClick={() => setActiveTab("wishlist")}
              className={`flex h-8 items-center justify-center gap-2 rounded-[6px] px-2 text-xs transition-colors duration-150 ease-unslop cursor-pointer ${
                activeTab === "wishlist"
                  ? "bg-[var(--bg-elevated)] font-medium text-[var(--ink-primary)] shadow-[var(--highlight-top)]"
                  : "font-normal text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
              }`}
            >
              <span>Wishlist</span>
              <span className="font-mono text-xs text-[var(--ink-muted)]">
                {scan.wishlist_items.length}
              </span>
            </button>
          </div>
        </div>

        {/* TAB 1: Bottles */}
        {activeTab === "bottles" && (
          <div className="flex-1 min-h-0 flex flex-col">
            <div className="shrink-0 px-4 pb-3">
              <div className="relative flex items-center">
                <Search
                  strokeWidth={1.5}
                  className="pointer-events-none absolute left-3 h-4 w-4 text-[var(--ink-muted)]"
                />
                <input
                  type="text"
                  value={shelfSearch}
                  onChange={(e) => setShelfSearch(e.target.value)}
                  placeholder="Filter shelf"
                  className="h-9 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] pl-9 pr-8 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] transition-colors duration-150 ease-unslop focus:border-[var(--border-strong)] focus:outline-none"
                />
                {shelfSearch && (
                  <button
                    type="button"
                    onClick={() => setShelfSearch("")}
                    aria-label="Clear filter"
                    className="absolute right-2 flex h-6 w-6 items-center justify-center rounded-[6px] text-[var(--ink-muted)] hover:text-[var(--ink-primary)] cursor-pointer"
                  >
                    <X strokeWidth={1.5} className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            </div>

            <div className="flex-1 min-h-0 overflow-y-auto px-4 pb-5 space-y-2">
              {filteredShelfBottles.length === 0 ? (
                <div className="rounded-xl border border-dashed border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-6 py-10 text-center space-y-1">
                  <p className="text-sm font-medium text-[var(--ink-primary)]">
                    {scan.detected_bottles.length === 0
                      ? "No bottles detected on this shelf"
                      : "No matching bottles"}
                  </p>
                  <p className="text-xs text-[var(--ink-muted)]">
                    {scan.detected_bottles.length === 0
                      ? "Try uploading a closer view with clearer label light"
                      : "Filter by bottle name, distillery, region, or cask"}
                  </p>
                </div>
              ) : (
                filteredShelfBottles.map((b) => {
                  const marker = matchIndexByBottleId.get(b.id);
                  const isFocused = hoveredBottleId === b.id || selectedBottleId === b.id;
                  const alreadyAdded = addedBottleIds.has(b.id);
                  const adding = addingBottleIds.has(b.id);

                  const priceLabel = formatBottlePriceInr(b);
                  const ageChip =
                    b.age_or_vintage && !isAgeAlreadyInName(b.canonical_name, b.age_or_vintage)
                      ? formatAgeChip(b.age_or_vintage)
                      : null;

                  const location = [b.region, b.country].filter(Boolean).join(", ");
                  const showDistillery =
                    Boolean(b.distillery) &&
                    !b.canonical_name.toLowerCase().includes(b.distillery!.toLowerCase());

                  const originItems: string[] = [];
                  if (b.category) originItems.push(formatCategoryLabel(b.category));
                  if (showDistillery && b.distillery) originItems.push(b.distillery);
                  if (location) originItems.push(location);

                  const fallbackSubtitle = [b.brand, b.expression].filter(Boolean).join(", ");
                  const showFallbackSubtitle =
                    originItems.length === 0 &&
                    !b.cask_type &&
                    Boolean(fallbackSubtitle) &&
                    fallbackSubtitle.toLowerCase() !== b.canonical_name.toLowerCase();

                  const isPendingEnrichment =
                    b.enrichment_status === "pending" && scan.enrichment_status === "enriching";
                  const sourceLabel = b.enrichment_source
                    ? formatEnrichmentSource(b.enrichment_source)
                    : null;
                  const hasValidSourceUrl = Boolean(
                    b.enrichment_url && /^https?:\/\//i.test(b.enrichment_url)
                  );

                  return (
                    <div
                      key={b.id}
                      ref={(el) => {
                        if (el) {
                          bottleCardRefs.current.set(b.id, el);
                        } else {
                          bottleCardRefs.current.delete(b.id);
                        }
                      }}
                      onMouseEnter={() => setHoveredBottleId(b.id)}
                      onMouseLeave={() =>
                        setHoveredBottleId((cur) => (cur === b.id ? null : cur))
                      }
                      onClick={() =>
                        setSelectedBottleId((cur) => (cur === b.id ? null : b.id))
                      }
                      className={`rounded-xl border p-4 transition-colors duration-150 ease-unslop cursor-pointer ${
                        isFocused
                          ? "bg-[var(--bg-elevated)] border-[var(--border-strong)] shadow-[var(--highlight-top)]"
                          : "bg-[var(--bg-canvas)] border-[var(--border-hairline)] hover:bg-[var(--bg-elevated)]/60 hover:border-[var(--border-strong)]"
                      }`}
                    >
                      {/* Top row: Bottle name + quick-add */}
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0 flex-1">
                          <h3 className="text-sm font-medium leading-snug text-[var(--ink-primary)]">
                            {b.canonical_name}
                          </h3>
                        </div>

                        {defaultAddWishlistId && !marker && (
                          <button
                            type="button"
                            disabled={alreadyAdded || adding}
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleAddDetected(b);
                            }}
                            className={`shrink-0 flex h-8 w-8 items-center justify-center rounded-lg border transition-colors duration-150 ease-unslop cursor-pointer disabled:cursor-default ${
                              alreadyAdded
                                ? "border-[var(--match-exact-border)] bg-[var(--match-exact-bg)] text-[var(--match-exact)]"
                                : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
                            }`}
                            title={alreadyAdded ? "Added to wishlist" : "Add to wishlist"}
                            aria-label={alreadyAdded ? "Added to wishlist" : "Add to wishlist"}
                          >
                            {adding ? (
                              <Loader2 strokeWidth={1.5} className="h-4 w-4 animate-spin" />
                            ) : alreadyAdded ? (
                              <Check strokeWidth={1.75} className="h-4 w-4" />
                            ) : (
                              <Plus strokeWidth={1.5} className="h-4 w-4" />
                            )}
                          </button>
                        )}
                      </div>

                      {/* Key metrics row */}
                      {(priceLabel ||
                        b.abv != null ||
                        ageChip ||
                        b.low_confidence ||
                        marker) && (
                        <div className="mt-2 flex flex-wrap items-center gap-2 font-mono text-xs">
                          {priceLabel && (
                            <span className="font-medium text-[var(--accent-brass)]">
                              {priceLabel}
                            </span>
                          )}
                          {b.abv != null && (
                            <span className="text-[var(--ink-secondary)]">
                              {b.abv.toFixed(1)}% ABV
                            </span>
                          )}
                          {ageChip && (
                            <span className="text-[var(--ink-muted)]">{ageChip}</span>
                          )}
                          {marker && (
                            <span
                              className={`inline-flex items-center gap-1 rounded-[6px] border px-2 py-0.5 font-sans text-xs font-medium ${matchTagClasses(
                                marker.matchType
                              )}`}
                            >
                              <span className="font-mono">#{marker.index}</span>
                              <span>{matchBadgeLabel(marker.matchType)}</span>
                            </span>
                          )}
                          {b.low_confidence && (
                            <span className="inline-flex items-center rounded-[6px] border border-[var(--match-likely-border)] bg-[var(--match-likely-bg)] px-2 py-0.5 font-sans text-xs text-[var(--match-likely)]">
                              Low confidence
                            </span>
                          )}
                        </div>
                      )}

                      {/* Origin & Cask row */}
                      {(originItems.length > 0 || b.cask_type) && (
                        <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[var(--ink-secondary)]">
                          {[...originItems, ...(b.cask_type ? [b.cask_type] : [])].map(
                            (item, idx, arr) => (
                              <span key={`${b.id}-meta-${idx}`}>
                                {item}
                                {idx < arr.length - 1 ? " ·" : ""}
                              </span>
                            )
                          )}
                        </div>
                      )}

                      {showFallbackSubtitle && (
                        <p className="mt-2 text-xs text-[var(--ink-secondary)] truncate">
                          {fallbackSubtitle}
                        </p>
                      )}

                      {/* Tasting notes */}
                      {b.tasting_notes && (
                        <p className="mt-2 text-xs text-[var(--ink-muted)] leading-relaxed line-clamp-2">
                          {b.tasting_notes}
                        </p>
                      )}

                      {/* Pending enrichment */}
                      {isPendingEnrichment && (
                        <p className="mt-2 text-xs text-[var(--ink-muted)] animate-cellar-breathe">
                          Fetching ABV, cask &amp; tasting notes
                        </p>
                      )}

                      {/* Subtle footer: source tag */}
                      {sourceLabel && !isPendingEnrichment && (
                        <div className="mt-3 flex items-center justify-end">
                          {hasValidSourceUrl ? (
                            <a
                              href={b.enrichment_url!}
                              target="_blank"
                              rel="noopener noreferrer"
                              onClick={(e) => e.stopPropagation()}
                              className="inline-flex items-center gap-1 text-xs text-[var(--ink-muted)] transition-colors duration-150 ease-unslop hover:text-[var(--ink-primary)]"
                              title={`Open ${sourceLabel} reference`}
                            >
                              <span>{sourceLabel}</span>
                              <ExternalLink strokeWidth={1.5} className="h-3 w-3" />
                            </a>
                          ) : (
                            <span className="text-xs text-[var(--ink-muted)]">{sourceLabel}</span>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}

        {/* TAB 2: Matches */}
        {activeTab === "matches" && (
          <div className="flex-1 min-h-0 flex flex-col">
            {/* Scope selector + Re-match bar */}
            <div className="shrink-0 px-4 pb-3 flex items-center gap-2">
              <select
                value={rematchScope}
                disabled={rematching}
                onChange={(e) => void handleRematch(e.target.value)}
                aria-label="Wishlist match scope"
                className="h-9 flex-1 min-w-0 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none cursor-pointer"
              >
                <option value="">All wishlists</option>
                {wishlists.map((wl) => (
                  <option key={wl.id} value={wl.id}>
                    {wl.name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={rematching}
                onClick={() => void handleRematch(rematchScope)}
                className="shrink-0 flex h-9 items-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-3 text-xs font-medium text-[var(--ink-primary)] transition-colors duration-150 ease-unslop hover:border-[var(--border-strong)] disabled:opacity-50 cursor-pointer"
              >
                {rematching ? (
                  <Loader2 strokeWidth={1.5} className="h-4 w-4 animate-spin" />
                ) : (
                  <RefreshCw strokeWidth={1.5} className="h-4 w-4 text-[var(--ink-secondary)]" />
                )}
                <span>Re-match</span>
              </button>
            </div>

            <div className="flex-1 min-h-0 overflow-y-auto px-4 pb-5 space-y-2">
              {orderedMatches.length === 0 ? (
                <div className="rounded-xl border border-dashed border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-6 py-10 text-center space-y-1">
                  <p className="text-sm font-medium text-[var(--ink-primary)]">
                    No wishlist matches on this shelf
                  </p>
                  <p className="text-xs text-[var(--ink-muted)] leading-relaxed">
                    Browse all {scan.detected_bottles.length} detected bottles or switch wishlist
                    scope above
                  </p>
                </div>
              ) : (
                orderedMatches.map((m) => {
                  const marker = matchIndexByBottleId.get(m.detected_bottle_id);
                  const isFocused =
                    hoveredBottleId === m.detected_bottle_id ||
                    selectedBottleId === m.detected_bottle_id;
                  const isFound = m.wishlist_item_status === "found";
                  const busy = togglingIds.has(m.wishlist_item_id);
                  const isNear = m.match_type === "near_miss";

                  const shelfPrice = formatBottlePriceInr(m.detected_bottle);
                  const targetPrice = formatTargetPriceInr(m.wishlist_item_target_price);
                  const namesDiffer =
                    m.detected_bottle.canonical_name.toLowerCase() !==
                    m.wishlist_item_name.toLowerCase();

                  return (
                    <div
                      key={m.id}
                      ref={(el) => {
                        if (el) {
                          matchCardRefs.current.set(m.id, el);
                        } else {
                          matchCardRefs.current.delete(m.id);
                        }
                      }}
                      onMouseEnter={() => setHoveredBottleId(m.detected_bottle_id)}
                      onMouseLeave={() =>
                        setHoveredBottleId((cur) =>
                          cur === m.detected_bottle_id ? null : cur
                        )
                      }
                      onClick={() =>
                        setSelectedBottleId((cur) =>
                          cur === m.detected_bottle_id ? null : m.detected_bottle_id
                        )
                      }
                      className={`rounded-xl border p-4 transition-colors duration-150 ease-unslop cursor-pointer ${
                        isFocused
                          ? "bg-[var(--bg-elevated)] border-[var(--border-strong)] shadow-[var(--highlight-top)]"
                          : "bg-[var(--bg-canvas)] border-[var(--border-hairline)] hover:bg-[var(--bg-elevated)]/60 hover:border-[var(--border-strong)]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`inline-flex items-center gap-1 rounded-[6px] border px-2 py-0.5 text-xs font-medium ${matchTagClasses(
                            m.match_type
                          )}`}
                        >
                          {marker && <span className="font-mono">#{marker.index}</span>}
                          <span>{matchBadgeLabel(m.match_type)}</span>
                        </span>

                        {!isNear && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleToggleFound(m.wishlist_item_id, isFound);
                            }}
                            className={`shrink-0 inline-flex h-8 items-center gap-2 rounded-lg border px-3 text-xs font-medium transition-colors duration-150 ease-unslop cursor-pointer disabled:opacity-50 ${
                              isFound
                                ? "border-[var(--match-exact-border)] bg-[var(--match-exact-bg)] text-[var(--match-exact)]"
                                : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                            }`}
                          >
                            {busy ? (
                              <Loader2 strokeWidth={1.5} className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Check strokeWidth={1.75} className="h-3.5 w-3.5" />
                            )}
                            <span>{isFound ? "Found" : "Mark found"}</span>
                          </button>
                        )}
                      </div>

                      <div className="mt-2">
                        <h3 className="text-sm font-medium leading-snug text-[var(--ink-primary)]">
                          {m.wishlist_item_name}
                        </h3>
                        {namesDiffer && (
                          <p className="mt-1 text-xs text-[var(--ink-secondary)]">
                            On shelf: {m.detected_bottle.canonical_name}
                          </p>
                        )}
                      </div>

                      {/* Prices & confidence */}
                      <div className="mt-2 flex flex-wrap items-center gap-3 font-mono text-xs">
                        {shelfPrice && (
                          <span className="font-medium text-[var(--accent-brass)]">
                            {shelfPrice}
                          </span>
                        )}
                        {targetPrice && (
                          <span className="text-[var(--ink-secondary)]">Target {targetPrice}</span>
                        )}
                        <span className="text-[var(--ink-muted)]">
                          {Math.round(m.confidence * 100)}% match
                        </span>
                      </div>

                      {/* Near-miss variant difference callout */}
                      {m.variant_diff && (
                        <div className="mt-3 flex items-start gap-2 rounded-lg border border-dashed border-[var(--match-near-border)] bg-[var(--match-near-bg)] px-3 py-2 text-xs text-[var(--match-near)]">
                          <AlertCircle strokeWidth={1.5} className="mt-0.5 h-4 w-4 shrink-0" />
                          <span className="leading-snug">{m.variant_diff}</span>
                        </div>
                      )}

                      {m.reason && (
                        <p className="mt-2 text-xs text-[var(--ink-muted)] leading-relaxed">
                          {m.reason}
                        </p>
                      )}

                      <div className="mt-2 flex items-center justify-between text-xs text-[var(--ink-muted)]">
                        <span>{m.wishlist_name}</span>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}

        {/* TAB 3: Wishlist */}
        {activeTab === "wishlist" && (
          <div className="flex-1 min-h-0 flex flex-col">
            <div className="shrink-0 px-4 pb-3 flex items-center justify-between gap-2">
              <div className="flex items-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-deep)] p-0.5 gap-0.5">
                {(
                  [
                    { id: "all", label: "All" },
                    { id: "wanted", label: "Wanted" },
                    { id: "found", label: "Found" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setWishlistStatusFilter(opt.id)}
                    className={`h-8 rounded-[6px] px-3 text-xs transition-colors duration-150 ease-unslop cursor-pointer ${
                      wishlistStatusFilter === opt.id
                        ? "bg-[var(--bg-elevated)] font-medium text-[var(--ink-primary)] shadow-[var(--highlight-top)]"
                        : "font-normal text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <span className="font-mono text-xs text-[var(--ink-muted)]">
                {bestMatchByWishlistItemId.size} spotted
              </span>
            </div>

            <div className="flex-1 min-h-0 overflow-y-auto px-4 pb-5 space-y-2">
              {filteredWishlistItems.length === 0 ? (
                <div className="rounded-xl border border-dashed border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-6 py-10 text-center space-y-1">
                  <p className="text-sm font-medium text-[var(--ink-primary)]">
                    No wishlist bottles in this view
                  </p>
                  <p className="text-xs text-[var(--ink-muted)]">
                    Add bottles in Wishlists, then re-match this shelf
                  </p>
                </div>
              ) : (
                filteredWishlistItems.map((item) => {
                  const match = bestMatchByWishlistItemId.get(item.id);
                  const isFound = item.status === "found";
                  const busy = togglingIds.has(item.id);
                  const targetPrice = formatTargetPriceInr(item.target_price);
                  const isFocused =
                    match != null &&
                    (hoveredBottleId === match.detected_bottle_id ||
                      selectedBottleId === match.detected_bottle_id);

                  return (
                    <div
                      key={item.id}
                      onMouseEnter={() => {
                        if (match) setHoveredBottleId(match.detected_bottle_id);
                      }}
                      onMouseLeave={() => {
                        if (match) {
                          setHoveredBottleId((cur) =>
                            cur === match.detected_bottle_id ? null : cur
                          );
                        }
                      }}
                      onClick={() => {
                        if (match) {
                          setSelectedBottleId((cur) =>
                            cur === match.detected_bottle_id ? null : match.detected_bottle_id
                          );
                        }
                      }}
                      className={`rounded-xl border p-3 transition-colors duration-150 ease-unslop ${
                        match ? "cursor-pointer" : ""
                      } ${
                        isFocused
                          ? "bg-[var(--bg-elevated)] border-[var(--border-strong)] shadow-[var(--highlight-top)]"
                          : "bg-[var(--bg-canvas)] border-[var(--border-hairline)] hover:bg-[var(--bg-elevated)]/60"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="flex items-start gap-3 min-w-0 flex-1">
                          <button
                            type="button"
                            disabled={busy}
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleToggleFound(item.id, isFound);
                            }}
                            title={isFound ? "Mark as wanted" : "Mark as found"}
                            aria-label={isFound ? "Mark as wanted" : "Mark as found"}
                            className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-[4px] border transition-colors duration-150 ease-unslop cursor-pointer ${
                              isFound
                                ? "border-[var(--match-exact)] bg-[var(--match-exact)] text-[#0f0f10]"
                                : "border-[var(--ink-muted)] bg-[var(--bg-surface)] hover:border-[var(--ink-primary)]"
                            }`}
                          >
                            {isFound && <Check strokeWidth={2.25} className="h-3 w-3" />}
                          </button>

                          <div className="min-w-0 flex-1">
                            <p
                              className={`text-sm font-medium leading-snug ${
                                isFound
                                  ? "line-through text-[var(--ink-muted)]"
                                  : "text-[var(--ink-primary)]"
                              }`}
                            >
                              {item.name}
                            </p>
                            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--ink-muted)]">
                              {item.wishlist_name && <span>{item.wishlist_name}</span>}
                              {targetPrice && (
                                <span className="font-mono text-[var(--ink-secondary)]">
                                  Target {targetPrice}
                                </span>
                              )}
                              {item.priority === "high" && (
                                <span className="text-[var(--accent-brass)]">High priority</span>
                              )}
                            </div>
                            {item.notes && (
                              <p className="mt-1 text-xs text-[var(--ink-secondary)] line-clamp-1">
                                {item.notes}
                              </p>
                            )}
                          </div>
                        </div>

                        {match ? (
                          <span
                            className={`shrink-0 rounded-[6px] border px-2 py-0.5 text-xs font-medium ${matchTagClasses(
                              match.match_type
                            )}`}
                          >
                            {matchShortLabel(match.match_type)}
                          </span>
                        ) : (
                          <span className="shrink-0 font-mono text-xs text-[var(--ink-muted)]">
                            —
                          </span>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}
      </aside>
    </div>
  );
}
