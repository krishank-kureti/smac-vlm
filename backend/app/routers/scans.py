from __future__ import annotations

import asyncio
import json
import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DetectedBottle, Scan, ScanMatch, Wishlist, WishlistItem
from app.schemas import (
    DetectedBottleOut,
    ScanDetailOut,
    ScanMatchOut,
    ScanRematchRequest,
    ScanSummaryOut,
    WishlistItemOut,
)
from app.services.image_ops import normalize_uploaded_image
from app.services.scan_worker import ScanWorker

router = APIRouter(prefix="/api", tags=["scans"])

MAX_UPLOAD_BYTES = 30 * 1024 * 1024  # 30 MB shelf photos


async def get_db(request: Request):
    session_factory = request.app.state.session_factory
    async with session_factory() as session:
        yield session


def get_worker(request: Request) -> ScanWorker:
    return request.app.state.scan_worker


def _upload_url(rel_path: str | None) -> str | None:
    if not rel_path:
        return None
    return f"/uploads/{rel_path.lstrip('/')}"


def _bottle_to_out(b: DetectedBottle) -> DetectedBottleOut:
    return DetectedBottleOut(
        id=b.id,
        scan_id=b.scan_id,
        canonical_name=b.canonical_name,
        brand=b.brand,
        expression=b.expression,
        age_or_vintage=b.age_or_vintage,
        abv=b.abv,
        crop_index=b.crop_index,
        tile_index=b.tile_index,
        category=b.category,
        raw_visible_text=b.raw_visible_text,
        visual_cues=b.visual_cues,
        confidence=b.confidence,
        low_confidence=bool(b.low_confidence),
        p_null=b.p_null,
        curved_or_occluded=b.curved_or_occluded,
        refined_via_crop=b.refined_via_crop,
        enrichment_status=b.enrichment_status or "none",
        distillery=b.distillery,
        region=b.region,
        country=b.country,
        cask_type=b.cask_type,
        tasting_notes=b.tasting_notes,
        avg_price_usd=b.avg_price_usd,
        price_range=b.price_range,
        enrichment_source=b.enrichment_source,
        enrichment_url=b.enrichment_url,
        box_2d=[b.box_ymin, b.box_xmin, b.box_ymax, b.box_xmax],
        crop_url=_upload_url(b.crop_path),
    )


def _scan_to_summary(scan: Scan, wishlist_name: str | None = None) -> ScanSummaryOut:
    return ScanSummaryOut(
        id=scan.id,
        wishlist_id=scan.wishlist_id,
        wishlist_name=wishlist_name,
        original_filename=scan.original_filename,
        image_url=_upload_url(scan.image_path) or "",
        thumbnail_url=_upload_url(scan.thumbnail_path) or "",
        image_width=scan.image_width,
        image_height=scan.image_height,
        status=scan.status,  # type: ignore[arg-type]
        progress_pct=scan.progress_pct,
        progress_message=scan.progress_message,
        tile_count=scan.tile_count,
        bottle_count=scan.bottle_count,
        raw_bottle_count=scan.raw_bottle_count or 0,
        exact_match_count=scan.exact_match_count,
        likely_match_count=scan.likely_match_count,
        near_miss_count=scan.near_miss_count,
        enrichment_status=scan.enrichment_status or "none",
        enriched_count=scan.enriched_count or 0,
        provider=scan.provider,
        model_used=scan.model_used,
        processing_ms=scan.processing_ms,
        yolo_latency_ms=scan.yolo_latency_ms,
        clairic_latency_ms=scan.clairic_latency_ms,
        vlm_passes=scan.vlm_passes,
        vlm_input_tokens=scan.vlm_input_tokens,
        vlm_image_tokens=scan.vlm_image_tokens,
        vlm_truncated=bool(scan.vlm_truncated),
        error_message=scan.error_message,
        created_at=scan.created_at,
        completed_at=scan.completed_at,
    )


