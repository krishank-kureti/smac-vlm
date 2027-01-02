import { AlertTriangle, Camera, ChevronDown, ImagePlus, Loader2 } from "lucide-react";
import { type DragEvent, useRef, useState } from "react";
import type { HealthResponse, Wishlist } from "../types/api";

export interface UploadDropzoneProps {
  wishlists: Wishlist[];
  selectedWishlistId: string | null;
  onSelectWishlistId: (id: string | null) => void;
  onUploadFiles: (files: File[], wishlistId: string | null) => Promise<void>;
  uploading: boolean;
  health: HealthResponse | null;
}

const IMAGE_EXT_PATTERN = /\.(heic|heif|jpg|jpeg|png|webp)$/i;

export function UploadDropzone({
  wishlists,
  selectedWishlistId,
  onSelectWishlistId,
  onUploadFiles,
  uploading,
  health,
}: UploadDropzoneProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const cameraInputRef = useRef<HTMLInputElement>(null);
  const dragDepthRef = useRef(0);
  const [isDragging, setIsDragging] = useState(false);

  const handleFiles = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0 || uploading) return;
    const files = Array.from(fileList).filter(
      (file) => file.type.startsWith("image/") || IMAGE_EXT_PATTERN.test(file.name)
    );
    if (files.length === 0) return;

    await onUploadFiles(files, selectedWishlistId);

    if (fileInputRef.current) fileInputRef.current.value = "";
    if (cameraInputRef.current) cameraInputRef.current.value = "";
  };

  const handleDragEnter = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    dragDepthRef.current += 1;
    if (!isDragging) setIsDragging(true);
  };

  const handleDragOver = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  };

  const handleDragLeave = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
    if (dragDepthRef.current === 0) {
      setIsDragging(false);
    }
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    dragDepthRef.current = 0;
    setIsDragging(false);
    void handleFiles(e.dataTransfer.files);
  };

  const tickColor = isDragging
    ? "border-[var(--accent-brass)]"
    : "border-[var(--ink-muted)]/45 group-hover:border-[var(--ink-secondary)]";

  return (
    <section className="min-h-[calc(100dvh-56px)] flex items-center bg-[var(--bg-canvas)] px-4 sm:px-8 py-10 lg:py-12">
      <div className="mx-auto w-full max-w-[1320px] grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)] items-center gap-10 lg:gap-16 animate-cellar-reveal">
        {/* Left: Copy + Viewfinder Dropzone */}
        <div className="flex flex-col items-start text-left">
          {health && !health.configured && (
            <div
              role="status"
              className="mb-6 w-full flex items-start gap-3 rounded-xl border border-[var(--match-likely-border)] bg-[var(--match-likely-bg)] p-4 text-left text-xs text-[var(--ink-primary)]"
            >
              <AlertTriangle
                strokeWidth={1.5}
                className="mt-0.5 h-4 w-4 shrink-0 text-[var(--match-likely)]"
              />
              <div className="space-y-1 leading-relaxed">
                <p className="font-medium text-[var(--ink-primary)]">
                  {health.provider === "clairic_yolo"
                    ? "Cloudflare scanner credentials are not set"
                    : "Gemini API key is not set"}
                </p>
                <p className="text-[var(--ink-secondary)]">
                  {health.provider === "clairic_yolo" ? (
                    <>
                      Add{" "}
                      <span className="font-mono text-[var(--ink-primary)]">
                        CLOUDFLARE_ACCOUNT_ID
                      </span>{" "}
                      and{" "}
                      <span className="font-mono text-[var(--ink-primary)]">
                        CLOUDFLARE_API_TOKEN
                      </span>{" "}
                      to <span className="font-mono text-[var(--ink-primary)]">backend/.env</span>{" "}
                      and restart the server
                    </>
                  ) : (
                    <>
                      Add{" "}
                      <span className="font-mono text-[var(--ink-primary)]">GEMINI_API_KEY</span> to{" "}
                      <span className="font-mono text-[var(--ink-primary)]">backend/.env</span> and
                      restart the server
                    </>
                  )}
                </p>
              </div>
            </div>
          )}

          <h1 className="text-4xl sm:text-5xl font-medium tracking-[-0.025em] leading-[1.06] text-[var(--ink-primary)]">
            Read every bottle on a crowded shelf
          </h1>

          <p className="mt-4 max-w-[32rem] text-base text-[var(--ink-secondary)] leading-relaxed">
            Photograph a bar back or duty-free display to extract curved labels, rupee prices, and
            wishlist matches
          </p>

          {/* Interactive viewfinder drop frame */}
          <div
            onDragEnter={handleDragEnter}
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={handleDrop}
            onClick={() => {
              if (!uploading) fileInputRef.current?.click();
            }}
            className={`group relative mt-8 w-full rounded-2xl border bg-[var(--bg-surface)] p-6 transition-colors duration-150 ease-unslop ${
              uploading ? "cursor-wait" : "cursor-pointer"
            } ${
              isDragging
                ? "border-[var(--accent-brass)] bg-[var(--bg-elevated)]"
                : "border-[var(--border-hairline)] hover:border-[var(--border-strong)]"
            }`}
          >
            {/* Signature static 4-corner 1.5px optical rangefinder ticks */}
            <span
              aria-hidden="true"
              className={`pointer-events-none absolute top-3 left-3 h-3 w-3 border-t-[1.5px] border-l-[1.5px] transition-colors duration-150 ease-unslop ${tickColor}`}
            />
            <span
              aria-hidden="true"
              className={`pointer-events-none absolute top-3 right-3 h-3 w-3 border-t-[1.5px] border-r-[1.5px] transition-colors duration-150 ease-unslop ${tickColor}`}
            />
            <span
              aria-hidden="true"
              className={`pointer-events-none absolute bottom-3 left-3 h-3 w-3 border-b-[1.5px] border-l-[1.5px] transition-colors duration-150 ease-unslop ${tickColor}`}
            />
            <span
              aria-hidden="true"
              className={`pointer-events-none absolute bottom-3 right-3 h-3 w-3 border-b-[1.5px] border-r-[1.5px] transition-colors duration-150 ease-unslop ${tickColor}`}
            />

            <div className="space-y-5">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    disabled={uploading}
                    onClick={(e) => {
                      e.stopPropagation();
                      fileInputRef.current?.click();
                    }}
                    className="inline-flex h-11 items-center justify-center gap-2 rounded-lg bg-[var(--btn-primary-bg)] px-5 text-sm font-medium text-[var(--btn-primary-fg)] shadow-[var(--highlight-top)] transition-[background-color,transform,opacity] duration-150 ease-unslop hover:bg-[var(--btn-primary-hover)] active:scale-[0.98] disabled:opacity-50 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
                  >
                    {uploading ? (
                      <Loader2 strokeWidth={1.5} className="h-4 w-4 animate-spin" />
                    ) : (
                      <ImagePlus strokeWidth={1.5} className="h-4 w-4" />
                    )}
                    <span>{uploading ? "Uploading photo" : "Select shelf photo"}</span>
                  </button>

                  <button
                    type="button"
                    disabled={uploading}
                    onClick={(e) => {
                      e.stopPropagation();
                      cameraInputRef.current?.click();
                    }}
                    className="sm:hidden inline-flex h-11 items-center justify-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-4 text-sm font-medium text-[var(--ink-primary)] transition-[background-color,border-color,transform] duration-150 ease-unslop hover:border-[var(--border-strong)] active:scale-[0.98] disabled:opacity-50 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)]"
                  >
                    <Camera strokeWidth={1.5} className="h-4 w-4 text-[var(--ink-secondary)]" />
                    <span>Take photo</span>
                  </button>
                </div>

                <p
                  className={`text-xs transition-colors duration-150 ease-unslop ${
                    isDragging ? "font-medium text-[var(--accent-brass)]" : "text-[var(--ink-muted)]"
                  }`}
                >
                  {isDragging ? "Release to scan shelf" : "Drop JPEG, PNG, WebP, or HEIC"}
                </p>
              </div>

              {/* Integrated wishlist scope row */}
              <div
                onClick={(e) => e.stopPropagation()}
                className="flex items-center justify-between gap-3 border-t border-[var(--border-hairline)] pt-4"
              >
                <span className="text-xs text-[var(--ink-muted)] select-none">Match against</span>
                <div className="relative inline-flex items-center">
                  <select
                    value={selectedWishlistId ?? ""}
                    onChange={(e) => onSelectWishlistId(e.target.value || null)}
                    disabled={uploading}
                    aria-label="Match against wishlist"
                    className="h-8 appearance-none rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-elevated)] pl-3 pr-8 text-xs font-medium text-[var(--ink-primary)] transition-colors duration-150 ease-unslop hover:border-[var(--border-strong)] focus:border-[var(--border-strong)] focus:outline-none cursor-pointer disabled:opacity-50"
                  >
                    <option value="" className="bg-[var(--bg-surface)] text-[var(--ink-primary)]">
                      All wishlists
                    </option>
                    {wishlists.map((wl) => (
                      <option
                        key={wl.id}
                        value={wl.id}
                        className="bg-[var(--bg-surface)] text-[var(--ink-primary)]"
                      >
                        {wl.name} ({wl.wanted_count})
                      </option>
                    ))}
                  </select>
                  <ChevronDown
                    aria-hidden="true"
                    strokeWidth={1.5}
                    className="pointer-events-none absolute right-2 h-4 w-4 text-[var(--ink-muted)]"
                  />
                </div>
              </div>
            </div>

            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept="image/*,.heic,.heif"
              className="hidden"
              onChange={(e) => void handleFiles(e.target.files)}
            />
            <input
              ref={cameraInputRef}
              type="file"
              accept="image/*"
              capture="environment"
              className="hidden"
              onChange={(e) => void handleFiles(e.target.files)}
            />
          </div>
        </div>

        {/* Right: Coded Optical Shelf-Readout Specimen (Visual Moment) */}
        <div
          aria-label="Example shelf inspection readout"
          className="w-full rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] overflow-hidden select-none"
        >
          {/* Specimen header */}
          <div className="flex h-10 items-center justify-between gap-3 border-b border-[var(--border-hairline)] bg-[var(--bg-deep)] px-4">
            <span className="font-mono text-xs text-[var(--ink-secondary)] truncate">
              duty_free_islay_row.jpg
            </span>
            <span className="font-mono text-xs text-[var(--ink-muted)] shrink-0">
              4 bottles · 2 matches
            </span>
          </div>

          {/* Backlit shelf optical stage */}
          <div className="relative bg-[#111113] px-6 pt-8 pb-5 border-b border-[var(--border-hairline)]">
            <div className="mx-auto max-w-[440px] grid grid-cols-4 items-end gap-4 border-b border-white/12 pb-3">
              {/* Bottle 1: Unmatched, dimmed by spotlight */}
              <div className="flex flex-col items-center opacity-40">
                <div className="h-4 w-3 rounded-t-[2px] bg-[#2a312c]" />
                <div className="h-5 w-4 bg-[#232924]" />
                <div className="relative flex h-28 w-14 flex-col items-center justify-center rounded-t-lg rounded-b-[4px] border border-white/10 bg-[#1a221c]">
                  <div className="w-10 rounded-[2px] bg-[#d8d3c8] px-1.5 py-2 text-center">
                    <div className="mx-auto h-1 w-6 bg-[#1a221c]/70" />
                    <div className="mx-auto mt-1 h-1.5 w-4 bg-[#1a221c]" />
                  </div>
                </div>
              </div>

              {/* Bottle 2: Spotlighted Exact Match #1 (Lagavulin 16) */}
              <div className="relative flex flex-col items-center p-1.5 -m-1.5 rounded-[4px] border border-[#4cc38a] bg-[#4cc38a]/8">
                {/* Signature 4-corner reticles */}
                <span className="absolute -top-[2px] -left-[2px] h-2 w-2 border-t-[1.5px] border-l-[1.5px] border-[#4cc38a]" />
                <span className="absolute -top-[2px] -right-[2px] h-2 w-2 border-t-[1.5px] border-r-[1.5px] border-[#4cc38a]" />
                <span className="absolute -bottom-[2px] -left-[2px] h-2 w-2 border-b-[1.5px] border-l-[1.5px] border-[#4cc38a]" />
                <span className="absolute -bottom-[2px] -right-[2px] h-2 w-2 border-b-[1.5px] border-r-[1.5px] border-[#4cc38a]" />

                <span className="absolute -top-3 left-1 rounded-[4px] bg-[#4cc38a] px-1.5 py-0.5 font-mono text-[11px] font-medium leading-none text-[#0f0f10]">
                  1
                </span>

                <div className="h-5 w-3.5 rounded-t-[2px] bg-[#3a2e1e] border-x border-t border-white/15" />
                <div className="h-6 w-5 bg-[#292015]" />
                <div
                  className="relative flex h-32 w-16 flex-col items-center justify-center rounded-t-xl rounded-b-[4px] border border-white/20"
                  style={{
                    background:
                      "linear-gradient(180deg, #2d1d0e 0%, #6e4119 48%, #47280d 100%)",
                  }}
                >
                  <div className="w-12 rounded-[2px] bg-[#ebe4d4] px-1.5 py-2.5 text-center shadow-xs">
                    <div className="font-mono text-[11px] font-medium leading-none text-[#1c1915]">
                      16
                    </div>
                    <div className="mx-auto mt-1.5 h-[1.5px] w-8 bg-[#1c1915]/75" />
                    <div className="mx-auto mt-1 h-[1px] w-6 bg-[#8c5e1a]" />
                  </div>
                </div>
              </div>

              {/* Bottle 3: Dashed Near-Miss #2 (Redbreast 12 vs 15) */}
              <div className="relative flex flex-col items-center p-1.5 -m-1.5 rounded-[4px] border border-dashed border-[#e07a47] bg-[#e07a47]/8">
                <span className="absolute -top-3 left-1 rounded-[4px] bg-[#e07a47] px-1.5 py-0.5 font-mono text-[11px] font-medium leading-none text-[#0f0f10]">
                  2
                </span>

                <div className="h-4 w-3.5 rounded-t-[2px] bg-[#6e2420]" />
                <div className="h-5 w-5 bg-[#3b2316]" />
                <div
                  className="relative flex h-28 w-16 flex-col items-center justify-center rounded-t-2xl rounded-b-[4px] border border-white/15"
                  style={{
                    background:
                      "linear-gradient(180deg, #3a2212 0%, #854d21 52%, #4e2b11 100%)",
                  }}
                >
                  <div className="w-12 rounded-[2px] bg-[#ede7da] px-1.5 py-2 text-center">
                    <div className="font-mono text-[11px] font-medium leading-none text-[#7c241e]">
                      12
                    </div>
                    <div className="mx-auto mt-1 h-[1.5px] w-7 bg-[#1c1915]/70" />
                  </div>
                </div>
              </div>

              {/* Bottle 4: Unmatched, dimmed by spotlight */}
              <div className="flex flex-col items-center opacity-40">
                <div className="h-4 w-3 rounded-t-[2px] bg-[#1e2730]" />
                <div className="h-6 w-4 bg-[#242c33]" />
                <div className="relative flex h-28 w-14 flex-col items-center justify-center rounded-t-lg rounded-b-[4px] border border-white/10 bg-[#2a2117]">
                  <div className="w-10 rounded-[2px] bg-[#dedad0] px-1.5 py-2 text-center">
                    <div className="mx-auto h-1 w-6 bg-[#1e2730]/75" />
                    <div className="mx-auto mt-1 h-1.5 w-4 bg-[#1e2730]" />
                  </div>
                </div>
              </div>
            </div>

            <div className="mt-3 flex items-center justify-between font-mono text-xs text-[#85858b]">
              <span>Curved-crop OCR</span>
              <span>INR duty-free estimate</span>
            </div>
          </div>

          {/* Specimen extracted bottle ledger */}
          <div className="divide-y divide-[var(--border-hairline)] bg-[var(--bg-surface)]">
            <div className="flex items-start justify-between gap-4 p-4">
              <div className="min-w-0 space-y-1">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="inline-flex items-center gap-1 rounded-[6px] border border-[var(--match-exact-border)] bg-[var(--match-exact-bg)] px-2 py-0.5 font-mono text-xs font-medium text-[var(--match-exact)]">
                    #1 Exact
                  </span>
                  <span className="text-sm font-medium text-[var(--ink-primary)]">
                    Lagavulin 16 Year Old
                  </span>
                </div>
                <p className="text-xs text-[var(--ink-muted)]">
                  Islay, Scotland · Ex-bourbon &amp; Oloroso sherry casks
                </p>
              </div>
              <div className="text-right shrink-0 space-y-0.5">
                <p className="font-mono text-sm font-medium text-[var(--accent-brass)]">₹8,400</p>
                <p className="font-mono text-xs text-[var(--ink-secondary)]">43.0% ABV</p>
              </div>
            </div>

            <div className="flex items-start justify-between gap-4 p-4">
              <div className="min-w-0 space-y-1">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="inline-flex items-center gap-1 rounded-[6px] border border-dashed border-[var(--match-near-border)] bg-[var(--match-near-bg)] px-2 py-0.5 font-mono text-xs font-medium text-[var(--match-near)]">
                    #2 Near miss
                  </span>
                  <span className="text-sm font-medium text-[var(--ink-primary)]">
                    Redbreast 12 Year Old
                  </span>
                </div>
                <p className="text-xs text-[var(--match-near)]">
                  Age: 12 yr on shelf vs 15 yr on wishlist
                </p>
              </div>
              <div className="text-right shrink-0 space-y-0.5">
                <p className="font-mono text-sm font-medium text-[var(--ink-secondary)]">₹6,200</p>
                <p className="font-mono text-xs text-[var(--ink-muted)]">40.0% ABV</p>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
