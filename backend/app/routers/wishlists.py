from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Wishlist, WishlistItem
from app.schemas import (
    BulkAddResultOut,
    WishlistCreate,
    WishlistItemBulkCreate,
    WishlistItemCreate,
    WishlistItemOut,
    WishlistItemUpdate,
    WishlistOut,
    WishlistUpdate,
)
from app.services.matcher import normalize_bottle_name

router = APIRouter(prefix="/api", tags=["wishlists"])


async def get_db(request: Request):
    session_factory = request.app.state.session_factory
    async with session_factory() as session:
        yield session


def _item_to_out(item: WishlistItem, wishlist_name: str | None = None) -> WishlistItemOut:
    return WishlistItemOut(
        id=item.id,
        wishlist_id=item.wishlist_id,
        wishlist_name=wishlist_name,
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


@router.get("/wishlists", response_model=list[WishlistOut])
async def list_wishlists(db: AsyncSession = Depends(get_db)) -> list[WishlistOut]:
    stmt = (
        select(
            Wishlist,
            func.count(WishlistItem.id).label("item_count"),
            func.coalesce(
                func.sum(case((WishlistItem.status == "wanted", 1), else_=0)), 0
            ).label("wanted_count"),
            func.coalesce(
                func.sum(case((WishlistItem.status == "found", 1), else_=0)), 0
            ).label("found_count"),
        )
        .outerjoin(WishlistItem, WishlistItem.wishlist_id == Wishlist.id)
        .group_by(Wishlist.id)
        .order_by(Wishlist.created_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        WishlistOut(
            id=wl.id,
            name=wl.name,
            description=wl.description,
            item_count=int(item_count or 0),
            wanted_count=int(wanted_count or 0),
            found_count=int(found_count or 0),
            created_at=wl.created_at,
            updated_at=wl.updated_at,
        )
        for wl, item_count, wanted_count, found_count in rows
    ]


@router.post("/wishlists", response_model=WishlistOut, status_code=status.HTTP_201_CREATED)
async def create_wishlist(
    payload: WishlistCreate,
    db: AsyncSession = Depends(get_db),
) -> WishlistOut:
    wl = Wishlist(
        name=payload.name.strip(),
        description=payload.description.strip() if payload.description else None,
    )
    db.add(wl)
    await db.commit()
    await db.refresh(wl)
    return WishlistOut(
        id=wl.id,
        name=wl.name,
        description=wl.description,
        item_count=0,
        wanted_count=0,
        found_count=0,
        created_at=wl.created_at,
        updated_at=wl.updated_at,
    )


@router.patch("/wishlists/{wishlist_id}", response_model=WishlistOut)
async def update_wishlist(
    wishlist_id: str,
    payload: WishlistUpdate,
    db: AsyncSession = Depends(get_db),
) -> WishlistOut:
    wl = await db.get(Wishlist, wishlist_id)
    if wl is None:
        raise HTTPException(status_code=404, detail="Wishlist not found")
    if payload.name is not None:
        wl.name = payload.name.strip()
    if payload.description is not None:
        wl.description = payload.description.strip() or None
    await db.commit()
    await db.refresh(wl)

    items = list(await db.scalars(select(WishlistItem).where(WishlistItem.wishlist_id == wl.id)))
    return WishlistOut(
        id=wl.id,
        name=wl.name,
        description=wl.description,
        item_count=len(items),
        wanted_count=sum(1 for i in items if i.status == "wanted"),
        found_count=sum(1 for i in items if i.status == "found"),
        created_at=wl.created_at,
        updated_at=wl.updated_at,
    )


@router.delete("/wishlists/{wishlist_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_wishlist(
    wishlist_id: str,
    db: AsyncSession = Depends(get_db),
) -> Response:
    wl = await db.get(Wishlist, wishlist_id)
    if wl is None:
        raise HTTPException(status_code=404, detail="Wishlist not found")
    await db.delete(wl)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/wishlist-items", response_model=list[WishlistItemOut])
async def list_all_wishlist_items(
    wishlist_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    priority: str | None = Query(default=None),
    q: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> list[WishlistItemOut]:
    stmt = (
        select(WishlistItem, Wishlist.name)
        .join(Wishlist, Wishlist.id == WishlistItem.wishlist_id)
        .order_by(WishlistItem.created_at.desc())
    )
    if wishlist_id:
        stmt = stmt.where(WishlistItem.wishlist_id == wishlist_id)
    if status_filter and status_filter != "all":
        stmt = stmt.where(WishlistItem.status == status_filter)
    if priority and priority != "all":
        stmt = stmt.where(WishlistItem.priority == priority)
    if q and q.strip():
        needle = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            func.lower(WishlistItem.name).like(needle)
            | func.lower(func.coalesce(WishlistItem.brand, "")).like(needle)
            | func.lower(func.coalesce(WishlistItem.notes, "")).like(needle)
        )

    rows = (await db.execute(stmt)).all()
    return [_item_to_out(item, wl_name) for item, wl_name in rows]


@router.get("/wishlists/{wishlist_id}/items", response_model=list[WishlistItemOut])
async def list_wishlist_items(
    wishlist_id: str,
    status_filter: str | None = Query(default=None, alias="status"),
    priority: str | None = Query(default=None),
    q: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> list[WishlistItemOut]:
    wl = await db.get(Wishlist, wishlist_id)
    if wl is None:
        raise HTTPException(status_code=404, detail="Wishlist not found")
    return await list_all_wishlist_items(
        wishlist_id=wishlist_id,
        status_filter=status_filter,
        priority=priority,
        q=q,
        db=db,
    )


@router.post(
    "/wishlists/{wishlist_id}/items",
    response_model=WishlistItemOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_wishlist_item(
    wishlist_id: str,
    payload: WishlistItemCreate,
    db: AsyncSession = Depends(get_db),
) -> WishlistItemOut:
    wl = await db.get(Wishlist, wishlist_id)
    if wl is None:
        raise HTTPException(status_code=404, detail="Wishlist not found")

    clean_name = payload.name.strip()
    item = WishlistItem(
        wishlist_id=wishlist_id,
        name=clean_name,
        normalized_name=normalize_bottle_name(clean_name),
        brand=payload.brand.strip() if payload.brand else None,
        category=payload.category.strip().lower() if payload.category else None,
        target_price=payload.target_price,
        priority=payload.priority,
        status="wanted",
        notes=payload.notes.strip() if payload.notes else None,
    )
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return _item_to_out(item, wl.name)


@router.post(
    "/wishlists/{wishlist_id}/items/bulk",
    response_model=BulkAddResultOut,
    status_code=status.HTTP_201_CREATED,
)
async def bulk_create_wishlist_items(
    wishlist_id: str,
    payload: WishlistItemBulkCreate,
    db: AsyncSession = Depends(get_db),
) -> BulkAddResultOut:
    wl = await db.get(Wishlist, wishlist_id)
    if wl is None:
        raise HTTPException(status_code=404, detail="Wishlist not found")

    raw_names: list[str] = []
    if payload.names:
        raw_names.extend(payload.names)
    if payload.raw_text:
        for line in payload.raw_text.splitlines():
            # Strip bullet markers like "- ", "* ", "1. "
            cleaned = re.sub(r"^\s*(?:[-*•]+|\d+[.)])\s*", "", line).strip()
            if cleaned:
                raw_names.append(cleaned)

    if not raw_names:
        raise HTTPException(status_code=400, detail="Provide at least one bottle name.")

    existing_norms = set(
        await db.scalars(
            select(WishlistItem.normalized_name).where(WishlistItem.wishlist_id == wishlist_id)
        )
    )

    created_models: list[WishlistItem] = []
    skipped: list[str] = []
    seen_in_batch: set[str] = set()

    for raw in raw_names:
        name = raw.strip()
        if not name:
            continue
        norm = normalize_bottle_name(name)
        if not norm or norm in existing_norms or norm in seen_in_batch:
            skipped.append(name)
            continue
        seen_in_batch.add(norm)
        created_models.append(
            WishlistItem(
                wishlist_id=wishlist_id,
                name=name[:240],
                normalized_name=norm[:240],
                category=payload.category.strip().lower() if payload.category else None,
                priority=payload.priority,
                status="wanted",
            )
        )

    if created_models:
        db.add_all(created_models)
        await db.commit()
        for item in created_models:
            await db.refresh(item)

    return BulkAddResultOut(
        created=[_item_to_out(item, wl.name) for item in created_models],
        skipped_duplicates=skipped,
    )


@router.patch("/wishlist-items/{item_id}", response_model=WishlistItemOut)
async def update_wishlist_item(
    item_id: str,
    payload: WishlistItemUpdate,
    db: AsyncSession = Depends(get_db),
) -> WishlistItemOut:
    item = await db.get(WishlistItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Wishlist item not found")

    fields = payload.model_fields_set
    if "wishlist_id" in fields and payload.wishlist_id is not None:
        target_wl = await db.get(Wishlist, payload.wishlist_id)
        if target_wl is None:
            raise HTTPException(status_code=404, detail="Target wishlist not found")
        item.wishlist_id = payload.wishlist_id
    if "name" in fields and payload.name is not None:
        item.name = payload.name.strip()
        item.normalized_name = normalize_bottle_name(item.name)
    if "brand" in fields:
        item.brand = payload.brand.strip() if payload.brand else None
    if "category" in fields:
        item.category = payload.category.strip().lower() if payload.category else None
    if "target_price" in fields:
        item.target_price = payload.target_price
    if "priority" in fields and payload.priority is not None:
        item.priority = payload.priority
    if "notes" in fields:
        item.notes = payload.notes.strip() if payload.notes else None
    if "status" in fields and payload.status is not None:
        item.status = payload.status
        if payload.status == "found" and item.found_at is None:
            item.found_at = datetime.now(timezone.utc)
        elif payload.status != "found":
            item.found_at = None

    await db.commit()
    await db.refresh(item)
    wl = await db.get(Wishlist, item.wishlist_id)
    return _item_to_out(item, wl.name if wl else None)


@router.delete("/wishlist-items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_wishlist_item(
    item_id: str,
    db: AsyncSession = Depends(get_db),
) -> Response:
    item = await db.get(WishlistItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Wishlist item not found")
    await db.delete(item)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
