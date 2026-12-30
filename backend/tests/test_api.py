from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.services.matcher import CandidatePair
from app.services.vlm_client import (
    CropRefinementOutput,
    MatchVerificationDecision,
    RawBottleDetection,
)


class FakeVLMClient:
    """Deterministic VLM stub verifying tiling, curved-crop refinement, and variant-aware matching."""

    def __init__(self) -> None:
        self.tile_calls = 0
        self.refine_calls = 0
        self.match_calls = 0

    @property
    def model_name(self) -> str:
        return "gemini-3.5-flash-lite-mock"

    async def detect_bottles_in_tile(
        self,
        tile_jpeg: bytes,
        tile_index: int,
        total_tiles: int,
    ) -> list[RawBottleDetection]:
        self.tile_calls += 1
        # Simulate curved bottle on left half + near-miss on right half
        if tile_index == 0:
            return [
                RawBottleDetection(
                    canonical_name="Blanton Bourbon",
                    brand="Blanton's",
                    expression=None,
                    age_or_vintage=None,
                    category="bourbon",
                    raw_visible_text="...LANTON'S...",
                    visual_cues="Octagonal bottle, horse stopper",
                    confidence=0.68,
                    curved_or_occluded=True,
                    box_2d=[150, 120, 780, 380],
                ),
                RawBottleDetection(
                    canonical_name="Lagavulin 8 Year Old",
                    brand="Lagavulin",
                    expression="Islay Single Malt",
                    age_or_vintage="8",
                    category="scotch",
                    raw_visible_text="LAGAVULIN 8",
                    visual_cues="Dark green glass, cream label",
                    confidence=0.92,
                    curved_or_occluded=False,
                    box_2d=[160, 560, 810, 790],
                ),
            ]
        return []

    async def refine_curved_bottle(
        self,
        original_crop_jpeg: bytes,
        enhanced_crop_jpeg: bytes,
        initial_name: str,
        initial_visible_text: str | None,
    ) -> CropRefinementOutput:
        self.refine_calls += 1
        return CropRefinementOutput(
            canonical_name="Blanton's Single Barrel Bourbon",
            brand="Blanton's",
            expression="Single Barrel",
            age_or_vintage=None,
            category="bourbon",
            raw_visible_text="BLANTON'S SINGLE BARREL",
            visual_cues="Horse & jockey stopper, octagonal bottle",
            confidence=0.94,
            still_ambiguous=False,
        )

    async def verify_matches(
        self,
        candidates: list[CandidatePair],
    ) -> list[MatchVerificationDecision]:
        self.match_calls += 1
        decisions: list[MatchVerificationDecision] = []
        for c in candidates:
            b_name = c.bottle.canonical_name.lower()
            w_name = c.wishlist_item.name.lower()
            if "blanton" in b_name and "blanton" in w_name:
                decisions.append(
                    MatchVerificationDecision(
                        detected_bottle_id=c.bottle.id,
                        wishlist_item_id=c.wishlist_item.id,
                        match_type="exact",
                        confidence=0.95,
                        reason="Zoomed curved crop confirmed 'BLANTON'S SINGLE BARREL' with horse stopper.",
                    )
                )
            elif "lagavulin 8" in b_name and "lagavulin 16" in w_name:
                decisions.append(
                    MatchVerificationDecision(
                        detected_bottle_id=c.bottle.id,
                        wishlist_item_id=c.wishlist_item.id,
                        match_type="near_miss",
                        confidence=0.89,
                        reason="Same distillery, but shelf shows the 8 Year Old instead of 16 Year Old.",
                        variant_diff="Age: 8 yr detected vs 16 yr wanted",
                    )
                )
            elif "lagavulin 8" in b_name and "lagavulin 8" in w_name:
                decisions.append(
                    MatchVerificationDecision(
                        detected_bottle_id=c.bottle.id,
                        wishlist_item_id=c.wishlist_item.id,
                        match_type="exact",
                        confidence=0.94,
                        reason="Direct match for Lagavulin 8 Year Old.",
                    )
                )
        return decisions


