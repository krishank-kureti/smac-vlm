import {
  Check,
  Edit3,
  FolderPlus,
  Layers,
  Plus,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { formatTargetPriceInr } from "../lib/currency";
import type { ItemStatus, Priority, Wishlist, WishlistItem } from "../types/api";
import { BulkAddModal } from "./BulkAddModal";

interface WishlistManagerProps {
  wishlists: Wishlist[];
  onWishlistsChanged: () => Promise<void>;
}

const PRIORITY_META: Record<Priority, { label: string; dotClass: string }> = {
  high: {
    label: "High priority",
    dotClass: "bg-[var(--accent-brass)]",
  },
  medium: {
    label: "Medium",
    dotClass: "bg-[var(--ink-muted)]",
  },
  low: {
    label: "Low",
    dotClass: "border border-[var(--ink-muted)] bg-transparent",
  },
};

function formatCategoryLabel(category: string): string {
  const trimmed = category.trim();
  if (!trimmed) return "";
  return trimmed.charAt(0).toUpperCase() + trimmed.slice(1);
}

export function WishlistManager({ wishlists, onWishlistsChanged }: WishlistManagerProps) {
  const [selectedWishlistId, setSelectedWishlistId] = useState<string | null>(
    wishlists[0]?.id ?? null
  );
  const [items, setItems] = useState<WishlistItem[]>([]);
  const [loadingItems, setLoadingItems] = useState(false);

  const [statusFilter, setStatusFilter] = useState<"all" | "wanted" | "found">("all");
  const [priorityFilter, setPriorityFilter] = useState<"all" | Priority>("all");
  const [searchQuery, setSearchQuery] = useState("");

  const [quickAddName, setQuickAddName] = useState("");
  const [addingQuick, setAddingQuick] = useState(false);
  const [showBulkModal, setShowBulkModal] = useState(false);
  const [bulkBanner, setBulkBanner] = useState<string | null>(null);

  const [creatingList, setCreatingList] = useState(false);
  const [newListName, setNewListName] = useState("");
  const [renamingListId, setRenamingListId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");

  const [editingItem, setEditingItem] = useState<WishlistItem | null>(null);

  // Keep selected wishlist valid when lists change
  useEffect(() => {
    if (wishlists.length === 0) {
      setSelectedWishlistId(null);
      return;
    }
    if (selectedWishlistId && !wishlists.some((w) => w.id === selectedWishlistId)) {
      setSelectedWishlistId(wishlists[0].id);
    } else if (!selectedWishlistId) {
      setSelectedWishlistId(wishlists[0].id);
    }
  }, [wishlists, selectedWishlistId]);

  const activeWishlist = wishlists.find((w) => w.id === selectedWishlistId) ?? null;

  const fetchItems = async () => {
    if (!selectedWishlistId) {
      setItems([]);
      return;
    }
    setLoadingItems(true);
    try {
      const data = await api.listWishlistItems({
        wishlistId: selectedWishlistId,
        status: statusFilter,
        priority: priorityFilter,
        q: searchQuery,
      });
      setItems(data);
    } finally {
      setLoadingItems(false);
    }
  };

  useEffect(() => {
    const timer = window.setTimeout(
      () => {
        void fetchItems();
      },
      searchQuery ? 160 : 0
    );
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedWishlistId, statusFilter, priorityFilter, searchQuery]);

  const handleCreateWishlist = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newListName.trim();
    if (!trimmed) return;
    const created = await api.createWishlist({ name: trimmed });
    setNewListName("");
    setCreatingList(false);
    await onWishlistsChanged();
    setSelectedWishlistId(created.id);
  };

  const handleRenameWishlist = async (wishlistId: string) => {
    const trimmed = renameDraft.trim();
    if (!trimmed) {
      setRenamingListId(null);
      return;
    }
    await api.updateWishlist(wishlistId, { name: trimmed });
    setRenamingListId(null);
    await onWishlistsChanged();
  };

  const handleDeleteWishlist = async (wl: Wishlist) => {
    const confirmed = window.confirm(
      `Delete "${wl.name}" and its ${wl.item_count} bottle${wl.item_count === 1 ? "" : "s"}?`
    );
    if (!confirmed) return;
    await api.deleteWishlist(wl.id);
    await onWishlistsChanged();
  };

  const handleQuickAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = quickAddName.trim();
    if (!trimmed || !selectedWishlistId) return;
    setAddingQuick(true);
    try {
      await api.createWishlistItem(selectedWishlistId, { name: trimmed });
      setQuickAddName("");
      await Promise.all([fetchItems(), onWishlistsChanged()]);
    } finally {
      setAddingQuick(false);
    }
  };

  const handleBulkAdd = async (payload: {
    raw_text: string;
    category: string | null;
    priority: Priority;
  }) => {
    if (!selectedWishlistId) return;
    const res = await api.bulkCreateWishlistItems(selectedWishlistId, payload);
    const bottleWord = res.created.length === 1 ? "bottle" : "bottles";
    const msg =
      res.skipped_duplicates.length > 0
        ? `Added ${res.created.length} ${bottleWord} (${res.skipped_duplicates.length} duplicate${res.skipped_duplicates.length === 1 ? "" : "s"} skipped)`
        : `Added ${res.created.length} ${bottleWord}`;
    setBulkBanner(msg);
    window.setTimeout(() => setBulkBanner(null), 5000);
    await Promise.all([fetchItems(), onWishlistsChanged()]);
  };

  const handleToggleItemStatus = async (item: WishlistItem) => {
    const nextStatus: ItemStatus = item.status === "found" ? "wanted" : "found";
    await api.updateWishlistItem(item.id, { status: nextStatus });
    await Promise.all([fetchItems(), onWishlistsChanged()]);
  };

  const handleDeleteItem = async (itemId: string) => {
    await api.deleteWishlistItem(itemId);
    await Promise.all([fetchItems(), onWishlistsChanged()]);
  };

  const isRenamingActive = activeWishlist != null && renamingListId === activeWishlist.id;

  return (
    <div className="flex-1 min-h-[calc(100dvh-56px)] grid grid-cols-1 md:grid-cols-[264px_minmax(0,1fr)] bg-[var(--bg-canvas)] animate-cellar-reveal">
      {/* Left Sidebar Rail (264px, dense 36px aligned rows) */}
      <aside className="flex flex-col border-b md:border-b-0 md:border-r border-[var(--border-hairline)] bg-[var(--bg-deep)]">
        <div className="flex h-14 items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-4">
          <div className="flex items-center gap-2">
            <h2 className="text-xs font-medium text-[var(--ink-secondary)]">Wishlists</h2>
            <span className="font-mono text-xs text-[var(--ink-muted)]">{wishlists.length}</span>
          </div>
          <button
            type="button"
            onClick={() => setCreatingList((v) => !v)}
            className="inline-flex h-8 items-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-xs font-medium text-[var(--ink-primary)] transition-colors duration-150 ease-unslop hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
          >
            <FolderPlus strokeWidth={1.5} className="h-4 w-4 text-[var(--ink-secondary)]" />
            <span>New list</span>
          </button>
        </div>

        {creatingList && (
          <form
            onSubmit={(e) => void handleCreateWishlist(e)}
            className="border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 space-y-3"
          >
            <input
              type="text"
              autoFocus
              value={newListName}
              onChange={(e) => setNewListName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  setCreatingList(false);
                  setNewListName("");
                }
              }}
              placeholder="List name"
              className="h-9 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)] focus:outline-none"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  setCreatingList(false);
                  setNewListName("");
                }}
                className="h-8 rounded-lg px-3 text-xs text-[var(--ink-muted)] transition-colors duration-150 ease-unslop hover:text-[var(--ink-primary)] cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={!newListName.trim()}
                className="h-8 rounded-lg bg-[var(--btn-primary-bg)] px-3 text-xs font-medium text-[var(--btn-primary-fg)] shadow-[var(--highlight-top)] transition-colors duration-150 ease-unslop hover:bg-[var(--btn-primary-hover)] disabled:opacity-40 cursor-pointer"
              >
                Create
              </button>
            </div>
          </form>
        )}

        <nav aria-label="Wishlists" className="flex-1 p-2 space-y-1 overflow-y-auto">
          {wishlists.map((wl) => {
            const isSelected = wl.id === selectedWishlistId;
            return (
              <button
                key={wl.id}
                type="button"
                onClick={() => {
                  setRenamingListId(null);
                  setSelectedWishlistId(wl.id);
                }}
                className={`flex h-9 w-full items-center justify-between gap-2 rounded-lg px-3 text-left text-sm transition-colors duration-150 ease-unslop cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)] ${
                  isSelected
                    ? "bg-[var(--bg-elevated)] font-medium text-[var(--ink-primary)] shadow-[var(--highlight-top)]"
                    : "font-normal text-[var(--ink-secondary)] hover:bg-[var(--bg-surface)] hover:text-[var(--ink-primary)]"
                }`}
              >
                <span className="truncate">{wl.name}</span>
                <span
                  className={`font-mono text-xs shrink-0 ${
                    isSelected ? "text-[var(--ink-secondary)]" : "text-[var(--ink-muted)]"
                  }`}
                >
                  {wl.wanted_count}
                </span>
              </button>
            );
          })}
        </nav>
      </aside>

      {/* Right Main Ledger Workspace */}
      <section className="flex flex-col min-w-0 bg-[var(--bg-canvas)]">
        {!activeWishlist ? (
          <div className="flex-1 flex flex-col items-center justify-center p-12 text-center space-y-2">
            <p className="text-base font-medium text-[var(--ink-primary)]">
              No wishlist selected
            </p>
            <p className="text-sm text-[var(--ink-secondary)] max-w-sm">
              Create a list in the sidebar to track bottles you want to spot on shelves
            </p>
          </div>
        ) : (
          <>
            {/* Header + Quick Add */}
            <div className="border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] px-6 sm:px-8 py-6">
              <div className="max-w-[1120px] space-y-5">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="space-y-2 min-w-0 flex-1">
                    {isRenamingActive ? (
                      <form
                        className="flex flex-wrap items-center gap-2"
                        onSubmit={(e) => {
                          e.preventDefault();
                          void handleRenameWishlist(activeWishlist.id);
                        }}
                      >
                        <input
                          type="text"
                          autoFocus
                          value={renameDraft}
                          onChange={(e) => setRenameDraft(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Escape") {
                              setRenamingListId(null);
                            }
                          }}
                          className="h-9 w-full max-w-xs rounded-lg border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 text-sm font-medium text-[var(--ink-primary)] focus:outline-none"
                        />
                        <button
                          type="submit"
                          className="h-9 rounded-lg bg-[var(--btn-primary-bg)] px-3 text-xs font-medium text-[var(--btn-primary-fg)] cursor-pointer"
                        >
                          Save
                        </button>
                        <button
                          type="button"
                          onClick={() => setRenamingListId(null)}
                          className="h-9 rounded-lg px-3 text-xs text-[var(--ink-muted)] hover:text-[var(--ink-primary)] cursor-pointer"
                        >
                          Cancel
                        </button>
                      </form>
                    ) : (
                      <h1 className="text-2xl font-medium tracking-[-0.02em] text-[var(--ink-primary)] leading-tight">
                        {activeWishlist.name}
                      </h1>
                    )}

                    <div className="flex flex-wrap items-center gap-4 font-mono text-xs text-[var(--ink-muted)]">
                      <span>
                        <span className="font-medium text-[var(--ink-primary)]">
                          {activeWishlist.wanted_count}
                        </span>{" "}
                        wanted
                      </span>
                      <span>
                        <span className="font-medium text-[var(--match-exact)]">
                          {activeWishlist.found_count}
                        </span>{" "}
                        found
                      </span>
                      <span>
                        <span className="text-[var(--ink-secondary)]">
                          {activeWishlist.item_count}
                        </span>{" "}
                        total
                      </span>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    {!isRenamingActive && (
                      <button
                        type="button"
                        onClick={() => {
                          setRenamingListId(activeWishlist.id);
                          setRenameDraft(activeWishlist.name);
                        }}
                        className="inline-flex h-9 items-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-xs font-medium text-[var(--ink-secondary)] transition-colors duration-150 ease-unslop hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
                      >
                        <Edit3 strokeWidth={1.5} className="h-4 w-4" />
                        <span>Rename</span>
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={() => setShowBulkModal(true)}
                      className="inline-flex h-9 items-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-xs font-medium text-[var(--ink-primary)] transition-colors duration-150 ease-unslop hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
                    >
                      <Layers strokeWidth={1.5} className="h-4 w-4 text-[var(--ink-secondary)]" />
                      <span>Bulk add</span>
                    </button>

                    {wishlists.length > 1 && (
                      <button
                        type="button"
                        onClick={() => void handleDeleteWishlist(activeWishlist)}
                        className="flex h-9 w-9 items-center justify-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-muted)] transition-colors duration-150 ease-unslop hover:border-[var(--danger-border)] hover:bg-[var(--danger-bg)] hover:text-[var(--danger)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--danger)]"
                        aria-label={`Delete ${activeWishlist.name}`}
                        title="Delete wishlist"
                      >
                        <Trash2 strokeWidth={1.5} className="h-4 w-4" />
                      </button>
                    )}
                  </div>
                </div>

                {/* Single bottle quick-add bar */}
                <form
                  onSubmit={(e) => void handleQuickAdd(e)}
                  className="flex flex-col sm:flex-row items-stretch gap-2"
                >
                  <input
                    type="text"
                    value={quickAddName}
                    onChange={(e) => setQuickAddName(e.target.value)}
                    placeholder="Add bottle, e.g. Lagavulin 16"
                    className="h-10 flex-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-sm text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] transition-colors duration-150 ease-unslop focus:border-[var(--border-strong)] focus:outline-none"
                  />
                  <button
                    type="submit"
                    disabled={addingQuick || !quickAddName.trim()}
                    className="inline-flex h-10 items-center justify-center gap-2 rounded-lg bg-[var(--btn-primary-bg)] px-4 text-xs font-medium text-[var(--btn-primary-fg)] shadow-[var(--highlight-top)] transition-[background-color,transform,opacity] duration-150 ease-unslop hover:bg-[var(--btn-primary-hover)] active:scale-[0.98] disabled:opacity-40 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
                  >
                    <Plus strokeWidth={1.5} className="h-4 w-4" />
                    <span>Add bottle</span>
                  </button>
                </form>

                {bulkBanner && (
                  <div className="rounded-lg border border-[var(--match-exact-border)] bg-[var(--match-exact-bg)] px-4 py-2 text-xs font-medium text-[var(--match-exact)]">
                    {bulkBanner}
                  </div>
                )}
              </div>
            </div>

            {/* Filter & search toolbar */}
            <div className="border-b border-[var(--border-hairline)] bg-[var(--bg-deep)] px-6 sm:px-8 py-3">
              <div className="max-w-[1120px] flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="inline-flex items-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-0.5 gap-0.5">
                    {(["all", "wanted", "found"] as const).map((st) => {
                      const label = st === "all" ? "All" : st === "wanted" ? "Wanted" : "Found";
                      const active = statusFilter === st;
                      return (
                        <button
                          key={st}
                          type="button"
                          onClick={() => setStatusFilter(st)}
                          className={`h-8 rounded-[6px] px-3 text-xs transition-colors duration-150 ease-unslop cursor-pointer ${
                            active
                              ? "bg-[var(--bg-elevated)] font-medium text-[var(--ink-primary)] shadow-[var(--highlight-top)]"
                              : "font-normal text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                          }`}
                        >
                          {label}
                        </button>
                      );
                    })}
                  </div>

                  <select
                    value={priorityFilter}
                    onChange={(e) => setPriorityFilter(e.target.value as "all" | Priority)}
                    className="h-9 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-xs text-[var(--ink-secondary)] focus:border-[var(--border-strong)] focus:outline-none cursor-pointer"
                    aria-label="Filter by priority"
                  >
                    <option value="all">All priorities</option>
                    <option value="high">High priority</option>
                    <option value="medium">Medium priority</option>
                    <option value="low">Low priority</option>
                  </select>
                </div>

                <div className="relative flex items-center w-full sm:w-64">
                  <Search
                    strokeWidth={1.5}
                    className="h-4 w-4 text-[var(--ink-muted)] absolute left-3 pointer-events-none"
                  />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search list"
                    className="h-9 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] pl-9 pr-8 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] transition-colors duration-150 ease-unslop focus:border-[var(--border-strong)] focus:outline-none"
                  />
                  {searchQuery && (
                    <button
                      type="button"
                      onClick={() => setSearchQuery("")}
                      aria-label="Clear search"
                      className="absolute right-2 flex h-6 w-6 items-center justify-center rounded-[6px] text-[var(--ink-muted)] hover:text-[var(--ink-primary)] cursor-pointer"
                    >
                      <X strokeWidth={1.5} className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              </div>
            </div>

            {/* Bottle ledger rows */}
            <div className="flex-1 px-6 sm:px-8 overflow-y-auto">
              <div className="max-w-[1120px] divide-y divide-[var(--border-hairline)]">
                {loadingItems ? (
                  <div className="py-12 text-center text-xs text-[var(--ink-muted)]">
                    Loading bottles
                  </div>
                ) : items.length === 0 ? (
                  <div className="py-16 text-center space-y-1">
                    <p className="text-base font-medium text-[var(--ink-primary)]">
                      No bottles in this view
                    </p>
                    <p className="text-xs text-[var(--ink-secondary)] max-w-sm mx-auto leading-relaxed">
                      Add a bottle above or use Bulk add to paste a list
                    </p>
                  </div>
                ) : (
                  items.map((item) => {
                    const isFound = item.status === "found";
                    const formattedTarget = formatTargetPriceInr(item.target_price);
                    const priorityMeta = PRIORITY_META[item.priority];
                    const showBrand =
                      Boolean(item.brand?.trim()) &&
                      !item.name.toLowerCase().includes(item.brand!.trim().toLowerCase());

                    return (
                      <div
                        key={item.id}
                        className="group flex items-start justify-between gap-4 py-4 transition-colors duration-150 ease-unslop"
                      >
                        <div className="flex items-start gap-3 min-w-0">
                          <button
                            type="button"
                            onClick={() => void handleToggleItemStatus(item)}
                            title={isFound ? "Mark as wanted again" : "Mark as found"}
                            aria-label={
                              isFound
                                ? `Mark ${item.name} as wanted`
                                : `Mark ${item.name} as found`
                            }
                            className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-[4px] border transition-colors duration-150 ease-unslop cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)] ${
                              isFound
                                ? "border-[var(--match-exact)] bg-[var(--match-exact)] text-[#0f0f10]"
                                : "border-[var(--ink-muted)] bg-[var(--bg-surface)] hover:border-[var(--ink-primary)]"
                            }`}
                          >
                            {isFound && <Check strokeWidth={2.25} className="h-3 w-3" />}
                          </button>

                          <div className="min-w-0 space-y-1">
                            <div className="flex items-baseline gap-2 flex-wrap">
                              <span
                                className={`text-sm font-medium leading-snug ${
                                  isFound
                                    ? "line-through text-[var(--ink-muted)]"
                                    : "text-[var(--ink-primary)]"
                                }`}
                              >
                                {item.name}
                              </span>
                              {showBrand && (
                                <span className="text-xs text-[var(--ink-muted)]">
                                  {item.brand}
                                </span>
                              )}
                            </div>

                            {/* Quiet status dot + metadata instead of multiple colored pills */}
                            <div className="flex items-center gap-2 flex-wrap text-xs text-[var(--ink-muted)]">
                              <span className="inline-flex items-center gap-1.5 text-[var(--ink-secondary)]">
                                <span
                                  aria-hidden="true"
                                  className={`h-1.5 w-1.5 rounded-full ${priorityMeta.dotClass}`}
                                />
                                <span>{priorityMeta.label}</span>
                              </span>

                              {item.category && (
                                <>
                                  <span aria-hidden="true">·</span>
                                  <span>{formatCategoryLabel(item.category)}</span>
                                </>
                              )}

                              {formattedTarget && (
                                <span
                                  className={`sm:hidden font-mono font-medium ${
                                    isFound
                                      ? "text-[var(--ink-muted)]"
                                      : "text-[var(--accent-brass)]"
                                  }`}
                                >
                                  · Target {formattedTarget}
                                </span>
                              )}
                            </div>

                            {item.notes && (
                              <p className="text-xs text-[var(--ink-secondary)] leading-relaxed line-clamp-2 max-w-2xl">
                                {item.notes}
                              </p>
                            )}
                          </div>
                        </div>

                        <div className="flex items-center gap-4 shrink-0">
                          {formattedTarget && (
                            <div className="hidden sm:block w-24 text-right">
                              <p
                                className={`font-mono text-sm font-medium ${
                                  isFound
                                    ? "text-[var(--ink-muted)]"
                                    : "text-[var(--accent-brass)]"
                                }`}
                              >
                                {formattedTarget}
                              </p>
                              <p className="text-xs text-[var(--ink-muted)]">Target</p>
                            </div>
                          )}

                          <div className="flex items-center gap-1">
                            <button
                              type="button"
                              onClick={() => setEditingItem(item)}
                              className="flex h-8 w-8 items-center justify-center rounded-lg border border-transparent text-[var(--ink-muted)] transition-colors duration-150 ease-unslop hover:border-[var(--border-hairline)] hover:bg-[var(--bg-surface)] hover:text-[var(--ink-primary)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
                              aria-label={`Edit ${item.name}`}
                              title="Edit details"
                            >
                              <Edit3 strokeWidth={1.5} className="h-4 w-4" />
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleDeleteItem(item.id)}
                              className="flex h-8 w-8 items-center justify-center rounded-lg border border-transparent text-[var(--ink-muted)] transition-colors duration-150 ease-unslop hover:border-[var(--danger-border)] hover:bg-[var(--danger-bg)] hover:text-[var(--danger)] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--danger)]"
                              aria-label={`Delete ${item.name}`}
                              title="Delete bottle"
                            >
                              <Trash2 strokeWidth={1.5} className="h-4 w-4" />
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          </>
        )}
      </section>

      {showBulkModal && activeWishlist && (
        <BulkAddModal
          wishlistName={activeWishlist.name}
          onClose={() => setShowBulkModal(false)}
          onSubmit={handleBulkAdd}
        />
      )}

      {editingItem && (
        <EditItemModal
          item={editingItem}
          wishlists={wishlists}
          onClose={() => setEditingItem(null)}
          onSave={async (updates) => {
            await api.updateWishlistItem(editingItem.id, updates);
            setEditingItem(null);
            await Promise.all([fetchItems(), onWishlistsChanged()]);
          }}
        />
      )}
    </div>
  );
}

interface EditItemModalProps {
  item: WishlistItem;
  wishlists: Wishlist[];
  onClose: () => void;
  onSave: (payload: {
    name: string;
    brand: string | null;
    category: string | null;
    target_price: number | null;
    priority: Priority;
    status: ItemStatus;
    notes: string | null;
    wishlist_id: string;
  }) => Promise<void>;
}

function EditItemModal({ item, wishlists, onClose, onSave }: EditItemModalProps) {
  const [name, setName] = useState(item.name);
  const [brand, setBrand] = useState(item.brand ?? "");
  const [category, setCategory] = useState(item.category ?? "");
  const [targetPrice, setTargetPrice] = useState(
    item.target_price != null ? String(item.target_price) : ""
  );
  const [priority, setPriority] = useState<Priority>(item.priority);
  const [status, setStatus] = useState<ItemStatus>(item.status);
  const [notes, setNotes] = useState(item.notes ?? "");
  const [wishlistId, setWishlistId] = useState(item.wishlist_id);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !saving) {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, saving]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    try {
      const parsedPrice = targetPrice.trim() ? Number(targetPrice) : null;
      await onSave({
        name: name.trim(),
        brand: brand.trim() || null,
        category: category.trim() || null,
        target_price: parsedPrice != null && !Number.isNaN(parsedPrice) ? parsedPrice : null,
        priority,
        status,
        notes: notes.trim() || null,
        wishlist_id: wishlistId,
      });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="edit-bottle-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--spotlight-dim)] backdrop-blur-sm p-4"
      onClick={() => !saving && onClose()}
    >
      <div
        className="w-full max-w-md rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)] overflow-hidden animate-cellar-reveal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-4 border-b border-[var(--border-hairline)] px-6 py-4">
          <h3
            id="edit-bottle-title"
            className="text-base font-medium text-[var(--ink-primary)]"
          >
            Edit bottle
          </h3>
          <button
            type="button"
            onClick={onClose}
            disabled={saving}
            aria-label="Close dialog"
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-elevated)] text-[var(--ink-secondary)] transition-colors duration-150 ease-unslop hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] cursor-pointer disabled:opacity-40"
          >
            <X strokeWidth={1.5} className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="p-6 space-y-4">
          <label className="block space-y-2">
            <span className="block text-xs font-medium text-[var(--ink-secondary)]">
              Bottle name
            </span>
            <input
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="h-10 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-sm text-[var(--ink-primary)] transition-colors duration-150 ease-unslop focus:border-[var(--border-strong)] focus:outline-none"
            />
          </label>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block space-y-2">
              <span className="block text-xs font-medium text-[var(--ink-secondary)]">
                Producer or brand
              </span>
              <input
                type="text"
                value={brand}
                onChange={(e) => setBrand(e.target.value)}
                placeholder="Optional"
                className="h-10 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-sm text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] transition-colors duration-150 ease-unslop focus:border-[var(--border-strong)] focus:outline-none"
              />
            </label>

            <label className="block space-y-2">
              <span className="block text-xs font-medium text-[var(--ink-secondary)]">
                Target price (₹)
              </span>
              <input
                type="number"
                min="0"
                step="100"
                value={targetPrice}
                onChange={(e) => setTargetPrice(e.target.value)}
                placeholder="6500"
                className="h-10 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 font-mono text-sm text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] transition-colors duration-150 ease-unslop focus:border-[var(--border-strong)] focus:outline-none"
              />
            </label>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <label className="block space-y-2">
              <span className="block text-xs font-medium text-[var(--ink-secondary)]">
                Priority
              </span>
              <select
                value={priority}
                onChange={(e) => setPriority(e.target.value as Priority)}
                className="h-10 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none cursor-pointer"
              >
                <option value="high">High</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
              </select>
            </label>

            <label className="block space-y-2">
              <span className="block text-xs font-medium text-[var(--ink-secondary)]">Status</span>
              <select
                value={status}
                onChange={(e) => setStatus(e.target.value as ItemStatus)}
                className="h-10 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none cursor-pointer"
              >
                <option value="wanted">Wanted</option>
                <option value="found">Found</option>
                <option value="archived">Archived</option>
              </select>
            </label>

            <label className="block space-y-2">
              <span className="block text-xs font-medium text-[var(--ink-secondary)]">
                Category
              </span>
              <input
                type="text"
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                placeholder="Scotch"
                className="h-10 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)] focus:outline-none"
              />
            </label>
          </div>

          <label className="block space-y-2">
            <span className="block text-xs font-medium text-[var(--ink-secondary)]">Wishlist</span>
            <select
              value={wishlistId}
              onChange={(e) => setWishlistId(e.target.value)}
              className="h-10 w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 text-sm text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none cursor-pointer"
            >
              {wishlists.map((wl) => (
                <option key={wl.id} value={wl.id}>
                  {wl.name}
                </option>
              ))}
            </select>
          </label>

          <label className="block space-y-2">
            <span className="block text-xs font-medium text-[var(--ink-secondary)]">Notes</span>
            <textarea
              rows={3}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Cask preference, max price, store sighting"
              className="w-full rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3 text-sm leading-relaxed text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)] focus:outline-none resize-none"
            />
          </label>

          <div className="flex justify-end gap-2 pt-3 border-t border-[var(--border-hairline)]">
            <button
              type="button"
              onClick={onClose}
              disabled={saving}
              className="h-9 rounded-lg border border-[var(--border-hairline)] bg-transparent px-4 text-xs font-medium text-[var(--ink-secondary)] transition-colors duration-150 ease-unslop hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)] cursor-pointer disabled:opacity-40"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="h-9 rounded-lg bg-[var(--btn-primary-bg)] px-4 text-xs font-medium text-[var(--btn-primary-fg)] shadow-[var(--highlight-top)] transition-[background-color,transform] duration-150 ease-unslop hover:bg-[var(--btn-primary-hover)] active:scale-[0.98] disabled:opacity-40 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
            >
              {saving ? "Saving" : "Save changes"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
