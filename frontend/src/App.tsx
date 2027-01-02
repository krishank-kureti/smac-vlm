import { AlertCircle, Loader2, RefreshCw, Upload, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Layout, type NavTab } from "./components/Layout";
import { LiveScanStage } from "./components/LiveScanStage";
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

interface LocalPreview {
  scanId: string | null;
  url: string;
  filename: string;
  width?: number;
  height?: number;
  isHeic?: boolean;
}

function isScanStreamActive(
  scan: Pick<ScanSummary, "status" | "enrichment_status">
): boolean {
  return (
    IN_FLIGHT_STATUSES.has(scan.status) ||
    (scan.status === "completed" && scan.enrichment_status === "enriching")
  );
}

function isHeicFile(file: File): boolean {
  return /\.heic$|\.heif$/i.test(file.name) || /heic|heif/i.test(file.type);
}

export default function App() {
  const { theme, toggleTheme } = useTheme();
  const [activeTab, setActiveTab] = useState<NavTab>("scan");

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [wishlists, setWishlists] = useState<Wishlist[]>([]);
  const [scans, setScans] = useState<ScanSummary[]>([]);

  const [uploadWishlistId, setUploadWishlistId] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  // Always start fresh on UploadDropzone — never auto-load older scans
  const [selectedScanId, setSelectedScanId] = useState<string | null>(null);
  const [activeScanDetail, setActiveScanDetail] = useState<ScanDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [localPreview, setLocalPreview] = useState<LocalPreview | null>(null);
  const [previewBoxesByScanId, setPreviewBoxesByScanId] = useState<
    Record<string, [number, number, number, number][]>
  >({});

  const sseUnsubsRef = useRef<Map<string, () => void>>(new Map());
  const phase1FetchedRef = useRef<Set<string>>(new Set());
  const selectedScanIdRef = useRef<string | null>(null);
  selectedScanIdRef.current = selectedScanId;
  const activeScanDetailRef = useRef<ScanDetail | null>(null);
  activeScanDetailRef.current = activeScanDetail;
  const localPreviewUrlRef = useRef<string | null>(null);
  const uploadCancelledRef = useRef(false);

  const replaceLocalPreview = useCallback((next: LocalPreview | null) => {
    const prevUrl = localPreviewUrlRef.current;
    if (prevUrl && prevUrl !== next?.url) {
      URL.revokeObjectURL(prevUrl);
    }
    localPreviewUrlRef.current = next?.url ?? null;
    setLocalPreview(next);
  }, []);

  const clearLocalPreviewForScan = useCallback((scanId: string) => {
    setLocalPreview((prev) => {
      if (!prev || prev.scanId !== scanId) return prev;
      if (localPreviewUrlRef.current === prev.url) {
        URL.revokeObjectURL(prev.url);
        localPreviewUrlRef.current = null;
      }
      return null;
    });
  }, []);

  const clearPreviewBoxes = useCallback((scanId: string) => {
    setPreviewBoxesByScanId((prev) => {
      if (!(scanId in prev)) return prev;
      const next = { ...prev };
      delete next[scanId];
      return next;
    });
  }, []);

  // Revoke any active object URL on unmount
  useEffect(() => {
    return () => {
      if (localPreviewUrlRef.current) {
        URL.revokeObjectURL(localPreviewUrlRef.current);
        localPreviewUrlRef.current = null;
      }
    };
  }, []);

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

  const loadScanDetail = useCallback(
    async (scanId: string, options?: { silent?: boolean }) => {
      const silent = options?.silent ?? false;
      if (!silent) {
        setLoadingDetail(true);
      }
      try {
        const detail = await api.getScan(scanId);
        if (selectedScanIdRef.current === scanId) {
          setActiveScanDetail(detail);
        }
      } finally {
        if (!silent) {
          setLoadingDetail(false);
        }
      }
    },
    []
  );

  // Initial load: fetch metadata without auto-selecting older scans
  useEffect(() => {
    void refreshHealth();
    void refreshWishlists();
    void refreshScans();
  }, [refreshHealth, refreshWishlists, refreshScans]);

  // Fetch full detail whenever selectedScanId changes
  useEffect(() => {
    if (!selectedScanId) {
      setActiveScanDetail(null);
      return;
    }
    void loadScanDetail(selectedScanId);
  }, [selectedScanId, loadScanDetail]);

  // Subscribe to live SSE streams for every in-flight or actively enriching scan
  useEffect(() => {
    const liveIds = new Set(scans.filter(isScanStreamActive).map((s) => s.id));

    // Tear down finished subscriptions
    for (const [scanId, unsub] of sseUnsubsRef.current.entries()) {
      if (!liveIds.has(scanId)) {
        unsub();
        sseUnsubsRef.current.delete(scanId);
        phase1FetchedRef.current.delete(scanId);
      }
    }

    // Attach subscriptions for newly active (in-flight or enriching) scans
    for (const scanId of liveIds) {
      if (sseUnsubsRef.current.has(scanId)) continue;

      const es = new EventSource(`/api/scans/${scanId}/events`);
      const closeStream = () => {
        es.close();
        if (sseUnsubsRef.current.get(scanId) === closeStream) {
          sseUnsubsRef.current.delete(scanId);
        }
      };

      es.onmessage = (msg) => {
        let ev: ScanProgressEvent;
        try {
          ev = JSON.parse(msg.data) as ScanProgressEvent;
        } catch {
          return;
        }

        if (IN_FLIGHT_STATUSES.has(ev.status)) {
          phase1FetchedRef.current.delete(ev.scan_id);
        }

        if (ev.preview_boxes && ev.preview_boxes.length > 0) {
          setPreviewBoxesByScanId((prev) => ({
            ...prev,
            [ev.scan_id]: ev.preview_boxes!,
          }));
        }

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
                  enrichment_status: ev.enrichment_status ?? s.enrichment_status,
                  enriched_count: ev.enriched_count ?? s.enriched_count,
                  error_message: ev.error_message,
                }
              : s
          )
        );

        if (ev.enrichment_status !== undefined || ev.enriched_count !== undefined) {
          setActiveScanDetail((prev) =>
            prev && prev.id === ev.scan_id
              ? {
                  ...prev,
                  enrichment_status: ev.enrichment_status ?? prev.enrichment_status,
                  enriched_count: ev.enriched_count ?? prev.enriched_count,
                }
              : prev
          );
        }

        if (ev.status === "failed") {
          closeStream();
          phase1FetchedRef.current.delete(ev.scan_id);
          clearPreviewBoxes(ev.scan_id);
          clearLocalPreviewForScan(ev.scan_id);
          void refreshScans();
          void refreshHealth();
          if (selectedScanIdRef.current === ev.scan_id) {
            void loadScanDetail(ev.scan_id, { silent: true });
          }
          return;
        }

        if (ev.status === "completed") {
          if (selectedScanIdRef.current !== ev.scan_id) {
            clearPreviewBoxes(ev.scan_id);
          }

          if (ev.enrichment_status === "enriching") {
            if (!phase1FetchedRef.current.has(ev.scan_id)) {
              phase1FetchedRef.current.add(ev.scan_id);
              void refreshScans();
              void refreshHealth();
              if (selectedScanIdRef.current === ev.scan_id) {
                const current = activeScanDetailRef.current;
                const alreadyLoadedCompleted =
                  current?.id === ev.scan_id && current.status === "completed";
                if (!alreadyLoadedCompleted) {
                  void loadScanDetail(ev.scan_id, { silent: true });
                }
              }
            }
          } else {
            closeStream();
            phase1FetchedRef.current.delete(ev.scan_id);
            void refreshScans();
            void refreshHealth();
            if (selectedScanIdRef.current === ev.scan_id) {
              void loadScanDetail(ev.scan_id, { silent: true });
            }
          }
        }
      };

      es.onerror = () => {
        closeStream();
        window.setTimeout(() => {
          void refreshScans();
          if (selectedScanIdRef.current === scanId) {
            void loadScanDetail(scanId, { silent: true });
          }
        }, 1500);
      };

      sseUnsubsRef.current.set(scanId, closeStream);
    }
  }, [scans, refreshScans, refreshHealth, loadScanDetail, clearPreviewBoxes, clearLocalPreviewForScan]);

  // Cleanup SSE on unmount
  useEffect(() => {
    const map = sseUnsubsRef.current;
    return () => {
      for (const unsub of Array.from(map.values())) unsub();
      map.clear();
    };
  }, []);

  const activeScans = useMemo(
    () => scans.filter((s) => IN_FLIGHT_STATUSES.has(s.status)),
    [scans]
  );
  const wantedTotal = useMemo(
    () => wishlists.reduce((acc, w) => acc + w.wanted_count, 0),
    [wishlists]
  );

  const handleNewScan = useCallback(() => {
    uploadCancelledRef.current = true;
    setSelectedScanId(null);
    setActiveScanDetail(null);
    setErrorBanner(null);
    replaceLocalPreview(null);
    setActiveTab("scan");
  }, [replaceLocalPreview]);

  const handleUploadFiles = async (files: File[], wishlistId: string | null) => {
    if (files.length === 0) return;

    uploadCancelledRef.current = false;
    setUploading(true);
    setErrorBanner(null);
    setSelectedScanId(null);
    setActiveScanDetail(null);
    setActiveTab("scan");

    // Immediately show local object URL preview before POST finishes
    const primaryFile = files[files.length - 1];
    const heic = isHeicFile(primaryFile);
    const previewUrl = URL.createObjectURL(primaryFile);
    replaceLocalPreview({
      scanId: null,
      url: previewUrl,
      filename: primaryFile.name,
      isHeic: heic,
    });

    if (!heic) {
      const probe = new Image();
      probe.onload = () => {
        setLocalPreview((prev) =>
          prev && prev.url === previewUrl
            ? { ...prev, width: probe.naturalWidth, height: probe.naturalHeight }
            : prev
        );
      };
      probe.src = previewUrl;
    }

    try {
      let latestUploaded: ScanSummary | null = null;
      for (const file of files) {
        const created = await api.uploadScan(file, wishlistId);
        latestUploaded = created;
        setScans((prev) => [created, ...prev.filter((s) => s.id !== created.id)]);
      }

      if (latestUploaded && !uploadCancelledRef.current) {
        const uploadedId = latestUploaded.id;
        const uploadedWidth = latestUploaded.image_width;
        const uploadedHeight = latestUploaded.image_height;

        if (heic) {
          replaceLocalPreview(null);
        } else {
          setLocalPreview((prev) =>
            prev && prev.url === previewUrl
              ? {
                  ...prev,
                  scanId: uploadedId,
                  width: uploadedWidth || prev.width,
                  height: uploadedHeight || prev.height,
                }
              : prev
          );
        }
        setSelectedScanId(uploadedId);
      }
      void refreshHealth();
    } catch (err) {
      replaceLocalPreview(null);
      if (!uploadCancelledRef.current) {
        setErrorBanner(err instanceof Error ? err.message : "Upload failed");
      }
    } finally {
      setUploading(false);
    }
  };

  const handleInspectScan = (scanId: string) => {
    setErrorBanner(null);
    setSelectedScanId(scanId);
    setActiveTab("scan");
  };

  const handleRetryScan = async (scanId: string) => {
    setErrorBanner(null);
    try {
      const updated = await api.retryScan(scanId);
      phase1FetchedRef.current.delete(scanId);
      clearPreviewBoxes(scanId);
      setScans((prev) => prev.map((s) => (s.id === scanId ? updated : s)));
      setActiveScanDetail((prev) => (prev?.id === scanId ? null : prev));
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
      await loadScanDetail(selectedScanId, { silent: true });
    }
  };

  const handleQuickAddBottleToWishlist = async (bottle: DetectedBottle, wishlistId: string) => {
    await api.createWishlistItem(wishlistId, {
      name: bottle.canonical_name,
      brand: bottle.brand,
      category: bottle.category,
    });
    await refreshWishlists();
    if (selectedScanId) {
      await loadScanDetail(selectedScanId, { silent: true });
    }
  };

  const handleDeleteScan = async (scanId: string) => {
    await api.deleteScan(scanId);
    clearPreviewBoxes(scanId);
    clearLocalPreviewForScan(scanId);
    await refreshScans();
    if (selectedScanId === scanId) {
      setSelectedScanId(null);
      setActiveScanDetail(null);
    }
  };

  const selectedScanSummary = scans.find((s) => s.id === selectedScanId) ?? null;
  const selectedIsRunning =
    selectedScanSummary != null && IN_FLIGHT_STATUSES.has(selectedScanSummary.status);
  const selectedFailed = selectedScanSummary?.status === "failed";
  const displayedScanDetail =
    activeScanDetail && activeScanDetail.id === selectedScanId ? activeScanDetail : null;

  // Release local blob preview and temporary YOLO preview boxes once completed ScanResultView hydrates
  useEffect(() => {
    if (displayedScanDetail && displayedScanDetail.status === "completed") {
      clearPreviewBoxes(displayedScanDetail.id);
      if (localPreview && localPreview.scanId === displayedScanDetail.id) {
        clearLocalPreviewForScan(displayedScanDetail.id);
      }
    }
  }, [displayedScanDetail, localPreview, clearLocalPreviewForScan, clearPreviewBoxes]);

  // Safety net: if scan summary finished enriching before a second SSE frame arrived, silently hydrate detail
  useEffect(() => {
    if (
      selectedScanSummary &&
      displayedScanDetail &&
      selectedScanSummary.status === "completed" &&
      displayedScanDetail.status === "completed" &&
      displayedScanDetail.enrichment_status === "enriching" &&
      selectedScanSummary.enrichment_status !== "enriching"
    ) {
      void loadScanDetail(selectedScanSummary.id, { silent: true });
    }
  }, [selectedScanSummary, displayedScanDetail, loadScanDetail]);

  const activeLocalPreviewForSelected =
    localPreview &&
    (!selectedScanId || localPreview.scanId === selectedScanId || localPreview.scanId === null)
      ? localPreview
      : null;

  const isSeamlessHandoff =
    Boolean(selectedScanSummary) &&
    selectedScanSummary!.status === "completed" &&
    displayedScanDetail?.status !== "completed" &&
    Boolean(activeLocalPreviewForSelected);

  const showLiveStage =
    (uploading && Boolean(activeLocalPreviewForSelected)) ||
    (selectedIsRunning && Boolean(selectedScanSummary)) ||
    isSeamlessHandoff;

  const showCompletedResult =
    !showLiveStage && !selectedFailed && displayedScanDetail?.status === "completed";

  const showDetailLoader =
    !showLiveStage &&
    !selectedFailed &&
    !showCompletedResult &&
    Boolean(selectedScanId) &&
    (loadingDetail || selectedScanSummary?.status === "completed");

  const showFreshArrival =
    !showLiveStage && !selectedFailed && !showCompletedResult && !showDetailLoader;

  const showNewScanButton = activeTab !== "scan" || Boolean(selectedScanId) || uploading;

  return (
    <Layout
      activeTab={activeTab}
      onSelectTab={setActiveTab}
      theme={theme}
      onToggleTheme={toggleTheme}
      wantedTotal={wantedTotal}
      scanCount={scans.length}
      activeScans={activeScans}
      showNewScanButton={showNewScanButton}
      onNewScan={handleNewScan}
      onJumpToActiveScan={handleInspectScan}
    >
      {activeTab === "scan" && (
        <div className="flex-1 flex flex-col min-h-0">
          {errorBanner && (
            <div className="border-b border-[var(--danger-border)] bg-[var(--danger-bg)] px-4 sm:px-6 py-2 text-xs text-[var(--danger)] flex items-center justify-between gap-3">
              <div className="flex items-center gap-2 min-w-0">
                <AlertCircle strokeWidth={1.5} className="h-4 w-4 shrink-0" />
                <span className="truncate">{errorBanner}</span>
              </div>
              <button
                type="button"
                onClick={() => setErrorBanner(null)}
                className="flex h-6 w-6 shrink-0 items-center justify-center rounded-[6px] transition-colors duration-150 ease-unslop hover:bg-[var(--danger-bg)] cursor-pointer"
                aria-label="Dismiss error"
              >
                <X strokeWidth={1.5} className="h-4 w-4" />
              </button>
            </div>
          )}

          {/* Fresh Arrival Upload Screen */}
          {showFreshArrival && (
            <UploadDropzone
              wishlists={wishlists}
              selectedWishlistId={uploadWishlistId}
              onSelectWishlistId={setUploadWishlistId}
              onUploadFiles={handleUploadFiles}
              uploading={uploading}
              health={health}
            />
          )}

          {/* Instant Full-Viewport Live Scan Stage */}
          {showLiveStage && (
            <LiveScanStage
              imageUrl={
                (activeLocalPreviewForSelected && !activeLocalPreviewForSelected.isHeic
                  ? activeLocalPreviewForSelected.url
                  : null) ||
                selectedScanSummary?.image_url ||
                activeLocalPreviewForSelected?.url ||
                ""
              }
              filename={
                selectedScanSummary?.original_filename ||
                activeLocalPreviewForSelected?.filename ||
                "Shelf photo"
              }
              imageWidth={
                selectedScanSummary?.image_width || activeLocalPreviewForSelected?.width
              }
              imageHeight={
                selectedScanSummary?.image_height || activeLocalPreviewForSelected?.height
              }
              status={
                isSeamlessHandoff
                  ? "matching"
                  : selectedScanSummary?.status ?? "queued"
              }
              progressPct={
                isSeamlessHandoff
                  ? 100
                  : selectedScanSummary?.progress_pct ?? 6
              }
              progressMessage={
                isSeamlessHandoff
                  ? "Opening shelf inspector"
                  : selectedScanSummary?.progress_message || "Uploading shelf photo"
              }
              bottleCount={selectedScanSummary?.bottle_count ?? 0}
              previewBoxes={
                selectedScanSummary
                  ? previewBoxesByScanId[selectedScanSummary.id] ?? []
                  : []
              }
              onCancelNewScan={handleNewScan}
            />
          )}

          {/* Failure Card */}
          {selectedFailed && selectedScanSummary && !showLiveStage && (
            <div className="flex-1 flex items-center justify-center p-6 animate-cellar-reveal">
              <div className="w-full max-w-md rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-6 space-y-5">
                <div className="flex items-start gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-[var(--danger-border)] bg-[var(--danger-bg)] text-[var(--danger)]">
                    <AlertCircle strokeWidth={1.5} className="h-5 w-5" />
                  </div>
                  <div className="min-w-0 space-y-1">
                    <h2 className="text-base font-medium text-[var(--ink-primary)]">
                      Could not scan this shelf
                    </h2>
                    <p className="font-mono text-xs text-[var(--ink-muted)] truncate">
                      {selectedScanSummary.original_filename}
                    </p>
                  </div>
                </div>

                <div className="rounded-lg border border-[var(--danger-border)] bg-[var(--danger-bg)] px-4 py-3 text-xs text-[var(--ink-secondary)] leading-relaxed">
                  {selectedScanSummary.error_message ||
                    "The scanner could not process this photo"}
                </div>

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => void handleRetryScan(selectedScanSummary.id)}
                    className="inline-flex h-9 items-center gap-2 rounded-lg bg-[var(--btn-primary-bg)] px-4 text-xs font-medium text-[var(--btn-primary-fg)] shadow-[var(--highlight-top)] transition-[background-color,transform] duration-150 ease-unslop hover:bg-[var(--btn-primary-hover)] active:scale-[0.98] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)] cursor-pointer"
                  >
                    <RefreshCw strokeWidth={1.5} className="h-4 w-4" />
                    <span>Try again</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleNewScan}
                    className="inline-flex h-9 items-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-4 text-xs font-medium text-[var(--ink-primary)] transition-[background-color,border-color,transform] duration-150 ease-unslop hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)] active:scale-[0.98] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)] cursor-pointer"
                  >
                    <Upload strokeWidth={1.5} className="h-4 w-4 text-[var(--ink-secondary)]" />
                    <span>Upload another photo</span>
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* Completed Viewport-Locked Split Inspector */}
          {showCompletedResult && displayedScanDetail && (
            <ScanResultView
              key={displayedScanDetail.id}
              scan={displayedScanDetail}
              wishlists={wishlists}
              onNewScan={handleNewScan}
              onRematch={handleRematch}
              onToggleFound={handleToggleFound}
              onQuickAddBottleToWishlist={handleQuickAddBottleToWishlist}
              onDeleteScan={handleDeleteScan}
            />
          )}

          {/* Loader when opening an existing scan from History */}
          {showDetailLoader && (
            <div className="flex-1 flex flex-col items-center justify-center gap-3 p-12 text-[var(--ink-secondary)]">
              <Loader2 strokeWidth={1.5} className="h-4 w-4 animate-spin text-[var(--ink-muted)]" />
              <p className="text-xs">Loading shelf analysis</p>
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
