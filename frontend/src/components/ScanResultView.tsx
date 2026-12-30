import {
  ArrowLeft,
  Check,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
} from "lucide-react";
import { useMemo, useState } from "react";
import type {
  DetectedBottle,
  MatchType,
  ScanDetail,
  Wishlist,
} from "../types/api";
import { AnnotatedShelfViewer } from "./AnnotatedShelfViewer";

interface ScanResultViewProps {
  scan: ScanDetail;
  wishlists: Wishlist[];
  onBack?: () => void;
  onRematch: (scanId: string, wishlistId: string | null) => Promise<void>;
  onToggleFound: (wishlistItemId: string, currentlyFound: boolean) => Promise<void>;
  onQuickAddBottleToWishlist: (bottle: DetectedBottle, wishlistId: string) => Promise<void>;
  onDeleteScan: (scanId: string) => Promise<void>;
}

type ResultTab = "matches" | "near_misses" | "all";

export function ScanResultView({
  scan,
  wishlists,
  onBack,
  onRematch,
  onToggleFound,
  onQuickAddBottleToWishlist,
  onDeleteScan,
}: ScanResultViewProps) {
  const [activeTab, setActiveTab] = useState<ResultTab>("matches");
  const [hoveredBottleId, setHoveredBottleId] = useState<string | null>(null);
  const [selectedBottleId, setSelectedBottleId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [rematchScope, setRematchScope] = useState<string>(scan.wishlist_id ?? "");
  const [rematching, setRematching] = useState(false);
  const [togglingIds, setTogglingIds] = useState<Set<string>>(new Set());
  const [addedBottleIds, setAddedBottleIds] = useState<Set<string>>(new Set());

  const primaryMatches = useMemo(
    () => scan.matches.filter((m) => m.match_type === "exact" || m.match_type === "likely"),
    [scan.matches]
  );
  const nearMisses = useMemo(
    () => scan.matches.filter((m) => m.match_type === "near_miss"),
    [scan.matches]
  );

  // Assign deterministic #1, #2... marker numbers for shelf overlay
  const matchIndexByBottleId = useMemo(() => {
    const map = new Map<string, { index: number; matchType: MatchType; wishlistName: string }>();
    let idx = 1;
    for (const m of [...primaryMatches, ...nearMisses]) {
      if (!map.has(m.detected_bottle_id)) {
        map.set(m.detected_bottle_id, {
          index: idx++,
          matchType: m.match_type,
          wishlistName: m.wishlist_item_name,
        });
      }
    }
    return map;
  }, [primaryMatches, nearMisses]);

  const filteredBottles = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return scan.detected_bottles;
    return scan.detected_bottles.filter(
      (b) =>
        b.canonical_name.toLowerCase().includes(q) ||
        (b.brand?.toLowerCase().includes(q) ?? false) ||
        (b.raw_visible_text?.toLowerCase().includes(q) ?? false) ||
        (b.category?.toLowerCase().includes(q) ?? false)
    );
  }, [scan.detected_bottles, searchQuery]);

  const defaultAddWishlistId = scan.wishlist_id || wishlists[0]?.id || "";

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
    if (!defaultAddWishlistId) return;
    await onQuickAddBottleToWishlist(bottle, defaultAddWishlistId);
    setAddedBottleIds((prev) => new Set(prev).add(bottle.id));
  };

  const elapsedSec =
    scan.processing_ms != null ? `${(scan.processing_ms / 1000).toFixed(1)}s` : "—";

  return (
    <div className="border border-[var(--border-hairline)] bg-[var(--bg-surface)]">
      {/* Top architectural bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-hairline)] px-4 sm:px-5 py-3">
        <div className="flex items-center gap-3 min-w-0">
          {onBack && (
            <button
              type="button"
              onClick={onBack}
              className="flex h-7 w-7 items-center justify-center border border-[var(--border-hairline)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] cursor-pointer"
              title="Back"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
            </button>
          )}
          <div className="min-w-0">
            <h2 className="truncate text-sm font-medium text-[var(--ink-primary)]">
              {scan.original_filename}
            </h2>
            <p className="font-mono-tabular text-[11px] text-[var(--ink-muted)]">
              {scan.image_width}×{scan.image_height}px · {scan.tile_count}{" "}
              {scan.tile_count === 1 ? "tile" : "tiles"} · {elapsedSec}
              {scan.model_used ? ` · ${scan.model_used}` : ""}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Instant re-match dropdown */}
          <div className="flex items-center border border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-xs">
            <span className="px-2 py-1.5 text-[11px] text-[var(--ink-muted)] border-r border-[var(--border-hairline)]">
              Scope
            </span>
            <select
              value={rematchScope}
              disabled={rematching}
              onChange={(e) => void handleRematch(e.target.value)}
              className="bg-transparent px-2 py-1.5 text-xs text-[var(--ink-primary)] focus:outline-none cursor-pointer"
            >
              <option value="">All Wishlists</option>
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
              className="flex items-center gap-1 border-l border-[var(--border-hairline)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--ink-primary)] hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
              title="Re-match extracted bottles against latest wishlist without re-scanning photo"
            >
              {rematching ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <RefreshCw className="h-3 w-3" />
              )}
              <span>Re-match</span>
            </button>
          </div>

          <button
            type="button"
            onClick={() => void onDeleteScan(scan.id)}
            className="flex h-8 w-8 items-center justify-center border border-[var(--border-hairline)] text-[var(--ink-muted)] hover:border-[var(--danger)] hover:text-[var(--danger)] transition-colors cursor-pointer"
            title="Delete scan"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* 4-column hairline KPI strip */}
      <div className="grid grid-cols-2 sm:grid-cols-4 divide-y sm:divide-y-0 divide-x divide-[var(--border-hairline)] border-b border-[var(--border-hairline)] bg-[var(--bg-canvas)]">
        <div className="px-4 py-3">
          <p className="text-[11px] uppercase tracking-[0.08em] text-[var(--ink-muted)]">
            Matches
          </p>
          <p className="mt-0.5 font-mono-tabular text-xl font-medium text-[var(--match-exact)]">
            {primaryMatches.length}
          </p>
        </div>
        <div className="px-4 py-3">
          <p className="text-[11px] uppercase tracking-[0.08em] text-[var(--ink-muted)]">
            Near Misses
          </p>
          <p className="mt-0.5 font-mono-tabular text-xl font-medium text-[var(--match-near)]">
            {nearMisses.length}
          </p>
        </div>
        <div className="px-4 py-3">
          <p className="text-[11px] uppercase tracking-[0.08em] text-[var(--ink-muted)]">
            Bottles Read
          </p>
          <p className="mt-0.5 font-mono-tabular text-xl font-medium text-[var(--ink-primary)]">
            {scan.detected_bottles.length}
          </p>
        </div>
        <div className="px-4 py-3">
          <p className="text-[11px] uppercase tracking-[0.08em] text-[var(--ink-muted)]">
            Curved Refined
          </p>
          <p className="mt-0.5 font-mono-tabular text-xl font-medium text-[var(--ink-primary)]">
            {scan.detected_bottles.filter((b) => b.refined_via_crop).length}
          </p>
        </div>
      </div>

      {/* Side-by-side split pane */}
      <div className="grid grid-cols-1 lg:grid-cols-[1.15fr_0.85fr] divide-y lg:divide-y-0 lg:divide-x divide-[var(--border-hairline)]">
        {/* Left Pane: Annotated Shelf Image */}
        <AnnotatedShelfViewer
          imageUrl={scan.image_url}
          filename={scan.original_filename}
          bottles={scan.detected_bottles}
          matches={scan.matches}
          matchIndexByBottleId={matchIndexByBottleId}
          hoveredBottleId={hoveredBottleId}
          selectedBottleId={selectedBottleId}
          onHoverBottle={setHoveredBottleId}
          onSelectBottle={setSelectedBottleId}
        />

        {/* Right Pane: Structured Matches, Near Misses & All Detected */}
        <div className="flex flex-col min-h-[420px] max-h-[78vh]">
          {/* Sub-tabs */}
          <div className="flex items-stretch border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4">
            {(
              [
                { id: "matches", label: "Matches", count: primaryMatches.length },
                { id: "near_misses", label: "Near Misses", count: nearMisses.length },
                { id: "all", label: "All Detected", count: scan.detected_bottles.length },
              ] as const
            ).map((tab) => {
              const isActive = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`relative mr-5 py-3 text-xs font-medium transition-colors cursor-pointer ${
                    isActive
                      ? "text-[var(--ink-primary)]"
                      : "text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
                  }`}
                >
                  <span>{tab.label}</span>
                  <span className="ml-1.5 font-mono-tabular text-[11px] opacity-75">
                    {tab.count}
                  </span>
                  {isActive && (
                    <span className="absolute inset-x-0 bottom-0 h-[2px] bg-[var(--ink-primary)]" />
                  )}
                </button>
              );
            })}
          </div>

          {/* Search bar for All Detected */}
          {activeTab === "all" && (
            <div className="border-b border-[var(--border-hairline)] px-4 py-2 bg-[var(--bg-canvas)]">
              <div className="relative flex items-center">
                <Search className="h-3.5 w-3.5 text-[var(--ink-muted)] absolute left-2.5 pointer-events-none" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Filter extracted bottles or visible curved text…"
                  className="w-full border border-[var(--border-hairline)] bg-[var(--bg-surface)] pl-8 pr-3 py-1.5 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)] focus:outline-none"
                />
              </div>
            </div>
          )}

          {/* Scrollable results list */}
          <div className="flex-1 overflow-y-auto divide-y divide-[var(--border-hairline)]">
            {activeTab === "matches" &&
              (primaryMatches.length === 0 ? (
                <div className="p-8 text-center space-y-2">
                  <p className="text-xs font-medium text-[var(--ink-primary)]">
                    No direct wishlist matches spotted on this shelf
                  </p>
                  <p className="text-[11px] text-[var(--ink-muted)]">
                    {nearMisses.length > 0
                      ? `Check the ${nearMisses.length} near ${nearMisses.length === 1 ? "miss" : "misses"} tab for related ages or variants, or inspect all ${scan.detected_bottles.length} extracted bottles.`
                      : `All ${scan.detected_bottles.length} bottles extracted from this photo are browsable in All Detected.`}
                  </p>
                </div>
              ) : (
                primaryMatches.map((m) => {
                  const marker = matchIndexByBottleId.get(m.detected_bottle_id);
                  const isFocused =
                    hoveredBottleId === m.detected_bottle_id ||
                    selectedBottleId === m.detected_bottle_id;
                  const isFound = m.wishlist_item_status === "found";
                  const busy = togglingIds.has(m.wishlist_item_id);

                  return (
                    <div
                      key={m.id}
                      onMouseEnter={() => setHoveredBottleId(m.detected_bottle_id)}
                      onMouseLeave={() => setHoveredBottleId(null)}
                      onClick={() =>
                        setSelectedBottleId(
                          selectedBottleId === m.detected_bottle_id ? null : m.detected_bottle_id
                        )
                      }
                      className={`p-4 transition-colors cursor-pointer ${
                        isFocused ? "bg-[var(--bg-subtle)]" : "hover:bg-[var(--bg-canvas)]"
                      }`}
                    >
                      <div className="flex items-start gap-3">
                        {m.detected_bottle.crop_url && (
                          <img
                            src={m.detected_bottle.crop_url}
                            alt={m.detected_bottle.canonical_name}
                            className="h-16 w-12 shrink-0 object-cover border border-[var(--border-hairline)] bg-[var(--bg-subtle)]"
                          />
                        )}
                        <div className="min-w-0 flex-1 space-y-1.5">
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5 flex-wrap">
                                {marker && (
                                  <span className="font-mono-tabular text-[10px] px-1.5 py-0.5 bg-[var(--accent-ink)] text-[var(--accent-ink-fg)]">
                                    #{marker.index}
                                  </span>
                                )}
                                <span
                                  className={`font-mono-tabular text-[10px] uppercase tracking-[0.06em] px-1.5 py-0.5 border ${
                                    m.match_type === "exact"
                                      ? "text-[var(--match-exact)] bg-[var(--match-exact-bg)] border-[var(--match-exact-border)]"
                                      : "text-[var(--match-likely)] bg-[var(--match-likely-bg)] border-[var(--match-likely-border)]"
                                  }`}
                                >
                                  {m.match_type === "exact" ? "Exact" : "Likely"} ·{" "}
                                  {Math.round(m.confidence * 100)}%
                                </span>
                                <span className="text-[11px] text-[var(--ink-muted)]">
                                  {m.wishlist_name}
                                </span>
                              </div>
                              <h3 className="mt-1 text-sm font-medium text-[var(--ink-primary)]">
                                {m.wishlist_item_name}
                              </h3>
                              {m.detected_bottle.canonical_name.toLowerCase() !==
                                m.wishlist_item_name.toLowerCase() && (
                                <p className="text-xs text-[var(--ink-secondary)]">
                                  Read as: {m.detected_bottle.canonical_name}
                                </p>
                              )}
                            </div>

                            <button
                              type="button"
                              disabled={busy}
                              onClick={(e) => {
                                e.stopPropagation();
                                void handleToggleFound(m.wishlist_item_id, isFound);
                              }}
                              className={`shrink-0 flex items-center gap-1 border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer ${
                                isFound
                                  ? "border-[var(--match-exact-border)] bg-[var(--match-exact-bg)] text-[var(--match-exact)]"
                                  : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                              }`}
                            >
                              <Check className="h-3 w-3" />
                              <span>{isFound ? "Found" : "Mark Found"}</span>
                            </button>
                          </div>

                          <p className="text-xs text-[var(--ink-secondary)] leading-relaxed">
                            {m.reason}
                          </p>

                          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[var(--ink-muted)]">
                            {m.detected_bottle.raw_visible_text && (
                              <span className="font-mono-tabular">
                                Text: "{m.detected_bottle.raw_visible_text}"
                              </span>
                            )}
                            {m.wishlist_item_target_price != null && (
                              <span className="font-mono-tabular">
                                Target: ${m.wishlist_item_target_price.toFixed(0)}
                              </span>
                            )}
                            {m.detected_bottle.refined_via_crop && (
                              <span className="inline-flex items-center gap-1">
                                <Sparkles className="h-3 w-3" /> Zoom-refined
                              </span>
                            )}
                          </div>
                        </div>
                      </div>
                    </div>
                  );
                })
              ))}

            {activeTab === "near_misses" &&
              (nearMisses.length === 0 ? (
                <div className="p-8 text-center">
                  <p className="text-xs text-[var(--ink-muted)]">
                    No variant near-misses detected on this shelf.
                  </p>
                </div>
              ) : (
                nearMisses.map((m) => {
                  const marker = matchIndexByBottleId.get(m.detected_bottle_id);
                  const isFocused =
                    hoveredBottleId === m.detected_bottle_id ||
                    selectedBottleId === m.detected_bottle_id;

                  return (
                    <div
                      key={m.id}
                      onMouseEnter={() => setHoveredBottleId(m.detected_bottle_id)}
                      onMouseLeave={() => setHoveredBottleId(null)}
                      onClick={() =>
                        setSelectedBottleId(
                          selectedBottleId === m.detected_bottle_id ? null : m.detected_bottle_id
                        )
                      }
                      className={`p-4 transition-colors cursor-pointer ${
                        isFocused ? "bg-[var(--bg-subtle)]" : "hover:bg-[var(--bg-canvas)]"
                      }`}
                    >
                      <div className="flex items-start gap-3">
                        {m.detected_bottle.crop_url && (
                          <img
                            src={m.detected_bottle.crop_url}
                            alt={m.detected_bottle.canonical_name}
                            className="h-16 w-12 shrink-0 object-cover border border-[var(--border-hairline)] bg-[var(--bg-subtle)]"
                          />
                        )}
                        <div className="min-w-0 flex-1 space-y-1.5">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            {marker && (
                              <span className="font-mono-tabular text-[10px] px-1.5 py-0.5 bg-[var(--match-near)] text-white">
                                #{marker.index}
                              </span>
                            )}
                            <span className="font-mono-tabular text-[10px] uppercase tracking-[0.06em] px-1.5 py-0.5 border border-dashed border-[var(--match-near-border)] bg-[var(--match-near-bg)] text-[var(--match-near)]">
                              {m.variant_diff || "Different variant"}
                            </span>
                          </div>

                          <div className="space-y-0.5">
                            <p className="text-sm font-medium text-[var(--ink-primary)]">
                              Shelf: {m.detected_bottle.canonical_name}
                            </p>
                            <p className="text-xs text-[var(--ink-secondary)]">
                              Wanted: {m.wishlist_item_name}{" "}
                              <span className="text-[var(--ink-muted)]">({m.wishlist_name})</span>
                            </p>
                          </div>

                          <p className="text-xs text-[var(--ink-secondary)]">{m.reason}</p>
                        </div>
                      </div>
                    </div>
                  );
                })
              ))}

            {activeTab === "all" &&
              (filteredBottles.length === 0 ? (
                <div className="p-8 text-center">
                  <p className="text-xs text-[var(--ink-muted)]">
                    No extracted bottles match your filter.
                  </p>
                </div>
              ) : (
                filteredBottles.map((b) => {
                  const marker = matchIndexByBottleId.get(b.id);
                  const isFocused = hoveredBottleId === b.id || selectedBottleId === b.id;
                  const alreadyAdded = addedBottleIds.has(b.id);

                  return (
                    <div
                      key={b.id}
                      onMouseEnter={() => setHoveredBottleId(b.id)}
                      onMouseLeave={() => setHoveredBottleId(null)}
                      onClick={() => setSelectedBottleId(selectedBottleId === b.id ? null : b.id)}
                      className={`px-4 py-3 transition-colors cursor-pointer ${
                        isFocused ? "bg-[var(--bg-subtle)]" : "hover:bg-[var(--bg-canvas)]"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="flex items-start gap-3 min-w-0">
                          {b.crop_url && (
                            <img
                              src={b.crop_url}
                              alt={b.canonical_name}
                              className="h-12 w-9 shrink-0 object-cover border border-[var(--border-hairline)] bg-[var(--bg-subtle)]"
                            />
                          )}
                          <div className="min-w-0 space-y-0.5">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              {marker && (
                                <span className="font-mono-tabular text-[10px] px-1 py-0.5 bg-[var(--accent-ink)] text-[var(--accent-ink-fg)]">
                                  #{marker.index}
                                </span>
                              )}
                              <p className="text-xs font-medium text-[var(--ink-primary)] truncate">
                                {b.canonical_name}
                              </p>
                            </div>
                            {b.raw_visible_text && (
                              <p className="font-mono-tabular text-[11px] text-[var(--ink-secondary)] truncate">
                                "{b.raw_visible_text}"
                              </p>
                            )}
                            <div className="flex flex-wrap items-center gap-2 font-mono-tabular text-[10px] text-[var(--ink-muted)]">
                              <span>{Math.round(b.confidence * 100)}%</span>
                              {b.category && <span className="uppercase">{b.category}</span>}
                              {b.curved_or_occluded && <span>curved</span>}
                              {b.refined_via_crop && <span>zoom-refined</span>}
                            </div>
                          </div>
                        </div>

                        {defaultAddWishlistId && !marker && (
                          <button
                            type="button"
                            disabled={alreadyAdded}
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleAddDetected(b);
                            }}
                            className="shrink-0 flex items-center gap-1 border border-[var(--border-hairline)] px-2 py-1 text-[11px] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] disabled:opacity-50 cursor-pointer"
                            title="Add bottle to wishlist"
                          >
                            {alreadyAdded ? (
                              <>
                                <Check className="h-3 w-3 text-[var(--match-exact)]" />
                                <span>Added</span>
                              </>
                            ) : (
                              <>
                                <Plus className="h-3 w-3" />
                                <span>Wishlist</span>
                              </>
                            )}
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })
              ))}
          </div>
        </div>
      </div>
    </div>
  );
}