async def _hydrate_scan_detail(db: AsyncSession, scan_id: str) -> ScanDetailOut:
    row = (
        await db.execute(
            select(Scan, Wishlist.name)
            .outerjoin(Wishlist, Wishlist.id == Scan.wishlist_id)
            .where(Scan.id == scan_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Scan not found")

    scan, wishlist_name = row
    bottles = list(
        await db.scalars(
            select(DetectedBottle)
            .where(DetectedBottle.scan_id == scan_id)
            .order_by(
                DetectedBottle.crop_index.asc().nullslast(),
                DetectedBottle.box_ymin.asc(),
                DetectedBottle.box_xmin.asc(),
            )
        )
    )
    bottle_out_map = {b.id: _bottle_to_out(b) for b in bottles}

    match_rows = (
        await db.execute(
            select(ScanMatch, WishlistItem, Wishlist.name)
            .join(WishlistItem, WishlistItem.id == ScanMatch.wishlist_item_id)
            .join(Wishlist, Wishlist.id == WishlistItem.wishlist_id)
            .where(ScanMatch.scan_id == scan_id)
        )
    ).all()

    rank = {"exact": 0, "likely": 1, "near_miss": 2}
    matches_out: list[ScanMatchOut] = []
    for m, item, wl_name in match_rows:
        bottle_out = bottle_out_map.get(m.detected_bottle_id)
        if bottle_out is None:
            continue
        matches_out.append(
            ScanMatchOut(
                id=m.id,
                scan_id=m.scan_id,
                detected_bottle_id=m.detected_bottle_id,
                wishlist_item_id=m.wishlist_item_id,
                wishlist_id=item.wishlist_id,
                wishlist_name=wl_name,
                wishlist_item_name=item.name,
                wishlist_item_status=item.status,  # type: ignore[arg-type]
                wishlist_item_priority=item.priority,  # type: ignore[arg-type]
                wishlist_item_target_price=item.target_price,
                wishlist_item_notes=item.notes,
                match_type=m.match_type,  # type: ignore[arg-type]
                confidence=m.confidence,
                p_null=m.p_null,
                spotted_age=m.spotted_age,
                tile_index=m.tile_index,
                fuzzy_score=m.fuzzy_score,
                reason=m.reason,
                variant_diff=m.variant_diff,
                detected_bottle=bottle_out,
            )
        )

    matches_out.sort(key=lambda m: (rank.get(m.match_type, 3), -m.confidence, -m.fuzzy_score))

    wl_stmt = (
        select(WishlistItem, Wishlist.name)
        .join(Wishlist, Wishlist.id == WishlistItem.wishlist_id)
        .where(WishlistItem.status != "archived")
        .order_by(WishlistItem.created_at.desc())
    )
    if scan.wishlist_id is not None:
        wl_stmt = wl_stmt.where(WishlistItem.wishlist_id == scan.wishlist_id)
    wl_rows = (await db.execute(wl_stmt)).all()
    wishlist_items_out = [
        WishlistItemOut(
            id=item.id,
            wishlist_id=item.wishlist_id,
            wishlist_name=wl_name,
            name=item.name,
            normalized_name=item.normalized_name,
            brand=item.brand,
            category=item.category,
            target_price=item.target_price,
            priority=item.priority,  # type: ignore[arg-type]
            status=item.status,  # type: ignore[arg-type]
            notes=item.notes,
            found_at=item.found_at,
            created_at=item.created_at,
            updated_at=item.updated_at,
        )
        for item, wl_name in wl_rows
    ]

    summary = _scan_to_summary(scan, wishlist_name)
    return ScanDetailOut(
        **summary.model_dump(),
        detected_bottles=list(bottle_out_map.values()),
        wishlist_items=wishlist_items_out,
        matches=matches_out,
    )


@router.post("/scans", response_model=ScanSummaryOut, status_code=status.HTTP_202_ACCEPTED)
async def upload_scan(
    request: Request,
    file: UploadFile = File(...),
    wishlist_id: str | None = Form(default=None),
    db: AsyncSession = Depends(get_db),
    worker: ScanWorker = Depends(get_worker),
) -> ScanSummaryOut:
    target_wishlist_id = wishlist_id.strip() if wishlist_id and wishlist_id.strip() else None
    target_wishlist_name: str | None = None
    if target_wishlist_id is not None:
        wl = await db.get(Wishlist, target_wishlist_id)
        if wl is None:
            raise HTTPException(status_code=404, detail="Selected wishlist not found")
        target_wishlist_name = wl.name

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds 30 MB limit")

    scan_id = str(uuid.uuid4())
    upload_dir: Path = request.app.state.upload_dir

    try:
        normalized = await asyncio.to_thread(
            normalize_uploaded_image, raw_bytes, upload_dir, scan_id
        )
    except Exception as exc:
        shutil.rmtree(upload_dir / scan_id, ignore_errors=True)
        raise HTTPException(
            status_code=400,
            detail=f"Could not decode image file. Supported formats: JPEG, PNG, WebP, HEIC. ({exc})",
        ) from exc

    scan = Scan(
        id=scan_id,
        wishlist_id=target_wishlist_id,
        original_filename=(file.filename or "shelf-photo.jpg")[:255],
        image_path=normalized.image_rel_path,
        thumbnail_path=normalized.thumbnail_rel_path,
        image_width=normalized.width,
        image_height=normalized.height,
        status="queued",
        progress_pct=2,
        progress_message="Queued for background analysis…",
    )
    db.add(scan)
    await db.commit()
    await db.refresh(scan)

    worker.enqueue(scan.id)
    return _scan_to_summary(scan, target_wishlist_name)


@router.get("/scans", response_model=list[ScanSummaryOut])
async def list_scans(
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
) -> list[ScanSummaryOut]:
    stmt = (
        select(Scan, Wishlist.name)
        .outerjoin(Wishlist, Wishlist.id == Scan.wishlist_id)
        .order_by(Scan.created_at.desc())
        .limit(max(1, min(200, limit)))
    )
    rows = (await db.execute(stmt)).all()
    return [_scan_to_summary(scan, wl_name) for scan, wl_name in rows]


@router.get("/scans/{scan_id}", response_model=ScanDetailOut)
async def get_scan_detail(
    scan_id: str,
    db: AsyncSession = Depends(get_db),
) -> ScanDetailOut:
    return await _hydrate_scan_detail(db, scan_id)


@router.get("/scans/{scan_id}/events")
async def stream_scan_events(
    scan_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    worker: ScanWorker = Depends(get_worker),
) -> StreamingResponse:
    scan = await db.get(Scan, scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="Scan not found")

    initial_payload = {
        "scan_id": scan.id,
        "status": scan.status,
        "progress_pct": scan.progress_pct,
        "progress_message": scan.progress_message,
        "tile_count": scan.tile_count,
        "bottle_count": scan.bottle_count,
        "exact_match_count": scan.exact_match_count,
        "likely_match_count": scan.likely_match_count,
        "near_miss_count": scan.near_miss_count,
        "enrichment_status": scan.enrichment_status or "none",
        "enriched_count": scan.enriched_count or 0,
        "error_message": scan.error_message,
    }

    def _is_stream_done(ev: dict[str, object]) -> bool:
        st = ev.get("status")
        if st == "failed":
            return True
        if st == "completed":
            return ev.get("enrichment_status") != "enriching"
        return False

    async def event_generator():
        queue = worker.event_hub.subscribe(scan_id)
        try:
            yield f"data: {json.dumps(initial_payload)}\n\n"
            if _is_stream_done(initial_payload):
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {json.dumps(event)}\n\n"
                    if _is_stream_done(event):
                        break
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            worker.event_hub.unsubscribe(scan_id, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/scans/{scan_id}/rematch", response_model=ScanDetailOut)
async def rematch_scan(
    scan_id: str,
    payload: ScanRematchRequest,
    db: AsyncSession = Depends(get_db),
    worker: ScanWorker = Depends(get_worker),
) -> ScanDetailOut:
    scan = await db.get(Scan, scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if scan.status != "completed":
        raise HTTPException(status_code=409, detail="Only completed scans can be re-matched")
    if payload.wishlist_id is not None:
        wl = await db.get(Wishlist, payload.wishlist_id)
        if wl is None:
            raise HTTPException(status_code=404, detail="Selected wishlist not found")

    await worker.rematch_scan(
        scan_id=scan_id,
        wishlist_id=payload.wishlist_id,
        include_found=payload.include_found,
    )
    db.expire_all()
    return await _hydrate_scan_detail(db, scan_id)


@router.post("/scans/{scan_id}/retry", response_model=ScanSummaryOut, status_code=status.HTTP_202_ACCEPTED)
async def retry_scan(
    scan_id: str,
    db: AsyncSession = Depends(get_db),
    worker: ScanWorker = Depends(get_worker),
) -> ScanSummaryOut:
    scan = await db.get(Scan, scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if scan.status in ("queued", "preprocessing", "detecting", "refining", "matching"):
        raise HTTPException(status_code=409, detail="Scan is already running")

    scan.status = "queued"
    scan.progress_pct = 2
    scan.progress_message = "Re-queued for background analysis…"
    scan.enrichment_status = "none"
    scan.enriched_count = 0
    scan.error_message = None
    scan.completed_at = None
    await db.commit()
    await db.refresh(scan)

    wl_name = None
    if scan.wishlist_id:
        wl = await db.get(Wishlist, scan.wishlist_id)
        wl_name = wl.name if wl else None

    worker.enqueue(scan.id)
    return _scan_to_summary(scan, wl_name)


@router.delete("/scans/{scan_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_scan(
    scan_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Response:
    scan = await db.get(Scan, scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="Scan not found")

    await db.delete(scan)
    await db.commit()

    scan_dir = Path(request.app.state.upload_dir) / scan_id
    shutil.rmtree(scan_dir, ignore_errors=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
