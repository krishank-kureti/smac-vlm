from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from typing import Literal

from PIL import Image
from rapidfuzz import fuzz
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import DetectedBottle, Scan, ScanMatch, WishlistItem
from app.services.image_ops import (
    ProjectedDetection,
    clamp_box,
    deduplicate_detections,
    enhance_crop_clahe_for_clairic,
    enhance_curved_label_crop,
    extract_bottle_crop,
    extract_yolo_bottle_crop,
    generate_shelf_tiles,
    image_to_jpeg_bytes,
    is_clipped_at_internal_edge,
    project_box_to_full_image,
)
from app.services.bottle_enrichment import BottleEnrichmentService
from app.services.matcher import (
    core_matching_text,
    detect_variant_difference,
    extract_bottle_attributes,
    generate_candidate_pairs,
    match_bottles_to_wishlist,
    normalize_bottle_name,
)
from app.services.vlm_client import (
    BottleCropInput,
    ClairicCropAnalysis,
    ClairicCropNameRead,
    ClairicVLMClient,
    GeminiVLMClient,
    VLMClient,
)
from app.services.yolo_detector import BottleDetector, YoloBottleBox, YoloBottleDetector

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ScanProgressEvent:
    scan_id: str
    status: str
    progress_pct: int
    progress_message: str
    tile_count: int = 0
    bottle_count: int = 0
    exact_match_count: int = 0
    likely_match_count: int = 0
    near_miss_count: int = 0
    enrichment_status: str = "none"
    enriched_count: int = 0
    error_message: str | None = None
    preview_boxes: list[list[int]] | None = None

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "scan_id": self.scan_id,
            "status": self.status,
            "progress_pct": self.progress_pct,
            "progress_message": self.progress_message,
            "tile_count": self.tile_count,
            "bottle_count": self.bottle_count,
            "exact_match_count": self.exact_match_count,
            "likely_match_count": self.likely_match_count,
            "near_miss_count": self.near_miss_count,
            "enrichment_status": self.enrichment_status,
            "enriched_count": self.enriched_count,
            "error_message": self.error_message,
        }
        if self.preview_boxes is not None:
            data["preview_boxes"] = self.preview_boxes
        return data


