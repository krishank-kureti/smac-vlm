from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PriorityLiteral = Literal["low", "medium", "high"]
ItemStatusLiteral = Literal["wanted", "found", "archived"]
MatchTypeLiteral = Literal["exact", "likely", "near_miss"]
ScanStatusLiteral = Literal[
    "queued",
    "preprocessing",
    "detecting",
    "refining",
    "matching",
    "completed",
    "failed",
]


# --- Health ---


class HealthOut(BaseModel):
    status: Literal["ok"] = "ok"
    provider: Literal["gemini", "clairic_yolo"] = "gemini"
    configured: bool = False
    gemini_configured: bool
    model: str
    refine_model: str
    active_jobs: int


# --- Wishlists ---


class WishlistCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)


class WishlistUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)


class WishlistOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str | None
    item_count: int = 0
    wanted_count: int = 0
    found_count: int = 0
    created_at: datetime
    updated_at: datetime


# --- Wishlist Items ---


class WishlistItemCreate(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    brand: str | None = Field(default=None, max_length=140)
    category: str | None = Field(default=None, max_length=60)
    target_price: float | None = Field(default=None, ge=0)
    priority: PriorityLiteral = "medium"
    notes: str | None = Field(default=None, max_length=1000)


class WishlistItemBulkCreate(BaseModel):
    raw_text: str | None = Field(
        default=None,
        description="Newline-separated list of bottle names.",
    )
    names: list[str] | None = Field(default=None)
    category: str | None = Field(default=None, max_length=60)
    priority: PriorityLiteral = "medium"


class WishlistItemUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=240)
    brand: str | None = Field(default=None, max_length=140)
    category: str | None = Field(default=None, max_length=60)
    target_price: float | None = Field(default=None, ge=0)
    priority: PriorityLiteral | None = None
    status: ItemStatusLiteral | None = None
    notes: str | None = Field(default=None, max_length=1000)
    wishlist_id: str | None = None


class WishlistItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    wishlist_id: str
    wishlist_name: str | None = None
    name: str
    normalized_name: str
    brand: str | None
    category: str | None
    target_price: float | None
    priority: PriorityLiteral
    status: ItemStatusLiteral
    notes: str | None
    found_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BulkAddResultOut(BaseModel):
    created: list[WishlistItemOut]
    skipped_duplicates: list[str]


# --- Scans, Detected Bottles & Matches ---


class DetectedBottleOut(BaseModel):
    id: str
    scan_id: str
    canonical_name: str
    brand: str | None
    expression: str | None
    age_or_vintage: str | None
    abv: float | None = None
    crop_index: int | None = None
    tile_index: int | None = None
    category: str | None
    raw_visible_text: str | None
    visual_cues: str | None
    confidence: float
    low_confidence: bool = False
    p_null: float | None = None
    curved_or_occluded: bool
    refined_via_crop: bool
    enrichment_status: str = "none"
    distillery: str | None = None
    region: str | None = None
    country: str | None = None
    cask_type: str | None = None
    tasting_notes: str | None = None
    avg_price_usd: float | None = None
    price_range: str | None = None
    enrichment_source: str | None = None
    enrichment_url: str | None = None
    box_2d: list[int]  # [ymin, xmin, ymax, xmax] in 0..1000
    crop_url: str | None = None


class ScanMatchOut(BaseModel):
    id: str
    scan_id: str
    detected_bottle_id: str
    wishlist_item_id: str
    wishlist_id: str
    wishlist_name: str
    wishlist_item_name: str
    wishlist_item_status: ItemStatusLiteral
    wishlist_item_priority: PriorityLiteral
    wishlist_item_target_price: float | None
    wishlist_item_notes: str | None
    match_type: MatchTypeLiteral
    confidence: float
    p_null: float | None = None
    spotted_age: float | None = None
    tile_index: int | None = None
    fuzzy_score: float
    reason: str
    variant_diff: str | None
    detected_bottle: DetectedBottleOut


class ScanSummaryOut(BaseModel):
    id: str
    wishlist_id: str | None
    wishlist_name: str | None = None
    original_filename: str
    image_url: str
    thumbnail_url: str
    image_width: int
    image_height: int
    status: ScanStatusLiteral
    progress_pct: int
    progress_message: str
    tile_count: int
    bottle_count: int
    raw_bottle_count: int = 0
    exact_match_count: int
    likely_match_count: int
    near_miss_count: int
    enrichment_status: str = "none"
    enriched_count: int = 0
    provider: str | None = None
    model_used: str | None
    processing_ms: int | None
    yolo_latency_ms: int | None = None
    clairic_latency_ms: int | None = None
    vlm_passes: int | None = None
    vlm_input_tokens: int | None = None
    vlm_image_tokens: int | None = None
    vlm_truncated: bool = False
    error_message: str | None
    created_at: datetime
    completed_at: datetime | None


class ScanDetailOut(ScanSummaryOut):
    detected_bottles: list[DetectedBottleOut] = Field(default_factory=list)
    wishlist_items: list[WishlistItemOut] = Field(default_factory=list)
    matches: list[ScanMatchOut] = Field(default_factory=list)


class ScanRematchRequest(BaseModel):
    wishlist_id: str | None = Field(
        default=None,
        description="Target wishlist ID, or null to match against all wishlists.",
    )
    include_found: bool = False
