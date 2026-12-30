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
import type { ItemStatus, Priority, Wishlist, WishlistItem } from "../types/api";
import { BulkAddModal } from "./BulkAddModal";

interface WishlistManagerProps {
  wishlists: Wishlist[];
  onWishlistsChanged: () => Promise<void>;
}

const PRIORITY_STYLES: Record<Priority, string> = {
  high: "text-[var(--match-near)] border-[var(--match-near-border)] bg-[var(--match-near-bg)]",
  medium: "text-[var(--ink-secondary)] border-[var(--border-hairline)] bg-[var(--bg-subtle)]",
  low: "text-[var(--ink-muted)] border-[var(--border-hairline)] bg-transparent",
};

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
    const timer = window.setTimeout(() => {
      void fetchItems();
    }, searchQuery ? 160 : 0);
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
    const msg =
      res.skipped_duplicates.length > 0
        ? `Added ${res.created.length} bottles (${res.skipped_duplicates.length} duplicate${res.skipped_duplicates.length === 1 ? "" : "s"} skipped).`
        : `Added ${res.created.length} bottles.`;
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

  return (
    <div className="mx-auto max-w-[1440px] px-4 sm:px-6 py-6">
      <div className="border border-[var(--border-hairline)] bg-[var(--bg-surface)] grid grid-cols-1 md:grid-cols-[260px_1fr] divide-y md:divide-y-0 md:divide-x divide-[var(--border-hairline)] min-h-[70vh]">
        {/* Left Named Wishlists Rail */}
        <aside className="flex flex-col bg-[var(--bg-canvas)]">
          <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-4 py-3">
            <span className="font-mono-tabular text-[11px] uppercase tracking-[0.08em] text-[var(--ink-secondary)]">
              Wishlists ({wishlists.length})
            </span>
            <button
              type="button"
              onClick={() => setCreatingList((v) => !v)}
              className="flex items-center gap-1 border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-1 text-[11px] font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)] cursor-pointer"
            >
              <FolderPlus className="h-3 w-3" />
              <span>New</span>
            </button>
          </div>

          {creatingList && (
            <form
              onSubmit={(e) => void handleCreateWishlist(e)}
              className="border-b border-[var(--border-hairline)] p-3 bg-[var(--bg-surface)] space-y-2"
            >
              <input
                type="text"
                autoFocus
                value={newListName}
                onChange={(e) => setNewListName(e.target.value)}
                placeholder="e.g. Bourbon Hunt, Wine…"
                className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none"
              />
              <div className="flex justify-end gap-1.5">
                <button
                  type="button"
                  onClick={() => {
                    setCreatingList(false);
                    setNewListName("");
                  }}
                  className="px-2 py-1 text-[11px] text-[var(--ink-muted)] hover:text-[var(--ink-primary)] cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="border border-[var(--border-strong)] bg-[var(--accent-ink)] px-2.5 py-1 text-[11px] font-medium text-[var(--accent-ink-fg)] cursor-pointer"
                >
                  Create
                </button>
              </div>
            </form>
          )}

          <div className="flex-1 divide-y divide-[var(--border-hairline)] overflow-y-auto">
            {wishlists.map((wl) => {
              const isSelected = wl.id === selectedWishlistId;
              const isRenaming = renamingListId === wl.id;
              return (
                <div
                  key={wl.id}
                  onClick={() => !isRenaming && setSelectedWishlistId(wl.id)}
                  className={`group flex items-center justify-between gap-2 px-4 py-3 cursor-pointer transition-colors ${
                    isSelected
                      ? "bg-[var(--bg-surface)] border-l-2 border-l-[var(--ink-primary)]"
                      : "hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  {isRenaming ? (
                    <form
                      className="flex-1 flex items-center gap-1"
                      onSubmit={(e) => {
                        e.preventDefault();
                        void handleRenameWishlist(wl.id);
                      }}
                    >
                      <input
                        type="text"
                        autoFocus
                        value={renameDraft}
                        onChange={(e) => setRenameDraft(e.target.value)}
                        onBlur={() => void handleRenameWishlist(wl.id)}
                        className="w-full border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-2 py-0.5 text-xs focus:outline-none"
                      />
                    </form>
                  ) : (
                    <>
                      <div className="min-w-0">
                        <p
                          className={`truncate text-xs ${
                            isSelected
                              ? "font-medium text-[var(--ink-primary)]"
                              : "text-[var(--ink-secondary)]"
                          }`}
                        >
                          {wl.name}
                        </p>
                        <p className="font-mono-tabular text-[10px] text-[var(--ink-muted)]">
                          {wl.wanted_count} wanted · {wl.found_count} found
                        </p>
                      </div>

                      <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setRenamingListId(wl.id);
                            setRenameDraft(wl.name);
                          }}
                          className="p-1 text-[var(--ink-muted)] hover:text-[var(--ink-primary)] cursor-pointer"
                          title="Rename wishlist"
                        >
                          <Edit3 className="h-3 w-3" />
                        </button>
                        {wishlists.length > 1 && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleDeleteWishlist(wl);
                            }}
                            className="p-1 text-[var(--ink-muted)] hover:text-[var(--danger)] cursor-pointer"
                            title="Delete wishlist"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        )}
                      </div>
                    </>
                  )}
                </div>
              );
            })}
          </div>
        </aside>

        {/* Right Items Workspace */}
        <section className="flex flex-col min-w-0">
          {!activeWishlist ? (
            <div className="flex-1 flex items-center justify-center p-12 text-xs text-[var(--ink-muted)]">
              Create a wishlist to start tracking bottles.
            </div>
          ) : (
            <>
              {/* Header + Quick Add */}
              <div className="border-b border-[var(--border-hairline)] p-4 sm:p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h1 className="text-base font-medium tracking-tight text-[var(--ink-primary)]">
                      {activeWishlist.name}
                    </h1>
                    <p className="font-mono-tabular text-[11px] text-[var(--ink-muted)]">
                      {activeWishlist.wanted_count} wanted · {activeWishlist.found_count} found ·{" "}
                      {activeWishlist.item_count} total
                    </p>
                  </div>

                  <button
                    type="button"
                    onClick={() => setShowBulkModal(true)}
                    className="flex items-center gap-1.5 border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-1.5 text-xs font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)] transition-colors cursor-pointer"
                  >
                    <Layers className="h-3.5 w-3.5" />
                    <span>Bulk Add</span>
                  </button>
                </div>

                {/* Single bottle quick-add bar */}
                <form onSubmit={(e) => void handleQuickAdd(e)} className="flex items-stretch gap-2">
                  <input
                    type="text"
                    value={quickAddName}
                    onChange={(e) => setQuickAddName(e.target.value)}
                    placeholder="Add a bottle name (e.g. Lagavulin 16, Blanton's Single Barrel) and press Enter…"
                    className="flex-1 border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)] focus:outline-none"
                  />
                  <button
                    type="submit"
                    disabled={addingQuick || !quickAddName.trim()}
                    className="flex items-center gap-1.5 border border-[var(--border-strong)] bg-[var(--accent-ink)] px-4 py-2 text-xs font-medium text-[var(--accent-ink-fg)] hover:opacity-90 disabled:opacity-45 cursor-pointer"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>Add</span>
                  </button>
                </form>

                {bulkBanner && (
                  <div className="border border-[var(--match-exact-border)] bg-[var(--match-exact-bg)] px-3 py-2 text-xs text-[var(--match-exact)]">
                    {bulkBanner}
                  </div>
                )}
              </div>

              {/* Filter & search toolbar */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-4 sm:px-5 py-2.5">
                <div className="flex items-center gap-2">
                  <div className="flex items-center border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[11px]">
                    {(["all", "wanted", "found"] as const).map((st) => (
                      <button
                        key={st}
                        type="button"
                        onClick={() => setStatusFilter(st)}
                        className={`px-2.5 py-1 capitalize transition-colors cursor-pointer ${
                          statusFilter === st
                            ? "bg-[var(--accent-ink)] text-[var(--accent-ink-fg)] font-medium"
                            : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                        }`}
                      >
                        {st}
                      </button>
                    ))}
                  </div>

                  <select
                    value={priorityFilter}
                    onChange={(e) => setPriorityFilter(e.target.value as "all" | Priority)}
                    className="border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-1 text-[11px] text-[var(--ink-secondary)] focus:border-[var(--border-strong)] focus:outline-none cursor-pointer"
                    aria-label="Filter by priority"
                  >
                    <option value="all">All priorities</option>
                    <option value="high">High priority</option>
                    <option value="medium">Medium priority</option>
                    <option value="low">Low priority</option>
                  </select>
                </div>

                <div className="relative flex items-center w-full sm:w-64">
                  <Search className="h-3.5 w-3.5 text-[var(--ink-muted)] absolute left-2.5 pointer-events-none" />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search bottles or notes…"
                    className="w-full border border-[var(--border-hairline)] bg-[var(--bg-surface)] pl-8 pr-3 py-1 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)] focus:outline-none"
                  />
                </div>
              </div>

              {/* Bottle list */}
              <div className="flex-1 divide-y divide-[var(--border-hairline)] overflow-y-auto">
                {loadingItems ? (
                  <div className="p-10 text-center text-xs text-[var(--ink-muted)]">Loading…</div>
                ) : items.length === 0 ? (
                  <div className="p-12 text-center space-y-2">
                    <p className="text-xs font-medium text-[var(--ink-primary)]">
                      No bottles in this view yet
                    </p>
                    <p className="text-[11px] text-[var(--ink-muted)]">
                      Type a bottle name above or use Bulk Add to paste your list at once.
                    </p>
                  </div>
                ) : (
                  items.map((item) => {
                    const isFound = item.status === "found";
                    return (
                      <div
                        key={item.id}
                        className="group flex items-start justify-between gap-3 px-4 sm:px-5 py-3 hover:bg-[var(--bg-canvas)] transition-colors"
                      >
                        <div className="flex items-start gap-3 min-w-0">
                          <button
                            type="button"
                            onClick={() => void handleToggleItemStatus(item)}
                            title={isFound ? "Mark as wanted again" : "Mark as found"}
                            className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center border transition-colors cursor-pointer ${
                              isFound
                                ? "border-[var(--match-exact)] bg-[var(--match-exact)] text-white"
                                : "border-[var(--ink-muted)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)]"
                            }`}
                          >
                            {isFound && <Check className="h-3 w-3 stroke-[2.5]" />}
                          </button>

                          <div className="min-w-0 space-y-1">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span
                                className={`text-sm font-medium ${
                                  isFound
                                    ? "line-through text-[var(--ink-muted)]"
                                    : "text-[var(--ink-primary)]"
                                }`}
                              >
                                {item.name}
                              </span>
                              <span
                                className={`font-mono-tabular text-[10px] uppercase tracking-[0.05em] px-1.5 py-0.5 border ${PRIORITY_STYLES[item.priority]}`}
                              >
                                {item.priority}
                              </span>
                              {item.category && (
                                <span className="font-mono-tabular text-[10px] uppercase text-[var(--ink-muted)]">
                                  {item.category}
                                </span>
                              )}
                              {item.target_price != null && (
                                <span className="font-mono-tabular text-[11px] text-[var(--ink-secondary)]">
                                  ${item.target_price.toFixed(0)}
                                </span>
                              )}
                            </div>
                            {item.notes && (
                              <p className="text-xs text-[var(--ink-secondary)] line-clamp-2">
                                {item.notes}
                              </p>
                            )}
                          </div>
                        </div>

                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            onClick={() => setEditingItem(item)}
                            className="flex h-7 w-7 items-center justify-center border border-transparent text-[var(--ink-muted)] hover:border-[var(--border-hairline)] hover:text-[var(--ink-primary)] cursor-pointer"
                            title="Edit details"
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleDeleteItem(item.id)}
                            className="flex h-7 w-7 items-center justify-center border border-transparent text-[var(--ink-muted)] hover:border-[var(--danger-border)] hover:text-[var(--danger)] cursor-pointer"
                            title="Delete bottle"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </>
          )}
        </section>
      </div>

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
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md border border-[var(--border-strong)] bg-[var(--bg-surface)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-5 py-3.5">
          <h3 className="text-sm font-medium text-[var(--ink-primary)]">Edit Bottle</h3>
          <button
            type="button"
            onClick={onClose}
            className="flex h-7 w-7 items-center justify-center border border-[var(--border-hairline)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="p-5 space-y-3.5 text-xs">
          <label className="block space-y-1">
            <span className="text-[11px] uppercase tracking-[0.06em] text-[var(--ink-muted)]">
              Bottle Name
            </span>
            <input
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none"
            />
          </label>

          <div className="grid grid-cols-2 gap-3">
            <label className="block space-y-1">
              <span className="text-[11px] uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                Producer / Brand
              </span>
              <input
                type="text"
                value={brand}
                onChange={(e) => setBrand(e.target.value)}
                placeholder="Optional"
                className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none"
              />
            </label>

            <label className="block space-y-1">
              <span className="text-[11px] uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                Target Price ($)
              </span>
              <input
                type="number"
                min="0"
                step="0.01"
                value={targetPrice}
                onChange={(e) => setTargetPrice(e.target.value)}
                placeholder="e.g. 95"
                className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2 font-mono-tabular text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none"
              />
            </label>
          </div>

          <div className="grid grid-cols-3 gap-2.5">
            <label className="block space-y-1">
              <span className="text-[11px] uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                Priority
              </span>
              <select
                value={priority}
                onChange={(e) => setPriority(e.target.value as Priority)}
                className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-2 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none"
              >
                <option value="high">High</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
              </select>
            </label>

            <label className="block space-y-1">
              <span className="text-[11px] uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                Status
              </span>
              <select
                value={status}
                onChange={(e) => setStatus(e.target.value as ItemStatus)}
                className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-2 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none"
              >
                <option value="wanted">Wanted</option>
                <option value="found">Found</option>
                <option value="archived">Archived</option>
              </select>
            </label>

            <label className="block space-y-1">
              <span className="text-[11px] uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                Category
              </span>
              <input
                type="text"
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                placeholder="scotch"
                className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-2 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none"
              />
            </label>
          </div>

          <label className="block space-y-1">
            <span className="text-[11px] uppercase tracking-[0.06em] text-[var(--ink-muted)]">
              Wishlist
            </span>
            <select
              value={wishlistId}
              onChange={(e) => setWishlistId(e.target.value)}
              className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-2 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none"
            >
              {wishlists.map((wl) => (
                <option key={wl.id} value={wl.id}>
                  {wl.name}
                </option>
              ))}
            </select>
          </label>

          <label className="block space-y-1">
            <span className="text-[11px] uppercase tracking-[0.06em] text-[var(--ink-muted)]">
              Notes
            </span>
            <textarea
              rows={3}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Cask preference, max price, store sighting…"
              className="w-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2 text-xs text-[var(--ink-primary)] focus:border-[var(--border-strong)] focus:outline-none resize-none"
            />
          </label>

          <div className="flex justify-end gap-2 pt-2 border-t border-[var(--border-hairline)]">
            <button
              type="button"
              onClick={onClose}
              className="border border-[var(--border-hairline)] px-3.5 py-2 text-xs text-[var(--ink-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="border border-[var(--border-strong)] bg-[var(--accent-ink)] px-4 py-2 text-xs font-medium text-[var(--accent-ink-fg)] hover:opacity-90 disabled:opacity-45 cursor-pointer"
            >
              {saving ? "Saving…" : "Save Changes"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