class ScanEventHub:
    """In-memory pub/sub for live SSE progress notifications."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, object]]]] = defaultdict(set)

    def subscribe(self, scan_id: str) -> asyncio.Queue[dict[str, object]]:
        q: asyncio.Queue[dict[str, object]] = asyncio.Queue(maxsize=64)
        self._subscribers[scan_id].add(q)
        return q

    def unsubscribe(self, scan_id: str, q: asyncio.Queue[dict[str, object]]) -> None:
        subs = self._subscribers.get(scan_id)
        if subs:
            subs.discard(q)
            if not subs:
                self._subscribers.pop(scan_id, None)

    def publish(self, event: ScanProgressEvent) -> None:
        payload = event.to_dict()
        for q in list(self._subscribers.get(event.scan_id, ())):
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except asyncio.QueueEmpty:
                    pass


class ScanWorker:
    """Asynchronous background worker running the 3-stage curved-shelf VLM pipeline."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        upload_dir: Path,
        vlm_client: VLMClient | None = None,
        clairic_client: ClairicVLMClient | None = None,
        bottle_detector: BottleDetector | None = None,
        enrichment_service: BottleEnrichmentService | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.upload_dir = upload_dir
        self._injected_vlm = vlm_client
        self._injected_clairic = clairic_client
        self._injected_detector = bottle_detector
        self._injected_enrichment = enrichment_service
        self._yolo_detector: YoloBottleDetector | None = None
        self._enrichment_service: BottleEnrichmentService | None = None
        self.event_hub = ScanEventHub()
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._tasks: list[asyncio.Task[None]] = []
        self._enrichment_tasks: set[asyncio.Task[None]] = set()
        self._active_scan_ids: set[str] = set()

    @property
    def active_count(self) -> int:
        return len(self._active_scan_ids) + self._queue.qsize()

    @property
    def active_provider(self) -> Literal["gemini", "clairic_yolo"]:
        if self._injected_clairic is not None or self._injected_detector is not None:
            return "clairic_yolo"
        if self._injected_vlm is not None:
            return "gemini"
        return self.settings.vlm_provider

    def get_vlm_client(self) -> VLMClient | None:
        if self._injected_vlm is not None:
            return self._injected_vlm
        if not self.settings.is_gemini_configured:
            return None
        return GeminiVLMClient(
            api_key=self.settings.gemini_api_key.strip(),
            model=self.settings.gemini_model,
            refine_model=self.settings.effective_refine_model,
            fallback_models=self.settings.fallback_model_list,
            concurrency=self.settings.vlm_concurrency,
            timeout_seconds=self.settings.vlm_timeout_seconds,
        )

    def get_clairic_client(self) -> ClairicVLMClient | None:
        if self._injected_clairic is not None:
            return self._injected_clairic
        if not self.settings.is_clairic_configured:
            return None
        return ClairicVLMClient(
            account_id=self.settings.cloudflare_account_id.strip(),
            api_token=self.settings.cloudflare_api_token.strip(),
            model=self.settings.clairic_model,
            timeout_seconds=self.settings.clairic_timeout_seconds,
            crop_batch_size=self.settings.clairic_crop_batch_size,
        )

    def get_bottle_detector(self) -> BottleDetector:
        if self._injected_detector is not None:
            return self._injected_detector
        if self._yolo_detector is None:
            self._yolo_detector = YoloBottleDetector(
                weights_path=self.settings.resolved_yolo_weights_path,
                imgsz=self.settings.yolo_imgsz,
                conf=self.settings.yolo_conf,
                device=self.settings.yolo_device,
            )
        return self._yolo_detector

    def get_enrichment_service(self) -> BottleEnrichmentService:
        if self._injected_enrichment is not None:
            return self._injected_enrichment
        if self._enrichment_service is None:
            self._enrichment_service = BottleEnrichmentService(settings=self.settings)
        return self._enrichment_service

    async def start(self) -> None:
        await self._recover_interrupted_scans()
        worker_count = max(1, self.settings.scan_worker_concurrency)
        self._tasks = [
            asyncio.create_task(self._worker_loop(i), name=f"smac-scan-worker-{i}")
            for i in range(worker_count)
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in list(self._enrichment_tasks):
            task.cancel()
        all_tasks = [*self._tasks, *self._enrichment_tasks]
        if all_tasks:
            await asyncio.gather(*all_tasks, return_exceptions=True)
        self._tasks.clear()
        self._enrichment_tasks.clear()

    def enqueue(self, scan_id: str) -> None:
        self._queue.put_nowait(scan_id)

    async def _recover_interrupted_scans(self) -> None:
        in_flight = ("queued", "preprocessing", "detecting", "refining", "matching")
        async with self.session_factory() as session:
            result = await session.scalars(select(Scan).where(Scan.status.in_(in_flight)))
            stale = list(result)
            dirty = False
            if stale:
                for scan in stale:
                    scan.status = "failed"
                    scan.progress_message = "Interrupted by server restart"
                    scan.error_message = "Scan was interrupted when the backend stopped. Click Retry to run again."
                dirty = True

            stale_enrich = list(
                await session.scalars(
                    select(Scan).where(Scan.enrichment_status == "enriching")
                )
            )
            if stale_enrich:
                for scan in stale_enrich:
                    scan.enrichment_status = "partial"
                dirty = True

            if dirty:
                await session.commit()

    async def _worker_loop(self, worker_idx: int) -> None:
        while True:
            scan_id = await self._queue.get()
            self._active_scan_ids.add(scan_id)
            try:
                await self.process_scan(scan_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Unhandled error in worker %d for scan %s", worker_idx, scan_id)
                await self._mark_failed(scan_id, str(exc))
            finally:
                self._active_scan_ids.discard(scan_id)
                self._queue.task_done()

    async def _update_progress(
        self,
        scan_id: str,
        *,
        status: str,
        progress_pct: int,
        message: str,
        tile_count: int | None = None,
        bottle_count: int | None = None,
        preview_boxes: list[list[int]] | None = None,
    ) -> None:
        async with self.session_factory() as session:
            scan = await session.get(Scan, scan_id)
            if scan is None:
                return
            scan.status = status
            scan.progress_pct = progress_pct
            scan.progress_message = message
            if tile_count is not None:
                scan.tile_count = tile_count
            if bottle_count is not None:
                scan.bottle_count = bottle_count
            await session.commit()

            self.event_hub.publish(
                ScanProgressEvent(
                    scan_id=scan_id,
                    status=scan.status,
                    progress_pct=scan.progress_pct,
                    progress_message=scan.progress_message,
                    tile_count=scan.tile_count,
                    bottle_count=scan.bottle_count,
                    exact_match_count=scan.exact_match_count,
                    likely_match_count=scan.likely_match_count,
                    near_miss_count=scan.near_miss_count,
                    preview_boxes=preview_boxes,
                )
            )

    async def _mark_failed(self, scan_id: str, error_message: str) -> None:
        async with self.session_factory() as session:
            scan = await session.get(Scan, scan_id)
            if scan is None:
                return
            scan.status = "failed"
            scan.progress_message = "Scan failed"
            scan.error_message = error_message[:1500]
            scan.completed_at = datetime.now(timezone.utc)
            await session.commit()
            self.event_hub.publish(
                ScanProgressEvent(
                    scan_id=scan_id,
                    status="failed",
                    progress_pct=scan.progress_pct,
                    progress_message=scan.progress_message,
                    error_message=scan.error_message,
                )
            )

    async def _load_target_wishlist_items(
        self,
        session: AsyncSession,
        wishlist_id: str | None,
        include_found: bool = True,
    ) -> list[WishlistItem]:
        stmt = select(WishlistItem).where(WishlistItem.status != "archived")
        if not include_found:
            stmt = stmt.where(WishlistItem.status == "wanted")
        if wishlist_id is not None:
            stmt = stmt.where(WishlistItem.wishlist_id == wishlist_id)
        return list(await session.scalars(stmt))

    async def process_scan(self, scan_id: str) -> None:
        started = time.perf_counter()
        if self.active_provider == "clairic_yolo":
            await self._process_scan_clairic_yolo(scan_id, started)
            return

        vlm = self.get_vlm_client()
        if vlm is None:
            await self._mark_failed(
                scan_id,
                "GEMINI_API_KEY is not configured in backend/.env. Add your key and restart the backend, then retry.",
            )
            return

        async with self.session_factory() as session:
            scan = await session.get(Scan, scan_id)
            if scan is None:
                return
            image_abs = self.upload_dir / scan.image_path
            wishlist_id = scan.wishlist_id
            wishlist_items = await self._load_target_wishlist_items(session, wishlist_id)

        if not image_abs.exists():
            await self._mark_failed(scan_id, "Uploaded image file could not be found on disk.")
            return

        # --- Stage 0: Load & Tile ---
        await self._update_progress(
            scan_id,
            status="preprocessing",
            progress_pct=8,
            message="Preparing shelf tiles for curved-label reading…",
        )

        img = await asyncio.to_thread(lambda: Image.open(image_abs).convert("RGB"))
        tiles = await asyncio.to_thread(
            generate_shelf_tiles,
            img,
            self.settings.max_tiles,
            self.settings.tile_overlap,
        )

        await self._update_progress(
            scan_id,
            status="detecting",
            progress_pct=18,
            message=f"Scanning {len(tiles)} high-resolution shelf {'tile' if len(tiles) == 1 else 'tiles'}…",
            tile_count=len(tiles),
        )

        # --- Stage 1: Blind Concurrent Tiled Extraction ---
        completed_tiles = 0

        async def _detect_tile(tile):
            nonlocal completed_tiles
            raw_list = await vlm.detect_bottles_in_tile(tile.jpeg_bytes, tile.index, tile.total)
            projected: list[ProjectedDetection] = []
            for raw in raw_list:
                local_box = clamp_box(raw.box_2d)
                full_box = project_box_to_full_image(local_box, tile)
                projected.append(
                    ProjectedDetection(
                        canonical_name=raw.canonical_name.strip() or "Unknown Bottle",
                        brand=raw.brand.strip() if raw.brand else None,
                        expression=raw.expression.strip() if raw.expression else None,
                        age_or_vintage=raw.age_or_vintage.strip() if raw.age_or_vintage else None,
                        category=raw.category.strip().lower() if raw.category else None,
                        raw_visible_text=raw.raw_visible_text.strip() if raw.raw_visible_text else None,
                        visual_cues=raw.visual_cues.strip() if raw.visual_cues else None,
                        confidence=round(max(0.0, min(1.0, raw.confidence)), 2),
                        curved_or_occluded=bool(raw.curved_or_occluded),
                        box_2d=full_box,
                        clipped_at_tile_edge=is_clipped_at_internal_edge(local_box, tile),
                    )
                )
            completed_tiles += 1
            pct = 18 + int((completed_tiles / max(1, len(tiles))) * 37)
            await self._update_progress(
                scan_id,
                status="detecting",
                progress_pct=pct,
                message=f"Analyzed {completed_tiles}/{len(tiles)} shelf {'tile' if len(tiles) == 1 else 'tiles'}…",
                tile_count=len(tiles),
            )
            return projected

        tile_results = await asyncio.gather(
            *(_detect_tile(t) for t in tiles),
            return_exceptions=True,
        )
        succeeded_groups: list[list[ProjectedDetection]] = []
        tile_errors: list[BaseException] = []
        for idx, res in enumerate(tile_results):
            if isinstance(res, BaseException):
                logger.warning("Tile %d/%d failed for scan %s: %s", idx + 1, len(tiles), scan_id, res)
                tile_errors.append(res)
            else:
                succeeded_groups.append(res)

        if not succeeded_groups and tile_errors:
            raise tile_errors[0]

        all_projected = [det for group in succeeded_groups for det in group]
        merged = deduplicate_detections(all_projected)

        # Assign stable bottle IDs and save high-resolution crops for UI inspection & Stage 2
        crops_dir = self.upload_dir / scan_id / "crops"
        crops_dir.mkdir(parents=True, exist_ok=True)

        bottle_ids = [str(uuid.uuid4()) for _ in merged]
        crop_rel_paths: list[str] = []
        crop_images: list[Image.Image] = []

        def _create_crops() -> tuple[list[str], list[Image.Image]]:
            rels: list[str] = []
            imgs: list[Image.Image] = []
            for b_id, det in zip(bottle_ids, merged):
                crop = extract_bottle_crop(img, det.box_2d)
                rel = f"{scan_id}/crops/{b_id}.jpg"
                crop.save(self.upload_dir / rel, format="JPEG", quality=88, optimize=True)
                rels.append(rel)
                imgs.append(crop)
            return rels, imgs

        crop_rel_paths, crop_images = await asyncio.to_thread(_create_crops)

        # --- Stage 2: Targeted High-Res Curved-Label Crop Refinement ---
        refine_indices = self._select_bottles_for_refinement(
            bottle_ids, merged, wishlist_items, self.settings.max_refinement_crops
        )

        if refine_indices:
            await self._update_progress(
                scan_id,
                status="refining",
                progress_pct=60,
                message=f"Zooming into {len(refine_indices)} curved or ambiguous {'bottle' if len(refine_indices) == 1 else 'bottles'}…",
                bottle_count=len(merged),
            )

            refined_done = 0

            async def _refine_one(idx: int) -> None:
                nonlocal refined_done
                det = merged[idx]
                crop_img = crop_images[idx]

                def _prep_pair() -> tuple[bytes, bytes]:
                    orig_b = image_to_jpeg_bytes(crop_img, quality=92)
                    enh_img = enhance_curved_label_crop(crop_img)
                    enh_b = image_to_jpeg_bytes(enh_img, quality=92)
                    return orig_b, enh_b

                orig_bytes, enh_bytes = await asyncio.to_thread(_prep_pair)
                try:
                    refined = await vlm.refine_curved_bottle(
                        original_crop_jpeg=orig_bytes,
                        enhanced_crop_jpeg=enh_bytes,
                        initial_name=det.canonical_name,
                        initial_visible_text=det.raw_visible_text,
                    )
                    if refined.canonical_name.strip():
                        det.canonical_name = refined.canonical_name.strip()
                    if refined.brand:
                        det.brand = refined.brand.strip()
                    if refined.expression:
                        det.expression = refined.expression.strip()
                    if refined.age_or_vintage:
                        det.age_or_vintage = refined.age_or_vintage.strip()
                    if refined.category:
                        det.category = refined.category.strip().lower()
                    if refined.raw_visible_text:
                        det.raw_visible_text = refined.raw_visible_text.strip()
                    if refined.visual_cues:
                        det.visual_cues = refined.visual_cues.strip()
                    det.confidence = round(max(0.0, min(1.0, refined.confidence)), 2)
                    det.refined_via_crop = True
                except Exception as exc:
                    logger.warning("Crop refinement failed for bottle %s: %s", bottle_ids[idx], exc)
                finally:
                    refined_done += 1
                    pct = 60 + int((refined_done / len(refine_indices)) * 20)
                    await self._update_progress(
                        scan_id,
                        status="refining",
                        progress_pct=pct,
                        message=f"Refined {refined_done}/{len(refine_indices)} curved labels…",
                        bottle_count=len(merged),
                    )

            await asyncio.gather(*(_refine_one(i) for i in refine_indices))

        # Persist detected bottles before Stage 3
        db_bottles = [
            DetectedBottle(
                id=b_id,
                scan_id=scan_id,
                canonical_name=det.canonical_name,
                brand=det.brand,
                expression=det.expression,
                age_or_vintage=det.age_or_vintage,
                category=det.category,
                raw_visible_text=det.raw_visible_text,
                visual_cues=det.visual_cues,
                confidence=det.confidence,
                curved_or_occluded=det.curved_or_occluded,
                refined_via_crop=det.refined_via_crop,
                box_ymin=det.box_2d[0],
                box_xmin=det.box_2d[1],
                box_ymax=det.box_2d[2],
                box_xmax=det.box_2d[3],
                crop_path=crop_rel,
            )
            for b_id, det, crop_rel in zip(bottle_ids, merged, crop_rel_paths)
        ]

        # --- Stage 3: Hybrid Wishlist Matching ---
        await self._update_progress(
            scan_id,
            status="matching",
            progress_pct=84,
            message=f"Matching {len(db_bottles)} detected bottles against wishlist…",
            bottle_count=len(db_bottles),
        )

        # Reload wishlist items freshly in case user added items while tiles were scanning!
        async with self.session_factory() as session:
            fresh_wishlist_items = await self._load_target_wishlist_items(session, wishlist_id)

        matches = await match_bottles_to_wishlist(db_bottles, fresh_wishlist_items, vlm_client=vlm)

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        exact_cnt = sum(1 for m in matches if m.match_type == "exact")
        likely_cnt = sum(1 for m in matches if m.match_type == "likely")
        near_cnt = sum(1 for m in matches if m.match_type == "near_miss")

        async with self.session_factory() as session:
            scan = await session.get(Scan, scan_id)
            if scan is None:
                return

            # Clear previous detections/matches if this was a retry
            await session.execute(delete(ScanMatch).where(ScanMatch.scan_id == scan_id))
            await session.execute(delete(DetectedBottle).where(DetectedBottle.scan_id == scan_id))

            session.add_all(db_bottles)
            session.add_all(
                [
                    ScanMatch(
                        scan_id=scan_id,
                        detected_bottle_id=m.detected_bottle_id,
                        wishlist_item_id=m.wishlist_item_id,
                        match_type=m.match_type,
                        confidence=m.confidence,
                        fuzzy_score=m.fuzzy_score,
                        reason=m.reason,
                        variant_diff=m.variant_diff,
                    )
                    for m in matches
                ]
            )

            scan.status = "completed"
            scan.progress_pct = 100
            scan.progress_message = (
                f"Found {exact_cnt + likely_cnt} matches and {near_cnt} near misses across {len(db_bottles)} bottles"
            )
            scan.tile_count = len(tiles)
            scan.bottle_count = len(db_bottles)
            scan.exact_match_count = exact_cnt
            scan.likely_match_count = likely_cnt
            scan.near_miss_count = near_cnt
            scan.provider = "gemini"
            scan.model_used = vlm.model_name
            scan.processing_ms = elapsed_ms
            scan.yolo_latency_ms = None
            scan.clairic_latency_ms = None
            scan.vlm_passes = None
            scan.vlm_input_tokens = None
            scan.vlm_image_tokens = None
            scan.vlm_truncated = False
            scan.error_message = None
            scan.completed_at = datetime.now(timezone.utc)
            await session.commit()

            self.event_hub.publish(
                ScanProgressEvent(
                    scan_id=scan_id,
                    status="completed",
                    progress_pct=100,
                    progress_message=scan.progress_message,
                    tile_count=scan.tile_count,
                    bottle_count=scan.bottle_count,
                    exact_match_count=exact_cnt,
                    likely_match_count=likely_cnt,
                    near_miss_count=near_cnt,
                )
            )

    @staticmethod
    def _format_clairic_age(age: float | None) -> str | None:
        if age is None or age <= 0:
            return None
        return str(int(age)) if float(age).is_integer() else f"{age:g}"

    @staticmethod
    def _extract_brand_prefix(name: str) -> str | None:
        tokens = [t for t in name.strip().split() if t]
        if not tokens:
            return None
        if tokens[0].lower() == "the" and len(tokens) >= 2:
            return f"{tokens[0]} {tokens[1]}"
        return tokens[0]

    @classmethod
    def _is_duplicate_bottle_read(cls, name_a: str, name_b: str) -> bool:
        """Return True iff two Clairic bottle name reads represent the same unique bottle expression."""
        norm_a = normalize_bottle_name(name_a)
        norm_b = normalize_bottle_name(name_b)
        if not norm_a or not norm_b:
            return False
        if norm_a == norm_b:
            return True

        attrs_a = extract_bottle_attributes(name_a)
        attrs_b = extract_bottle_attributes(name_b)

        # Never merge distinct age statements, vintages, proofs, or variant expressions
        if detect_variant_difference(attrs_a, attrs_b) is not None:
            return False
        if attrs_a.ages != attrs_b.ages or attrs_a.vintages != attrs_b.vintages:
            return False
        if attrs_a.proofs != attrs_b.proofs:
            return False

        core_a = " ".join(t for t in core_matching_text(name_a).split() if t not in {"year", "years", "old", "aged"})
        core_b = " ".join(t for t in core_matching_text(name_b).split() if t not in {"year", "years", "old", "aged"})
        if core_a == core_b:
            return True

        # Require brand-token affinity so unrelated whiskies of similar length never collapse
        toks_a = [t for t in core_a.split() if len(t) >= 3 and not t.isdigit()]
        toks_b = [t for t in core_b.split() if len(t) >= 3 and not t.isdigit()]
        if not toks_a or not toks_b:
            return False
        brand_sim = fuzz.ratio(toks_a[0], toks_b[0])
        if brand_sim < 78.0:
            return False

        return fuzz.ratio(core_a, core_b) >= 84.0

    @classmethod
    def _deduplicate_clairic_crops(
        cls,
        *,
        yolo_boxes: list[YoloBottleBox],
        bottle_ids: list[str],
        crop_rel_paths: list[str],
        bottle_reads: dict[int, ClairicCropNameRead],
    ) -> tuple[
        list[tuple[str, YoloBottleBox, str, ClairicCropNameRead | None]],
        list[str],
    ]:
        """
        Drop duplicate repeated bottles on the shelf, keeping only the single highest-confidence
        (then sharpest/largest-box) crop per unique bottle expression.
        Returns (kept_entries_in_shelf_order, dropped_crop_rel_paths).
        """
        Entry = tuple[str, YoloBottleBox, str, ClairicCropNameRead | None]

        def _quality_key(entry: Entry) -> tuple[int, float, int, int]:
            _bid, ybox, _rel, read = entry
            has_name = 1 if (read is not None and bool(read.name)) else 0
            not_low = 1 if (read is not None and not read.low_confidence) else 0
            conf = read.confidence if read is not None else ybox.confidence
            area = max(0, ybox.box_2d[2] - ybox.box_2d[0]) * max(0, ybox.box_2d[3] - ybox.box_2d[1])
            return (has_name * 2 + not_low, conf, area, -ybox.crop_index)

        groups: list[list[Entry]] = []
        unreadable_entries: list[Entry] = []

        for b_id, ybox, crop_rel in zip(bottle_ids, yolo_boxes, crop_rel_paths):
            read = bottle_reads.get(ybox.crop_index)
            entry: Entry = (b_id, ybox, crop_rel, read)
            if read is None or not read.name:
                unreadable_entries.append(entry)
                continue

            matched_group: list[Entry] | None = None
            for grp in groups:
                rep_read = grp[0][3]
                if rep_read is not None and rep_read.name and cls._is_duplicate_bottle_read(read.name, rep_read.name):
                    matched_group = grp
                    break

            if matched_group is not None:
                matched_group.append(entry)
            else:
                groups.append([entry])

        kept: list[Entry] = list(unreadable_entries)
        dropped_paths: list[str] = []

        for grp in groups:
            winner = max(grp, key=_quality_key)
            kept.append(winner)
            for entry in grp:
                if entry is not winner:
                    dropped_paths.append(entry[2])

        # Preserve deterministic top-to-bottom, left-to-right shelf order
        kept.sort(key=lambda e: e[1].crop_index)
        return kept, dropped_paths

    async def _build_clairic_local_matches(
        self,
        *,
        scan_id: str,
        bottles: list[DetectedBottle],
        wishlist_items: list[WishlistItem],
    ) -> list[ScanMatch]:
        """Run instant local deterministic/fuzzy matching with age/variant & low-confidence guardrails."""
        if not bottles or not wishlist_items:
            return []

        raw_matches = await match_bottles_to_wishlist(bottles, wishlist_items, vlm_client=None)
        bottle_by_id = {b.id: b for b in bottles}
        db_matches: list[ScanMatch] = []

        for m in raw_matches:
            bottle = bottle_by_id.get(m.detected_bottle_id)
            match_type = m.match_type
            reason = m.reason
            p_null = bottle.p_null if bottle is not None else None
            spotted_age: float | None = None
            if bottle is not None and bottle.age_or_vintage:
                try:
                    spotted_age = float(bottle.age_or_vintage)
                except ValueError:
                    spotted_age = None

            # Never stamp a low-confidence guess as an exact match
            if bottle is not None and bottle.low_confidence and match_type == "exact":
                match_type = "likely"
                reason = f"{reason} (downgraded from exact due to low-confidence label read)"

            db_matches.append(
                ScanMatch(
                    scan_id=scan_id,
                    detected_bottle_id=m.detected_bottle_id,
                    wishlist_item_id=m.wishlist_item_id,
                    match_type=match_type,
                    confidence=m.confidence,
                    p_null=p_null,
                    spotted_age=spotted_age,
                    tile_index=None,
                    fuzzy_score=m.fuzzy_score,
                    reason=reason,
                    variant_diff=m.variant_diff,
                )
            )

        return db_matches

    def _build_clairic_yolo_bottles(
        self,
        *,
        scan_id: str,
        kept_entries: list[tuple[str, YoloBottleBox, str, ClairicCropNameRead | None]],
        enrichment_pending: bool,
    ) -> list[DetectedBottle]:
        db_bottles: list[DetectedBottle] = []
        for b_id, ybox, crop_rel, read in kept_entries:
            c_idx = ybox.crop_index
            has_name = read is not None and bool(read.name)
            canonical = read.name if (read is not None and read.name) else f"Unreadable Bottle #{c_idx + 1}"
            attrs = extract_bottle_attributes(canonical) if has_name else None
            age_str: str | None = None
            if attrs is not None:
                if attrs.ages:
                    age_str = str(sorted(attrs.ages)[0])
                elif attrs.vintages:
                    age_str = str(sorted(attrs.vintages)[0])

            brand = self._extract_brand_prefix(canonical) if has_name else None
            conf = read.confidence if read is not None else round(ybox.confidence * 0.5, 2)
            low_conf = read.low_confidence if read is not None else True
            p_null = read.p_null if read is not None else None
            used_guess = read.used_guess if read is not None else False

            cue_bits = [f"YOLO11s crop #{c_idx + 1} ({round(ybox.confidence * 100)}% det)"]
            if used_guess:
                cue_bits.append("low-confidence guess")
            elif low_conf:
                cue_bits.append("low confidence")

            db_bottles.append(
                DetectedBottle(
                    id=b_id,
                    scan_id=scan_id,
                    canonical_name=canonical,
                    brand=brand,
                    expression=None,
                    age_or_vintage=age_str,
                    abv=None,
                    crop_index=c_idx,
                    tile_index=None,
                    category="Whisky" if has_name else None,
                    raw_visible_text=read.name if (read is not None and read.name) else None,
                    visual_cues=" · ".join(cue_bits),
                    confidence=round(max(0.0, min(1.0, conf)), 2),
                    low_confidence=low_conf,
                    p_null=p_null,
                    curved_or_occluded=low_conf,
                    refined_via_crop=False,
                    enrichment_status="pending" if (enrichment_pending and has_name) else "none",
                    box_ymin=ybox.box_2d[0],
                    box_xmin=ybox.box_2d[1],
                    box_ymax=ybox.box_2d[2],
                    box_xmax=ybox.box_2d[3],
                    crop_path=crop_rel,
                )
            )
        return db_bottles

    def _spawn_enrichment_task(self, scan_id: str) -> None:
        task = asyncio.create_task(
            self._enrich_scan_background(scan_id),
            name=f"smac-enrich-{scan_id[:8]}",
        )
        self._enrichment_tasks.add(task)
        task.add_done_callback(self._enrichment_tasks.discard)

    async def _enrich_scan_background(self, scan_id: str) -> None:
        """
        Phase 2 non-blocking enrichment:
        SQLite bottle_catalog cache -> parallel free whisky APIs -> single batched cheapest Gemini fallback.
        Streams final updated bottle details + refreshed wishlist matches via SSE when done.
        """
        t0 = time.perf_counter()
        try:
            async with self.session_factory() as session:
                scan = await session.get(Scan, scan_id)
                if scan is None:
                    return
                bottles = list(
                    await session.scalars(
                        select(DetectedBottle)
                        .where(DetectedBottle.scan_id == scan_id)
                        .order_by(DetectedBottle.crop_index.asc().nullslast())
                    )
                )
                wishlist_items = await self._load_target_wishlist_items(session, scan.wishlist_id)

                candidate_names = [
                    b.canonical_name
                    for b in bottles
                    if b.enrichment_status == "pending"
                    and b.canonical_name
                    and not b.canonical_name.lower().startswith("unreadable bottle")
                ]

                enriched_map = {}
                if candidate_names:
                    svc = self.get_enrichment_service()
                    enriched_map = await svc.enrich_bottles(session, candidate_names)

                enriched_cnt = 0
                for b in bottles:
                    if b.enrichment_status != "pending":
                        continue
                    norm_key = normalize_bottle_name(b.canonical_name)
                    info = enriched_map.get(norm_key)
                    if info is not None and info.found:
                        if not b.raw_visible_text:
                            b.raw_visible_text = b.canonical_name
                        if info.canonical_name:
                            b.canonical_name = info.canonical_name
                        if info.distillery:
                            b.distillery = info.distillery
                            b.brand = info.distillery
                        if info.category:
                            b.category = info.category
                        if info.region:
                            b.region = info.region
                        if info.country:
                            b.country = info.country
                        if info.age_years is not None and not b.age_or_vintage:
                            b.age_or_vintage = self._format_clairic_age(info.age_years)
                        if info.abv is not None:
                            b.abv = info.abv
                        if info.cask_type:
                            b.cask_type = info.cask_type
                        if info.tasting_notes:
                            b.tasting_notes = info.tasting_notes
                        if info.avg_price_usd is not None:
                            b.avg_price_usd = info.avg_price_usd
                        if info.price_range:
                            b.price_range = info.price_range
                        b.enrichment_source = info.source
                        b.enrichment_url = info.source_url
                        b.enrichment_status = "enriched"
                        enriched_cnt += 1
                    else:
                        b.enrichment_status = "not_found"

                # Re-run instant local wishlist matching now that OCR typos may have been normalized
                refreshed_matches = await self._build_clairic_local_matches(
                    scan_id=scan_id,
                    bottles=bottles,
                    wishlist_items=wishlist_items,
                )
                await session.execute(delete(ScanMatch).where(ScanMatch.scan_id == scan_id))
                session.add_all(refreshed_matches)

                exact_cnt = sum(1 for m in refreshed_matches if m.match_type == "exact")
                likely_cnt = sum(1 for m in refreshed_matches if m.match_type == "likely")
                near_cnt = sum(1 for m in refreshed_matches if m.match_type == "near_miss")

                scan.exact_match_count = exact_cnt
                scan.likely_match_count = likely_cnt
                scan.near_miss_count = near_cnt
                scan.enriched_count = enriched_cnt
                scan.enrichment_status = "completed"
                await session.commit()

                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                logger.info(
                    "Background enrichment for scan %s finished in %dms (%d/%d bottles enriched)",
                    scan_id,
                    elapsed_ms,
                    enriched_cnt,
                    len(bottles),
                )

                self.event_hub.publish(
                    ScanProgressEvent(
                        scan_id=scan_id,
                        status="completed",
                        progress_pct=100,
                        progress_message=scan.progress_message,
                        tile_count=scan.tile_count,
                        bottle_count=scan.bottle_count,
                        exact_match_count=exact_cnt,
                        likely_match_count=likely_cnt,
                        near_miss_count=near_cnt,
                        enrichment_status="completed",
                        enriched_count=enriched_cnt,
                    )
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Background enrichment failed for scan %s", scan_id)
            try:
                async with self.session_factory() as session:
                    scan = await session.get(Scan, scan_id)
                    if scan is not None:
                        scan.enrichment_status = "partial"
                        await session.commit()
                        self.event_hub.publish(
                            ScanProgressEvent(
                                scan_id=scan_id,
                                status="completed",
                                progress_pct=100,
                                progress_message=scan.progress_message,
                                tile_count=scan.tile_count,
                                bottle_count=scan.bottle_count,
                                exact_match_count=scan.exact_match_count,
                                likely_match_count=scan.likely_match_count,
                                near_miss_count=scan.near_miss_count,
                                enrichment_status="partial",
                                enriched_count=scan.enriched_count or 0,
                            )
                        )
            except Exception:
                logger.debug("Failed to update partial enrichment state for scan %s", scan_id)

    async def _process_scan_clairic_yolo(self, scan_id: str, started: float) -> None:
        clairic = self.get_clairic_client()
        if clairic is None:
            await self._mark_failed(
                scan_id,
                "CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are not configured in backend/.env for VLM_PROVIDER=clairic_yolo.",
            )
            return

        async with self.session_factory() as session:
            scan = await session.get(Scan, scan_id)
            if scan is None:
                return
            image_abs = self.upload_dir / scan.image_path
            wishlist_id = scan.wishlist_id
            wishlist_items = await self._load_target_wishlist_items(session, wishlist_id)

        if not image_abs.exists():
            await self._mark_failed(scan_id, "Uploaded image file could not be found on disk.")
            return

        # --- Stage 1: Local YOLO11s Bottle Detection ---
        await self._update_progress(
            scan_id,
            status="detecting",
            progress_pct=16,
            message="Detecting shelf bottles locally with YOLO11s…",
        )

        img = await asyncio.to_thread(lambda: Image.open(image_abs).convert("RGB"))
        detector = self.get_bottle_detector()
        yolo_res = await asyncio.to_thread(detector.detect_bottles, img)
        yolo_boxes = yolo_res.boxes
        preview_boxes = [list(b.box_2d) for b in yolo_boxes]

        await self._update_progress(
            scan_id,
            status="refining",
            progress_pct=38,
            message=(
                f"YOLO11s found {len(yolo_boxes)} {'bottle' if len(yolo_boxes) == 1 else 'bottles'} "
                f"in {yolo_res.latency_ms}ms — cropping & enhancing labels…"
            ),
            bottle_count=len(yolo_boxes),
            preview_boxes=preview_boxes,
        )

        crops_dir = self.upload_dir / scan_id / "crops"
        crops_dir.mkdir(parents=True, exist_ok=True)
        bottle_ids = [str(uuid.uuid4()) for _ in yolo_boxes]

        def _prepare_crops() -> tuple[list[str], list[BottleCropInput]]:
            rels: list[str] = []
            inputs: list[BottleCropInput] = []
            for b_id, ybox in zip(bottle_ids, yolo_boxes):
                crop_img = extract_yolo_bottle_crop(
                    img,
                    ybox.box_2d,
                    padding=0.05,
                    max_height=self.settings.clairic_crop_max_height,
                )
                rel = f"{scan_id}/crops/{b_id}.jpg"
                crop_img.save(self.upload_dir / rel, format="JPEG", quality=88, optimize=True)
                clahe_bytes, cw, ch = enhance_crop_clahe_for_clairic(crop_img)
                rels.append(rel)
                inputs.append(
                    BottleCropInput(
                        crop_index=ybox.crop_index,
                        jpeg_bytes=clahe_bytes,
                        width=cw,
                        height=ch,
                    )
                )
            return rels, inputs

        crop_rel_paths, crop_inputs = await asyncio.to_thread(_prepare_crops)

        # --- Stage 2: Parallel Batched Clairic Shape C (1 name slot per bottle crop) ---
        await self._update_progress(
            scan_id,
            status="matching",
            progress_pct=64,
            message=f"Reading {len(crop_inputs)} bottle names in parallel via Cloudflare Clairic…",
            bottle_count=len(yolo_boxes),
            preview_boxes=preview_boxes,
        )

        analysis = await clairic.analyze_bottle_crops(crops=crop_inputs)

        # Drop duplicate repeated bottles on the shelf, keeping the clearest crop per unique bottle
        kept_entries, dropped_crop_paths = self._deduplicate_clairic_crops(
            yolo_boxes=yolo_boxes,
            bottle_ids=bottle_ids,
            crop_rel_paths=crop_rel_paths,
            bottle_reads=analysis.bottle_reads,
        )

        if dropped_crop_paths:
            def _cleanup_dropped() -> None:
                for rel in dropped_crop_paths:
                    try:
                        (self.upload_dir / rel).unlink(missing_ok=True)
                    except OSError:
                        pass

            await asyncio.to_thread(_cleanup_dropped)

        will_enrich = self.settings.enrichment_enabled and any(
            read is not None and bool(read.name) for _, _, _, read in kept_entries
        )
        db_bottles = self._build_clairic_yolo_bottles(
            scan_id=scan_id,
            kept_entries=kept_entries,
            enrichment_pending=will_enrich,
        )
        db_matches = await self._build_clairic_local_matches(
            scan_id=scan_id,
            bottles=db_bottles,
            wishlist_items=wishlist_items,
        )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        exact_cnt = sum(1 for m in db_matches if m.match_type == "exact")
        likely_cnt = sum(1 for m in db_matches if m.match_type == "likely")
        near_cnt = sum(1 for m in db_matches if m.match_type == "near_miss")
        enrichment_state = "enriching" if will_enrich else "none"

        logger.info(
            "clairic_yolo scan %s Phase 1 completed in %dms (yolo_latency_ms=%d, clairic_latency_ms=%d, "
            "raw_bottles=%d, unique_bottles=%d, matches_found=%d, near_misses=%d, clairic_passes=%d, "
            "input_tokens=%d, image_tokens=%d, truncated=%s, enrichment=%s)",
            scan_id,
            elapsed_ms,
            yolo_res.latency_ms,
            analysis.usage.clairic_latency_ms,
            len(yolo_boxes),
            len(db_bottles),
            exact_cnt + likely_cnt,
            near_cnt,
            analysis.usage.passes,
            analysis.usage.input_tokens,
            analysis.usage.image_tokens,
            analysis.usage.truncated,
            enrichment_state,
        )

        async with self.session_factory() as session:
            scan = await session.get(Scan, scan_id)
            if scan is None:
                return

            await session.execute(delete(ScanMatch).where(ScanMatch.scan_id == scan_id))
            await session.execute(delete(DetectedBottle).where(DetectedBottle.scan_id == scan_id))

            session.add_all(db_bottles)
            session.add_all(db_matches)

            trunc_note = " (truncated warning)" if analysis.usage.truncated else ""
            dedup_note = (
                f" ({len(yolo_boxes)} spotted)" if len(yolo_boxes) > len(db_bottles) else ""
            )
            scan.status = "completed"
            scan.progress_pct = 100
            scan.progress_message = (
                f"Found {len(db_bottles)} unique bottles{dedup_note} · {exact_cnt + likely_cnt} matches · "
                f"{near_cnt} near misses{trunc_note}"
            )
            scan.tile_count = 0
            scan.bottle_count = len(db_bottles)
            scan.raw_bottle_count = len(yolo_boxes)
            scan.exact_match_count = exact_cnt
            scan.likely_match_count = likely_cnt
            scan.near_miss_count = near_cnt
            scan.enrichment_status = enrichment_state
            scan.enriched_count = 0
            scan.provider = "clairic_yolo"
            scan.model_used = f"yolo11s + {analysis.model_used}"
            scan.processing_ms = elapsed_ms
            scan.yolo_latency_ms = yolo_res.latency_ms
            scan.clairic_latency_ms = analysis.usage.clairic_latency_ms
            scan.vlm_passes = analysis.usage.passes
            scan.vlm_input_tokens = analysis.usage.input_tokens
            scan.vlm_image_tokens = analysis.usage.image_tokens
            scan.vlm_truncated = analysis.usage.truncated
            scan.error_message = None
            scan.completed_at = datetime.now(timezone.utc)
            await session.commit()

            self.event_hub.publish(
                ScanProgressEvent(
                    scan_id=scan_id,
                    status="completed",
                    progress_pct=100,
                    progress_message=scan.progress_message,
                    tile_count=0,
                    bottle_count=scan.bottle_count,
                    exact_match_count=exact_cnt,
                    likely_match_count=likely_cnt,
                    near_miss_count=near_cnt,
                    enrichment_status=enrichment_state,
                    enriched_count=0,
                )
            )

        # Fire Phase 2 background enrichment asynchronously without blocking scan completion
        if will_enrich:
            self._spawn_enrichment_task(scan_id)

    def _select_bottles_for_refinement(
        self,
        bottle_ids: list[str],
        detections: list[ProjectedDetection],
        wishlist_items: list[WishlistItem],
        max_crops: int,
    ) -> list[int]:
        if max_crops <= 0 or not detections:
            return []

        # Build lightweight proxy objects to check preliminary fuzzy relevance to wishlist
        @dataclass
        class _Proxy:
            id: str
            canonical_name: str
            brand: str | None
            expression: str | None
            age_or_vintage: str | None
            category: str | None
            raw_visible_text: str | None
            visual_cues: str | None
            confidence: float
            curved_or_occluded: bool

        proxies = [
            _Proxy(
                id=b_id,
                canonical_name=d.canonical_name,
                brand=d.brand,
                expression=d.expression,
                age_or_vintage=d.age_or_vintage,
                category=d.category,
                raw_visible_text=d.raw_visible_text,
                visual_cues=d.visual_cues,
                confidence=d.confidence,
                curved_or_occluded=d.curved_or_occluded,
            )
            for b_id, d in zip(bottle_ids, detections)
        ]

        prelim_cands = generate_candidate_pairs(proxies, wishlist_items, min_score=44.0)
        wishlist_relevant_ids = {c.bottle.id for c in prelim_cands}

        scored: list[tuple[int, float, int]] = []
        for idx, (b_id, det) in enumerate(zip(bottle_ids, detections)):
            box_w = det.box_2d[3] - det.box_2d[1]
            box_h = det.box_2d[2] - det.box_2d[0]
            if box_w * box_h < 120:  # skip minuscule background specks (<0.012% area)
                continue

            is_relevant = b_id in wishlist_relevant_ids
            needs_zoom = det.curved_or_occluded or det.confidence < 0.82

            if is_relevant and (det.curved_or_occluded or det.confidence < 0.92):
                scored.append((2, 1.0 - det.confidence, idx))
            elif needs_zoom:
                scored.append((1, 1.0 - det.confidence, idx))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [idx for _, _, idx in scored[:max_crops]]

    async def rematch_scan(
        self,
        scan_id: str,
        wishlist_id: str | None,
        include_found: bool = False,
    ) -> None:
        """Re-run wishlist matching for a completed scan using the active VLM provider."""
        async with self.session_factory() as session:
            scan = await session.get(Scan, scan_id)
            if scan is None:
                raise LookupError("Scan not found")

            image_abs = self.upload_dir / scan.image_path
            bottles = list(
                await session.scalars(
                    select(DetectedBottle).where(DetectedBottle.scan_id == scan_id)
                )
            )
            wishlist_items = await self._load_target_wishlist_items(
                session, wishlist_id, include_found=include_found
            )

        if self.active_provider == "clairic_yolo":
            db_matches = await self._build_clairic_local_matches(
                scan_id=scan_id,
                bottles=bottles,
                wishlist_items=wishlist_items,
            )
            exact_cnt = sum(1 for m in db_matches if m.match_type == "exact")
            likely_cnt = sum(1 for m in db_matches if m.match_type == "likely")
            near_cnt = sum(1 for m in db_matches if m.match_type == "near_miss")

            async with self.session_factory() as session:
                scan = await session.get(Scan, scan_id)
                if scan is None:
                    return
                await session.execute(delete(ScanMatch).where(ScanMatch.scan_id == scan_id))
                session.add_all(db_matches)
                scan.wishlist_id = wishlist_id
                scan.exact_match_count = exact_cnt
                scan.likely_match_count = likely_cnt
                scan.near_miss_count = near_cnt
                scan.progress_message = (
                    f"Found {len(bottles)} unique bottles · {exact_cnt + likely_cnt} matches · "
                    f"{near_cnt} near misses"
                )
                await session.commit()
            return

        vlm = self.get_vlm_client()
        matches = await match_bottles_to_wishlist(bottles, wishlist_items, vlm_client=vlm)

        exact_cnt = sum(1 for m in matches if m.match_type == "exact")
        likely_cnt = sum(1 for m in matches if m.match_type == "likely")
        near_cnt = sum(1 for m in matches if m.match_type == "near_miss")

        async with self.session_factory() as session:
            scan = await session.get(Scan, scan_id)
            if scan is None:
                return
            await session.execute(delete(ScanMatch).where(ScanMatch.scan_id == scan_id))
            session.add_all(
                [
                    ScanMatch(
                        scan_id=scan_id,
                        detected_bottle_id=m.detected_bottle_id,
                        wishlist_item_id=m.wishlist_item_id,
                        match_type=m.match_type,
                        confidence=m.confidence,
                        fuzzy_score=m.fuzzy_score,
                        reason=m.reason,
                        variant_diff=m.variant_diff,
                    )
                    for m in matches
                ]
            )
            scan.wishlist_id = wishlist_id
            scan.exact_match_count = exact_cnt
            scan.likely_match_count = likely_cnt
            scan.near_miss_count = near_cnt
            scan.progress_message = (
                f"Found {exact_cnt + likely_cnt} matches and {near_cnt} near misses across {len(bottles)} bottles"
            )
            await session.commit()
