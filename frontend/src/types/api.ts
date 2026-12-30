export type Priority = "low" | "medium" | "high";
export type ItemStatus = "wanted" | "found" | "archived";
export type MatchType = "exact" | "likely" | "near_miss";
export type ScanStatus =
  | "queued"
  | "preprocessing"
  | "detecting"
  | "refining"
  | "matching"
  | "completed"
  | "failed";

export interface HealthResponse {
  status: "ok";
  gemini_configured: boolean;
  model: string;
  refine_model: string;
  active_jobs: number;
}

export interface Wishlist {
  id: string;
  name: string;
  description: string | null;
  item_count: number;
  wanted_count: number;
  found_count: number;
  created_at: string;
  updated_at: string;
}

export interface WishlistItem {
  id: string;
  wishlist_id: string;
  wishlist_name: string | null;
  name: string;
  normalized_name: string;
  brand: string | null;
  category: string | null;
  target_price: number | null;
  priority: Priority;
  status: ItemStatus;
  notes: string | null;
  found_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface BulkAddResult {
  created: WishlistItem[];
  skipped_duplicates: string[];
}

export interface DetectedBottle {
  id: string;
  scan_id: string;
  canonical_name: string;
  brand: string | null;
  expression: string | null;
  age_or_vintage: string | null;
  category: string | null;
  raw_visible_text: string | null;
  visual_cues: string | null;
  confidence: number;
  curved_or_occluded: boolean;
  refined_via_crop: boolean;
  box_2d: [number, number, number, number]; // [ymin, xmin, ymax, xmax] 0..1000
  crop_url: string | null;
}

export interface ScanMatch {
  id: string;
  scan_id: string;
  detected_bottle_id: string;
  wishlist_item_id: string;
  wishlist_id: string;
  wishlist_name: string;
  wishlist_item_name: string;
  wishlist_item_status: ItemStatus;
  wishlist_item_priority: Priority;
  wishlist_item_target_price: number | null;
  wishlist_item_notes: string | null;
  match_type: MatchType;
  confidence: number;
  fuzzy_score: number;
  reason: string;
  variant_diff: string | null;
  detected_bottle: DetectedBottle;
}

export interface ScanSummary {
  id: string;
  wishlist_id: string | null;
  wishlist_name: string | null;
  original_filename: string;
  image_url: string;
  thumbnail_url: string;
  image_width: number;
  image_height: number;
  status: ScanStatus;
  progress_pct: number;
  progress_message: string;
  tile_count: number;
  bottle_count: number;
  exact_match_count: number;
  likely_match_count: number;
  near_miss_count: number;
  model_used: string | null;
  processing_ms: number | null;
  error_message: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface ScanDetail extends ScanSummary {
  detected_bottles: DetectedBottle[];
  matches: ScanMatch[];
}

export interface ScanProgressEvent {
  scan_id: string;
  status: ScanStatus;
  progress_pct: number;
  progress_message: string;
  tile_count: number;
  bottle_count: number;
  exact_match_count: number;
  likely_match_count: number;
  near_miss_count: number;
  error_message: string | null;
}

export const IN_FLIGHT_STATUSES: ReadonlySet<ScanStatus> = new Set([
  "queued",
  "preprocessing",
  "detecting",
  "refining",
  "matching",
]);