def _make_shelf_photo(width: int = 1600, height: int = 900) -> bytes:
    img = Image.new("RGB", (width, height), (35, 28, 24))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_full_wishlist_and_background_scan_flow(tmp_path: Path) -> None:
    fake_vlm = FakeVLMClient()
    settings = Settings(
        gemini_api_key="",
        gemini_model="gemini-3.5-flash-lite",
        max_tiles=4,
        max_refinement_crops=4,
    )
    app = create_app(
        settings=settings,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        upload_dir=tmp_path / "uploads",
        vlm_client=fake_vlm,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Health check
            health = (await client.get("/api/health")).json()
            assert health["status"] == "ok"
            assert health["gemini_configured"] is True
            assert health["model"] == "gemini-3.5-flash-lite"

            # 2. Default wishlist exists; create a second named wishlist
            wishlists = (await client.get("/api/wishlists")).json()
            assert len(wishlists) == 1
            bourbon_wl = (
                await client.post("/api/wishlists", json={"name": "Rare Whiskey"})
            ).json()
            wl_id = bourbon_wl["id"]

            # 3. Bulk add bottles (with bullets + duplicate)
            bulk_res = (
                await client.post(
                    f"/api/wishlists/{wl_id}/items/bulk",
                    json={
                        "raw_text": "- Blanton's Single Barrel\n2. Lagavulin 16\nBlanton's Single Barrel\n",
                        "priority": "high",
                        "category": "whiskey",
                    },
                )
            ).json()
            assert len(bulk_res["created"]) == 2
            assert len(bulk_res["skipped_duplicates"]) == 1

            blantons_item = next(i for i in bulk_res["created"] if "Blanton" in i["name"])
            # Update metadata fields (notes, target_price, found status)
            patched = (
                await client.patch(
                    f"/api/wishlist-items/{blantons_item['id']}",
                    json={"target_price": 85.0, "notes": "Look for letter B"},
                )
            ).json()
            assert patched["target_price"] == 85.0
            assert patched["notes"] == "Look for letter B"

            # 4. Upload crowded shelf photo (returns 202 immediately, runs in background)
            photo = _make_shelf_photo(1600, 900)
            upload_res = await client.post(
                "/api/scans",
                files={"file": ("bar-shelf.jpg", photo, "image/jpeg")},
                data={"wishlist_id": wl_id},
            )
            assert upload_res.status_code == 202
            scan_id = upload_res.json()["id"]

            # 5. Wait for background worker to finish
            detail = None
            for _ in range(50):
                detail = (await client.get(f"/api/scans/{scan_id}")).json()
                if detail["status"] in ("completed", "failed"):
                    break
                await asyncio.sleep(0.05)

            assert detail is not None
            assert detail["status"] == "completed", detail.get("error_message")
            assert detail["tile_count"] == 3  # 1600x900 16:9 shelf splits into 1x3 overlapping tiles
            assert detail["bottle_count"] == 2
            assert fake_vlm.refine_calls == 1  # curved Blanton's triggered Stage 2 crop refinement!

            refined_bottle = next(
                b for b in detail["detected_bottles"] if "Blanton" in b["canonical_name"]
            )
            assert refined_bottle["refined_via_crop"] is True
            assert refined_bottle["canonical_name"] == "Blanton's Single Barrel Bourbon"
            assert refined_bottle["crop_url"] is not None

            # Verify exact match + near miss
            matches = detail["matches"]
            assert detail["exact_match_count"] == 1
            assert detail["near_miss_count"] == 1
            assert matches[0]["match_type"] == "exact"
            assert matches[0]["wishlist_item_target_price"] == 85.0
            assert matches[1]["match_type"] == "near_miss"
            assert "8 yr" in (matches[1]["variant_diff"] or "")

            # 6. SSE stream immediately yields terminal completed event
            sse_res = await client.get(f"/api/scans/{scan_id}/events")
            assert sse_res.status_code == 200
            first_line = sse_res.text.splitlines()[0]
            assert first_line.startswith("data: ")
            event_data = json.loads(first_line.removeprefix("data: "))
            assert event_data["status"] == "completed"
            assert event_data["exact_match_count"] == 1

            # 7. Add Lagavulin 8 to wishlist and rematch WITHOUT re-tiling!
            prev_tile_calls = fake_vlm.tile_calls
            await client.post(
                f"/api/wishlists/{wl_id}/items",
                json={"name": "Lagavulin 8 Year Old"},
            )
            rematched = (
                await client.post(
                    f"/api/scans/{scan_id}/rematch",
                    json={"wishlist_id": wl_id, "include_found": True},
                )
            ).json()
            assert fake_vlm.tile_calls == prev_tile_calls  # zero extra tile VLM calls!
            assert rematched["exact_match_count"] == 2

            # 8. Mark matched item found and check wishlist counter
            found_item = (
                await client.patch(
                    f"/api/wishlist-items/{blantons_item['id']}",
                    json={"status": "found"},
                )
            ).json()
            assert found_item["status"] == "found"
            assert found_item["found_at"] is not None

            # 9. Delete scan removes DB row and files on disk
            scan_dir = tmp_path / "uploads" / scan_id
            assert scan_dir.exists()
            del_res = await client.delete(f"/api/scans/{scan_id}")
            assert del_res.status_code == 204
            assert not scan_dir.exists()
            assert (await client.get(f"/api/scans/{scan_id}")).status_code == 404
