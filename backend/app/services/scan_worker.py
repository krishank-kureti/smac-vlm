from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import DetectedBottle, Scan, ScanMatch, WishlistItem
from app.services.image_ops import (
    ProjectedDetection,
    clamp_box,
    deduplicate_detections,
    enhance_curved_label_crop,
    extract_bottle_crop,
    generate_shelf_tiles,
    image_to_jpeg_bytes,
    is_clipped_at_internal_edge,
    project_box_to_full_image,
)
from app.services.matcher import generate_candidate_pairs, match_bottles_to_wishlist
from app.services.vlm_client import GeminiVLMClient, VLMClient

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
    error_message: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "scan_id": self.scan_id,
            "status": self.status,
            "progress_pct": self.progress_pct,
            "progress_message": self.progress_message,
            "tile_count": self.tile_count,
            "bottle_count": self.bottle_count,
            "exact_match_count": self.exact_match_count,
            "likely_match_count": self.likely_match_count,
            "near_miss_count": self.near_miss_count,
            "error_message": self.error_message,
        }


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
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.upload_dir = upload_dir
        self._injected_vlm = vlm_client
        self.event_hub = ScanEventHub()
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._tasks: list[asyncio.Task[None]] = []
        self._active_scan_ids: set[str] = set()

    @property
    def active_count(self) -> int:
        return len(self._active_scan_ids) + self._queue.qsize()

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
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    def enqueue(self, scan_id: str) -> None:
        self._queue.put_nowait(scan_id)

    async def _recover_interrupted_scans(self) -> None:
        in_flight = ("queued", "preprocessing", "detecting", "refining", "matching")
        async with self.session_factory() as session:
            result = await session.scalars(select(Scan).where(Scan.status.in_(in_flight)))
            stale = list(result)
            if stale:
                for scan in stale:
                    scan.status = "failed"
                    scan.progress_message = "Interrupted by server restart"
                    scan.error_message = "Scan was interrupted when the backend stopped. Click Retry to run again."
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
            scan.model_used = vlm.model_name
            scan.processing_ms = elapsed_ms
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
        """Re-run Stage 3 wishlist matching on already-detected bottles without re-tiling the image."""
        async with self.session_factory() as session:
            scan = await session.get(Scan, scan_id)
            if scan is None:
                raise LookupError("Scan not found")

            bottles = list(
                await session.scalars(
                    select(DetectedBottle).where(DetectedBottle.scan_id == scan_id)
                )
            )
            wishlist_items = await self._load_target_wishlist_items(
                session, wishlist_id, include_found=include_found
            )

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
