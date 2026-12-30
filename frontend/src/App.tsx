import { Loader2, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Layout, type NavTab } from "./components/Layout";
import { ScanHistoryView } from "./components/ScanHistoryView";
import { ScanResultView } from "./components/ScanResultView";
import { UploadDropzone } from "./components/UploadDropzone";
import { WishlistManager } from "./components/WishlistManager";
import { useTheme } from "./hooks/useTheme";
import { api } from "./lib/api";
import {
  IN_FLIGHT_STATUSES,
  type DetectedBottle,
  type HealthResponse,
  type ScanDetail,
  type ScanProgressEvent,
  type ScanSummary,
  type Wishlist,
} from "./types/api";

export default function App() {
  const { theme, toggleTheme } = useTheme();
  const [activeTab, setActiveTab] = useState<NavTab>("scan");

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [wishlists, setWishlists] = useState<Wishlist[]>([]);
  const [scans, setScans] = useState<ScanSummary[]>([]);

  const [uploadWishlistId, setUploadWishlistId] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const [selectedScanId, setSelectedScanId] = useState<string | null>(null);
  const [activeScanDetail, setActiveScanDetail] = useState<ScanDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const sseUnsubsRef = useRef<Map<string, () => void>>(new Map());
  const selectedScanIdRef = useRef<string | null>(null);
  selectedScanIdRef.current = selectedScanId;

  const refreshHealth = useCallback(async () => {
    try {
      setHealth(await api.health());
    } catch {
      // backend starting up
    }
  }, []);

  const refreshWishlists = useCallback(async () => {
    const data = await api.listWishlists();
    setWishlists(data);
  }, []);

  const refreshScans = useCallback(async () => {
    const data = await api.listScans();
    setScans(data);
    return data;
  }, []);

  const loadScanDetail = useCallback(async (scanId: string) => {
    setLoadingDetail(true);
    try {
      const detail = await api.getScan(scanId);
      setActiveScanDetail(detail);
    } finally {
      setLoadingDetail(false);
    }
  }, []);

  // Initial load
  useEffect(() => {
    void refreshHealth();
    void refreshWishlists();
    void refreshScans().then((list) => {
      const latestCompleted = list.find((s) => s.status === "completed");
      if (latestCompleted) {
        setSelectedScanId(latestCompleted.id);
      }
    });
  }, [refreshHealth, refreshWishlists, refreshScans]);

  // Fetch full detail whenever selectedScanId changes
  useEffect(() => {
    if (!selectedScanId) {
      setActiveScanDetail(null);
      return;
    }
    void loadScanDetail(selectedScanId);
  }, [selectedScanId, loadScanDetail]);

  // Subscribe to live SSE streams for every in-flight background scan
  useEffect(() => {
    const inFlightIds = new Set(
      scans.filter((s) => IN_FLIGHT_STATUSES.has(s.status)).map((s) => s.id)
    );

    // Tear down finished subscriptions
    for (const [scanId, unsub] of sseUnsubsRef.current.entries()) {
      if (!inFlightIds.has(scanId)) {
        unsub();
        sseUnsubsRef.current.delete(scanId);
      }
    }

    // Attach subscriptions for newly active scans
    for (const scanId of inFlightIds) {
      if (sseUnsubsRef.current.has(scanId)) continue;

      const handleEvent = (ev: ScanProgressEvent) => {
        setScans((prev) =>
          prev.map((s) =>
            s.id === ev.scan_id
              ? {
                  ...s,
                  status: ev.status,
                  progress_pct: ev.progress_pct,
                  progress_message: ev.progress_message,
                  tile_count: ev.tile_count,
                  bottle_count: ev.bottle_count,
                  exact_match_count: ev.exact_match_count,
                  likely_match_count: ev.likely_match_count,
                  near_miss_count: ev.near_miss_count,
                  error_message: ev.error_message,
                }
              : s
          )
        );

        if (ev.status === "completed" || ev.status === "failed") {
          void refreshScans();
          void refreshHealth();
          if (selectedScanIdRef.current === ev.scan_id) {
            void loadScanDetail(ev.scan_id);
          }
        }
      };

      const unsub = api.subscribeScanEvents(scanId, handleEvent, () => {
        // Fallback refresh if SSE drops
        window.setTimeout(() => void refreshScans(), 1500);
      });
      sseUnsubsRef.current.set(scanId, unsub);
    }
  }, [scans, refreshScans, refreshHealth, loadScanDetail]);

  // Cleanup SSE on unmount
  useEffect(() => {
    const map = sseUnsubsRef.current;
    return () => {
      for (const unsub of map.values()) unsub();
      map.clear();
    };
  }, []);

  const activeScans = useMemo(
    () => scans.filter((s) => IN_FLIGHT_STATUSES.has(s.status)),
    [scans]
  );
  const recentFailedScans = useMemo(
    () => scans.filter((s) => s.status === "failed"),
    [scans]
  );
  const wantedTotal = useMemo(
    () => wishlists.reduce((acc, w) => acc + w.wanted_count, 0),
    [wishlists]
  );

  const handleUploadFiles = async (files: File[], wishlistId: string | null) => {
    setUploading(true);
    setErrorBanner(null);
    try {
      let latestUploaded: ScanSummary | null = null;
      for (const file of files) {
        const created = await api.uploadScan(file, wishlistId);
        latestUploaded = created;
        setScans((prev) => [created, ...prev.filter((s) => s.id !== created.id)]);
      }
      if (latestUploaded) {
        setSelectedScanId(latestUploaded.id);
      }
      void refreshHealth();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  };

  const handleInspectScan = (scanId: string) => {
    setSelectedScanId(scanId);
    setActiveTab("scan");
  };

  const handleRetryScan = async (scanId: string) => {
    setErrorBanner(null);
    try {
      const updated = await api.retryScan(scanId);
      setScans((prev) => prev.map((s) => (s.id === scanId ? updated : s)));
      setSelectedScanId(scanId);
      setActiveTab("scan");
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Retry failed");
    }
  };

  const handleRematch = async (scanId: string, wishlistId: string | null) => {
    const updated = await api.rematchScan(scanId, { wishlist_id: wishlistId });
    setActiveScanDetail(updated);
    await refreshScans();
  };

  const handleToggleFound = async (wishlistItemId: string, currentlyFound: boolean) => {
    await api.updateWishlistItem(wishlistItemId, {
      status: currentlyFound ? "wanted" : "found",
    });
    await refreshWishlists();
    if (selectedScanId) {
      await loadScanDetail(selectedScanId);
    }
  };

  const handleQuickAddBottleToWishlist = async (bottle: DetectedBottle, wishlistId: string) => {
    await api.createWishlistItem(wishlistId, {
      name: bottle.canonical_name,
      brand: bottle.brand,
      category: bottle.category,
    });
    await refreshWishlists();
  };

  const handleDeleteScan = async (scanId: string) => {
    await api.deleteScan(scanId);
    const remaining = await refreshScans();
    if (selectedScanId === scanId) {
      const next = remaining.find((s) => s.status === "completed") ?? null;
      setSelectedScanId(next?.id ?? null);
    }
  };

  const selectedScanSummary = scans.find((s) => s.id === selectedScanId) ?? null;
  const selectedIsRunning =
    selectedScanSummary != null && IN_FLIGHT_STATUSES.has(selectedScanSummary.status);
  const selectedFailed = selectedScanSummary?.status === "failed";

  return (
    <Layout
      activeTab={activeTab}
      onSelectTab={setActiveTab}
      theme={theme}
      onToggleTheme={toggleTheme}
      health={health}
      wantedTotal={wantedTotal}
      scanCount={scans.length}
      activeScans={activeScans}
      onJumpToActiveScan={handleInspectScan}
    >
      {activeTab === "scan" && (
        <div className="mx-auto max-w-[1440px] px-4 sm:px-6 py-6 space-y-6">
          {errorBanner && (
            <div className="border border-[var(--danger-border)] bg-[var(--danger-bg)] px-4 py-3 text-xs text-[var(--danger)] flex items-center justify-between">
              <span>{errorBanner}</span>
              <button
                type="button"
                onClick={() => setErrorBanner(null)}
                className="underline ml-4 cursor-pointer"
              >
                Dismiss
              </button>
            </div>
          )}

          <UploadDropzone
            wishlists={wishlists}
            selectedWishlistId={uploadWishlistId}
            onSelectWishlistId={setUploadWishlistId}
            onUploadFiles={handleUploadFiles}
            uploading={uploading}
            health={health}
            activeScans={activeScans}
            recentFailedScans={recentFailedScans}
            onInspectScan={handleInspectScan}
            onRetryScan={(id) => void handleRetryScan(id)}
            compact={Boolean(activeScanDetail && activeScanDetail.status === "completed")}
          />

          {/* Selected in-flight scan preview */}
          {selectedIsRunning && selectedScanSummary && (
            <div className="border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-6 flex flex-col sm:flex-row items-center gap-6">
              <img
                src={selectedScanSummary.image_url}
                alt={selectedScanSummary.original_filename}
                className="w-full sm:w-64 h-44 object-cover border border-[var(--border-hairline)] bg-[var(--bg-subtle)]"
              />
              <div className="flex-1 space-y-3 w-full">
                <div className="flex items-center gap-2">
                  <Loader2 className="h-4 w-4 animate-spin text-[var(--ink-primary)]" />
                  <h3 className="text-sm font-medium text-[var(--ink-primary)]">
                    Analyzing {selectedScanSummary.original_filename} in the background
                  </h3>
                </div>
                <p className="text-xs text-[var(--ink-secondary)]">
                  {selectedScanSummary.progress_message}
                </p>
                <div className="h-[2px] w-full bg-[var(--border-hairline)]">
                  <div
                    className="h-full bg-[var(--ink-primary)] transition-all duration-300"
                    style={{ width: `${Math.max(5, selectedScanSummary.progress_pct)}%` }}
                  />
                </div>
                <p className="font-mono-tabular text-[11px] text-[var(--ink-muted)]">
                  {selectedScanSummary.progress_pct}% complete · You can navigate to Wishlists or
                  upload additional shelf photos while this runs.
                </p>
              </div>
            </div>
          )}

          {/* Selected failed scan */}
          {selectedFailed && selectedScanSummary && (
            <div className="border border-[var(--danger-border)] bg-[var(--danger-bg)] p-5 flex flex-wrap items-center justify-between gap-4">
              <div className="space-y-1">
                <p className="text-sm font-medium text-[var(--danger)]">
                  Scan failed — {selectedScanSummary.original_filename}
                </p>
                <p className="text-xs text-[var(--ink-secondary)]">
                  {selectedScanSummary.error_message || "An unexpected error occurred."}
                </p>
              </div>
              <button
                type="button"
                onClick={() => void handleRetryScan(selectedScanSummary.id)}
                className="flex items-center gap-1.5 border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2 text-xs font-medium text-[var(--ink-primary)] cursor-pointer"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                <span>Retry Scan</span>
              </button>
            </div>
          )}

          {/* Completed side-by-side scan inspector */}
          {!selectedIsRunning && !selectedFailed && activeScanDetail?.status === "completed" && (
            <ScanResultView
              scan={activeScanDetail}
              wishlists={wishlists}
              onRematch={handleRematch}
              onToggleFound={handleToggleFound}
              onQuickAddBottleToWishlist={handleQuickAddBottleToWishlist}
              onDeleteScan={handleDeleteScan}
            />
          )}

          {loadingDetail && !activeScanDetail && !selectedIsRunning && (
            <div className="border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-12 text-center text-xs text-[var(--ink-muted)]">
              Loading scan details…
            </div>
          )}
        </div>
      )}

      {activeTab === "wishlists" && (
        <WishlistManager wishlists={wishlists} onWishlistsChanged={refreshWishlists} />
      )}

      {activeTab === "history" && (
        <ScanHistoryView
          scans={scans}
          onOpenScan={handleInspectScan}
          onRetryScan={(id) => void handleRetryScan(id)}
          onDeleteScan={(id) => void handleDeleteScan(id)}
        />
      )}
    </Layout>
  );
}
