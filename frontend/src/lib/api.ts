import type {
  BulkAddResult,
  HealthResponse,
  ItemStatus,
  Priority,
  ScanDetail,
  ScanProgressEvent,
  ScanSummary,
  Wishlist,
  WishlistItem,
} from "../types/api";

async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") {
        message = body.detail;
      }
    } catch {
      // ignore non-JSON body
    }
    throw new Error(message);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return res.json() as Promise<T>;
}

export const api = {
  health(): Promise<HealthResponse> {
    return apiFetch("/api/health");
  },

  // --- Wishlists ---
  listWishlists(): Promise<Wishlist[]> {
    return apiFetch("/api/wishlists");
  },

  createWishlist(payload: { name: string; description?: string | null }): Promise<Wishlist> {
    return apiFetch("/api/wishlists", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  updateWishlist(
    wishlistId: string,
    payload: { name?: string; description?: string | null }
  ): Promise<Wishlist> {
    return apiFetch(`/api/wishlists/${wishlistId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  deleteWishlist(wishlistId: string): Promise<void> {
    return apiFetch(`/api/wishlists/${wishlistId}`, { method: "DELETE" });
  },

  // --- Wishlist Items ---
  listWishlistItems(params: {
    wishlistId?: string | null;
    status?: string;
    priority?: string;
    q?: string;
  }): Promise<WishlistItem[]> {
    const qs = new URLSearchParams();
    if (params.wishlistId) qs.set("wishlist_id", params.wishlistId);
    if (params.status && params.status !== "all") qs.set("status", params.status);
    if (params.priority && params.priority !== "all") qs.set("priority", params.priority);
    if (params.q && params.q.trim()) qs.set("q", params.q.trim());
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch(`/api/wishlist-items${suffix}`);
  },

  createWishlistItem(
    wishlistId: string,
    payload: {
      name: string;
      brand?: string | null;
      category?: string | null;
      target_price?: number | null;
      priority?: Priority;
      notes?: string | null;
    }
  ): Promise<WishlistItem> {
    return apiFetch(`/api/wishlists/${wishlistId}/items`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  bulkCreateWishlistItems(
    wishlistId: string,
    payload: { raw_text: string; category?: string | null; priority?: Priority }
  ): Promise<BulkAddResult> {
    return apiFetch(`/api/wishlists/${wishlistId}/items/bulk`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  updateWishlistItem(
    itemId: string,
    payload: {
      name?: string;
      brand?: string | null;
      category?: string | null;
      target_price?: number | null;
      priority?: Priority;
      status?: ItemStatus;
      notes?: string | null;
      wishlist_id?: string;
    }
  ): Promise<WishlistItem> {
    return apiFetch(`/api/wishlist-items/${itemId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  deleteWishlistItem(itemId: string): Promise<void> {
    return apiFetch(`/api/wishlist-items/${itemId}`, { method: "DELETE" });
  },

  // --- Scans ---
  uploadScan(file: File, wishlistId: string | null): Promise<ScanSummary> {
    const form = new FormData();
    form.append("file", file);
    if (wishlistId) {
      form.append("wishlist_id", wishlistId);
    }
    return apiFetch("/api/scans", {
      method: "POST",
      body: form,
    });
  },

  listScans(limit = 50): Promise<ScanSummary[]> {
    return apiFetch(`/api/scans?limit=${limit}`);
  },

  getScan(scanId: string): Promise<ScanDetail> {
    return apiFetch(`/api/scans/${scanId}`);
  },

  rematchScan(
    scanId: string,
    payload: { wishlist_id: string | null; include_found?: boolean }
  ): Promise<ScanDetail> {
    return apiFetch(`/api/scans/${scanId}/rematch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },

  retryScan(scanId: string): Promise<ScanSummary> {
    return apiFetch(`/api/scans/${scanId}/retry`, { method: "POST" });
  },

  deleteScan(scanId: string): Promise<void> {
    return apiFetch(`/api/scans/${scanId}`, { method: "DELETE" });
  },

  subscribeScanEvents(
    scanId: string,
    onEvent: (event: ScanProgressEvent) => void,
    onError?: () => void
  ): () => void {
    const es = new EventSource(`/api/scans/${scanId}/events`);
    es.onmessage = (msg) => {
      try {
        const parsed = JSON.parse(msg.data) as ScanProgressEvent;
        onEvent(parsed);
        if (parsed.status === "completed" || parsed.status === "failed") {
          es.close();
        }
      } catch {
        // ignore keepalive / malformed chunk
      }
    };
    es.onerror = () => {
      es.close();
      onError?.();
    };
    return () => es.close();
  },
};
