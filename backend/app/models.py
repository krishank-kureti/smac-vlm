from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Wishlist(Base):
    __tablename__ = "wishlists"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    items: Mapped[list[WishlistItem]] = relationship(
        back_populates="wishlist",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    scans: Mapped[list[Scan]] = relationship(back_populates="wishlist")


class WishlistItem(Base):
    __tablename__ = "wishlist_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    wishlist_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("wishlists.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(240), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(240), nullable=False, index=True)
    brand: Mapped[str | None] = mapped_column(String(140), nullable=True)
    category: Mapped[str | None] = mapped_column(String(60), nullable=True)
    target_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="medium")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="wanted")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    found_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    wishlist: Mapped[Wishlist] = relationship(back_populates="items")
    matches: Mapped[list[ScanMatch]] = relationship(
        back_populates="wishlist_item",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Scan(Base):
    __tablename__ = "scans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    wishlist_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("wishlists.id", ondelete="SET NULL"), nullable=True, index=True
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    image_path: Mapped[str] = mapped_column(String(500), nullable=False)
    thumbnail_path: Mapped[str] = mapped_column(String(500), nullable=False)
    image_width: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    image_height: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued", index=True)
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress_message: Mapped[str] = mapped_column(String(255), nullable=False, default="Queued")

    tile_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bottle_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    raw_bottle_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    exact_match_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    likely_match_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    near_miss_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    enrichment_status: Mapped[str] = mapped_column(String(24), nullable=False, default="none")
    enriched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    provider: Mapped[str | None] = mapped_column(String(24), nullable=True)
    model_used: Mapped[str | None] = mapped_column(String(80), nullable=True)
    processing_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    yolo_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clairic_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vlm_passes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vlm_input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vlm_image_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vlm_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    wishlist: Mapped[Wishlist | None] = relationship(back_populates="scans")
    detected_bottles: Mapped[list[DetectedBottle]] = relationship(
        back_populates="scan",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    matches: Mapped[list[ScanMatch]] = relationship(
        back_populates="scan",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DetectedBottle(Base):
    __tablename__ = "detected_bottles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    scan_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("scans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    canonical_name: Mapped[str] = mapped_column(String(255), nullable=False)
    brand: Mapped[str | None] = mapped_column(String(140), nullable=True)
    expression: Mapped[str | None] = mapped_column(String(160), nullable=True)
    age_or_vintage: Mapped[str | None] = mapped_column(String(40), nullable=True)
    abv: Mapped[float | None] = mapped_column(Float, nullable=True)
    crop_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tile_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    category: Mapped[str | None] = mapped_column(String(60), nullable=True)
    raw_visible_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    visual_cues: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    low_confidence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    p_null: Mapped[float | None] = mapped_column(Float, nullable=True)
    curved_or_occluded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    refined_via_crop: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Background enrichment fields (SQLite catalog cache -> free whisky APIs -> Gemini fallback)
    enrichment_status: Mapped[str] = mapped_column(String(24), nullable=False, default="none")
    distillery: Mapped[str | None] = mapped_column(String(160), nullable=True)
    region: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country: Mapped[str | None] = mapped_column(String(80), nullable=True)
    cask_type: Mapped[str | None] = mapped_column(String(240), nullable=True)
    tasting_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    avg_price_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_range: Mapped[str | None] = mapped_column(String(120), nullable=True)
    enrichment_source: Mapped[str | None] = mapped_column(String(60), nullable=True)
    enrichment_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    box_ymin: Mapped[int] = mapped_column(Integer, nullable=False)
    box_xmin: Mapped[int] = mapped_column(Integer, nullable=False)
    box_ymax: Mapped[int] = mapped_column(Integer, nullable=False)
    box_xmax: Mapped[int] = mapped_column(Integer, nullable=False)
    crop_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    scan: Mapped[Scan] = relationship(back_populates="detected_bottles")
    matches: Mapped[list[ScanMatch]] = relationship(
        back_populates="detected_bottle",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ScanMatch(Base):
    __tablename__ = "scan_matches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    scan_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("scans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    detected_bottle_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("detected_bottles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    wishlist_item_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("wishlist_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    match_type: Mapped[str] = mapped_column(String(20), nullable=False)  # exact | likely | near_miss
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    p_null: Mapped[float | None] = mapped_column(Float, nullable=True)
    spotted_age: Mapped[float | None] = mapped_column(Float, nullable=True)
    tile_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fuzzy_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    variant_diff: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    scan: Mapped[Scan] = relationship(back_populates="matches")
    detected_bottle: Mapped[DetectedBottle] = relationship(back_populates="matches")
    wishlist_item: Mapped[WishlistItem] = relationship(back_populates="matches")


class BottleCatalog(Base):
    """Persistent SQLite cache of enriched whisky/spirits bottle metadata."""

    __tablename__ = "bottle_catalog"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    normalized_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    canonical_name: Mapped[str] = mapped_column(String(255), nullable=False)
    distillery: Mapped[str | None] = mapped_column(String(160), nullable=True)
    category: Mapped[str | None] = mapped_column(String(80), nullable=True)
    region: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country: Mapped[str | None] = mapped_column(String(80), nullable=True)
    age_years: Mapped[float | None] = mapped_column(Float, nullable=True)
    abv: Mapped[float | None] = mapped_column(Float, nullable=True)
    cask_type: Mapped[str | None] = mapped_column(String(240), nullable=True)
    tasting_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    avg_price_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_range: Mapped[str | None] = mapped_column(String(120), nullable=True)
    peated: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    source: Mapped[str] = mapped_column(String(60), nullable=False, default="unknown")
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
