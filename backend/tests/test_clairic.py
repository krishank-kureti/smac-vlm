from __future__ import annotations

import asyncio
import base64
import io
import json
from pathlib import Path
import sqlite3

import httpx
import numpy as np
from PIL import Image
import pytest

from app.config import Settings
from app.database import create_engine_and_sessionmaker, init_db
from app.main import create_app
from app.models import BottleCatalog, Scan
from app.services.bottle_enrichment import (
    BottleEnrichmentService,
    EnrichedBottleData,
    GeminiBottleEnrichmentItem,
    _format_inr_amount,
    _normalize_price_range_to_inr,
    _round_inr,
)
from app.services.image_ops import enhance_crop_clahe_for_clairic, extract_yolo_bottle_crop
from app.services.matcher import normalize_bottle_name
from app.services.scan_worker import ScanProgressEvent, ScanWorker
from app.services.vlm_client import BottleCropInput, ClairicCropNameRead, ClairicVLMClient
from app.services.yolo_detector import (
    YoloBottleBox,
    YoloDetectionResult,
    sort_boxes_by_shelf_rows,
)


class _FakeBottleDetector:
    def __init__(self, boxes: list[YoloBottleBox]) -> None:
        self._boxes = boxes
        self.calls = 0

    def detect_bottles(self, _img: Image.Image) -> YoloDetectionResult:
        self.calls += 1
        return YoloDetectionResult(boxes=list(self._boxes), latency_ms=118, device="mps")


def _make_shelf_jpeg(width: int = 2000, height: int = 1400) -> bytes:
    arr = np.full((height, width, 3), 38, dtype=np.uint8)
    arr[150:600, 200:500] = (140, 110, 80)
    arr[150:600, 700:1000] = (60, 95, 70)
    img = Image.fromarray(arr, mode="RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def test_yolo_row_sorting_top_to_bottom_left_to_right() -> None:
    raw = [
        ([520, 620, 900, 760], 0.85),  # row 2 right
        ([115, 420, 460, 560], 0.91),  # row 1 center
        ([505, 110, 890, 250], 0.88),  # row 2 left
        ([100, 90, 450, 230], 0.94),   # row 1 left
        ([108, 720, 455, 860], 0.89),  # row 1 right
    ]
    ordered = sort_boxes_by_shelf_rows(raw)
    assert [b.crop_index for b in ordered] == [0, 1, 2, 3, 4]
    assert ordered[0].box_2d[1] == 90
    assert ordered[1].box_2d[1] == 420
    assert ordered[2].box_2d[1] == 720
    assert ordered[3].box_2d[1] == 110
    assert ordered[4].box_2d[1] == 620


def test_extract_yolo_crop_padding_resize_and_clahe() -> None:
    img = Image.new("RGB", (2400, 3000), (28, 22, 18))
    crop = extract_yolo_bottle_crop(img, [100, 200, 700, 450], padding=0.05, max_height=512)
    assert crop.height <= 512
    assert crop.width <= 512

    clahe_bytes, cw, ch = enhance_crop_clahe_for_clairic(crop)
    assert cw == crop.width and ch == crop.height
    assert len(clahe_bytes) > 0
    with Image.open(io.BytesIO(clahe_bytes)) as decoded:
        assert decoded.size == crop.size


@pytest.mark.asyncio
async def test_clairic_shape_c_parallel_batching_and_low_confidence_fallback() -> None:
    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("Authorization"),
                "body": body,
            }
        )
        if "crop_0_name" in body["fields"]:
            answers = {
                "crop_0_name": {
                    "value": "Glenmorangie The Accord 12 Year",
                    "guess": None,
                    "confidence": 0.14,
                    "p_null": 0.002,
                },
                # value=None with guess -> must return guess flagged as low_confidence=True
                "crop_1_name": {
                    "value": None,
                    "guess": "BenRiach 2005",
                    "confidence": 0.25,
                    "p_null": 0.72,
                },
            }
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "result": {
                        "model": "clairic-27b",
                        "truncated": False,
                        "usage": {"passes": 5, "input_tokens": 1100, "image_tokens": 220},
                        "answers": answers,
                    },
                },
            )

        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {
                    "model": "clairic-27b",
                    "truncated": False,
                    "usage": {"passes": 3, "input_tokens": 620, "image_tokens": 110},
                    "answers": {
                        # Completely unreadable -> name=None, low_confidence=True
                        "crop_2_name": {
                            "value": None,
                            "guess": None,
                            "confidence": 0.0,
                            "p_null": 0.99,
                        },
                    },
                },
            },
        )

    tiny_jpg = _make_shelf_jpeg(220, 480)
    crops = [
        BottleCropInput(crop_index=0, jpeg_bytes=tiny_jpg, width=220, height=480),
        BottleCropInput(crop_index=1, jpeg_bytes=tiny_jpg, width=220, height=480),
        BottleCropInput(crop_index=2, jpeg_bytes=tiny_jpg, width=220, height=480),
    ]

    client = ClairicVLMClient(
        account_id="acct-shape-c",
        api_token="tok-shape-c",
        model="@cf/cloudflare/clairic",
        crop_batch_size=2,
        transport=httpx.MockTransport(handler),
    )

    res = await client.analyze_bottle_crops(crops=crops)

    assert len(captured) == 2
    batch0 = next(req for req in captured if "crop_0_name" in req["body"]["fields"])  # type: ignore[index]
    assert batch0["url"] == "https://api.cloudflare.com/client/v4/accounts/acct-shape-c/ai/run/@cf/cloudflare/clairic"
    assert batch0["auth"] == "Bearer tok-shape-c"

    body0 = batch0["body"]
    assert isinstance(body0, dict)
    assert len(body0["images"]) == 2
    assert body0["images"][0]["content_type"] == "image/jpeg"
    assert len(base64.b64decode(body0["images"][0]["base64"])) > 0

    # Strict 1-based image mapping + Shape C (1 text field per crop, no list or enums)
    assert "Image 1 of 2" in body0["state"]
    assert "Image 2 of 2" in body0["state"]
    assert "Image 0" not in body0["state"]
    assert set(body0["fields"].keys()) == {"crop_0_name", "crop_1_name"}
    assert all(spec["type"] == "text" for spec in body0["fields"].values())

    # High-confidence value read
    r0 = res.bottle_reads[0]
    assert r0.name == "Glenmorangie The Accord 12 Year"
    assert r0.low_confidence is False
    assert r0.used_guess is False
    assert r0.confidence == 0.99

    # Low-confidence guess fallback
    r1 = res.bottle_reads[1]
    assert r1.name == "BenRiach 2005"
    assert r1.low_confidence is True
    assert r1.used_guess is True
    assert 0.08 <= r1.confidence <= 0.45

    # Completely unreadable
    r2 = res.bottle_reads[2]
    assert r2.name is None
    assert r2.low_confidence is True
    assert r2.used_guess is False

    # Telemetry aggregated across parallel batches
    assert res.usage.passes == 8
    assert res.usage.input_tokens == 1720
    assert res.usage.image_tokens == 330
    assert res.usage.truncated is False


def test_deduplicate_clairic_crops_drops_duplicates_but_keeps_distinct_ages() -> None:
    boxes = [
        YoloBottleBox(crop_index=0, box_2d=[100, 50, 400, 180], confidence=0.88),
        YoloBottleBox(crop_index=1, box_2d=[100, 200, 450, 360], confidence=0.95),  # larger duplicate of #0
        YoloBottleBox(crop_index=2, box_2d=[100, 400, 420, 530], confidence=0.90),  # distinct vintage 2005
        YoloBottleBox(crop_index=3, box_2d=[100, 560, 420, 690], confidence=0.91),  # distinct age 22
        YoloBottleBox(crop_index=4, box_2d=[500, 100, 800, 240], confidence=0.89),  # OCR typo variant 1
        YoloBottleBox(crop_index=5, box_2d=[500, 260, 800, 400], confidence=0.93),  # OCR typo variant 2
    ]
    ids = [f"b-{i}" for i in range(6)]
    rels = [f"scan/crops/b-{i}.jpg" for i in range(6)]
    reads = {
        0: ClairicCropNameRead(crop_index=0, name="BenRiach 10", confidence=0.82, p_null=0.18),
        1: ClairicCropNameRead(crop_index=1, name="BenRiach 10 Year", confidence=0.97, p_null=0.03),
        2: ClairicCropNameRead(crop_index=2, name="BenRiach 2005", confidence=0.94, p_null=0.06),
        3: ClairicCropNameRead(crop_index=3, name="BenRiach 22", confidence=0.95, p_null=0.05),
        4: ClairicCropNameRead(crop_index=4, name="Glen Glassaug SANDEND", confidence=0.85, p_null=0.15),
        5: ClairicCropNameRead(crop_index=5, name="Glen Glassauch SANDEND", confidence=0.96, p_null=0.04),
    }

    kept, dropped = ScanWorker._deduplicate_clairic_crops(
        yolo_boxes=boxes,
        bottle_ids=ids,
        crop_rel_paths=rels,
        bottle_reads=reads,
    )
    kept_indices = [entry[1].crop_index for entry in kept]
    # Keeps #1 (winner over #0), #2 (2005), #3 (22), #5 (winner over #4)
    assert kept_indices == [1, 2, 3, 5]
    assert set(dropped) == {"scan/crops/b-0.jpg", "scan/crops/b-4.jpg"}


@pytest.mark.asyncio
async def test_bottle_enrichment_3_layer_cache_free_apis_and_gemini_batch(tmp_path: Path) -> None:
    dramlog_calls = 0
    whiskyhunter_calls = 0
    gemini_batches: list[list[str]] = []

    def http_handler(request: httpx.Request) -> httpx.Response:
        nonlocal dramlog_calls, whiskyhunter_calls
        url = str(request.url)
        if "public-api/whiskies" in url:
            dramlog_calls += 1
            q = (request.url.params.get("q") or "").lower()
            if "jura" in q:
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "nickname": "Jura The Paps",
                                "distillery": "Jura",
                                "region": "Highlands",
                                "country": "Scotland",
                                "age": 19,
                                "abv": 45.6,
                                "peated": False,
                                "cask_type": None,
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"data": []})
        if "whiskyhunter.net/api/distilleries_info" in url:
            whiskyhunter_calls += 1
            return httpx.Response(
                200,
                json=[{"name": "Jura", "slug": "jura", "country": "Scotland"}],
            )
        if "whiskyhunter.net/api/distillery_data/jura" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "dt": "2026-11-01",
                        "winning_bid_min": 75.0,
                        "winning_bid_mean": 115.0,
                        "winning_bid_max": 165.0,
                    }
                ],
            )
        if "openfoodfacts.org" in url:
            return httpx.Response(200, json={"products": []})
        return httpx.Response(404, json={})

    async def fake_gemini_batch(names: list[str]) -> dict[str, EnrichedBottleData]:
        gemini_batches.append(list(names))
        out: dict[str, EnrichedBottleData] = {}
        for n in names:
            key = normalize_bottle_name(n)
            if "jura" in key:
                out[key] = EnrichedBottleData(
                    query_name=n,
                    normalized_key=key,
                    canonical_name="Jura The Paps 19 Year Old",
                    distillery="Jura",
                    category="Single Malt Scotch Whisky",
                    region="Islands",
                    country="Scotland",
                    age_years=19.0,
                    abv=40.0,  # DramLog's 45.6 must win!
                    cask_type="Ex-Bourbon & Pedro Ximenez Sherry",
                    tasting_notes="Spiced pear, ginger, roasted fig, and dark chocolate.",
                    avg_price_usd=130.0,
                    price_range="$115–$145",
                    source="gemini",
                    found=True,
                )
            elif "accord" in key:
                out[key] = EnrichedBottleData(
                    query_name=n,
                    normalized_key=key,
                    canonical_name="Glenmorangie The Accord 12 Year Old",
                    distillery="Glenmorangie",
                    category="Single Malt Scotch Whisky",
                    region="Highlands",
                    country="Scotland",
                    age_years=12.0,
                    abv=43.0,
                    cask_type="Ex-Bourbon & Oloroso Sherry",
                    tasting_notes="Raisins, orange zest, milk chocolate, and warm oak.",
                    avg_price_usd=78.0,
                    price_range="$70–$90",
                    source="gemini",
                    found=True,
                )
        return out

    engine, session_factory = create_engine_and_sessionmaker(f"sqlite+aiosqlite:///{tmp_path / 'enrich.db'}")
    try:
        await init_db(engine, session_factory, seed_default_wishlist=False)
        svc = BottleEnrichmentService(
            settings=Settings(gemini_api_key="test-key", enrichment_enabled=True),
            http_transport=httpx.MockTransport(http_handler),
            gemini_batch_fn=fake_gemini_batch,
        )

        # First call: DramLog hits Jura (keeps verified 45.6% ABV) + single Gemini batch fills missing notes/cask & Accord
        async with session_factory() as session:
            res1 = await svc.enrich_bottles(
                session,
                ["Jura The Paps 19", "Glenmorangie The Accord 12 Year"],
            )

        assert len(gemini_batches) == 1
        jura = res1[normalize_bottle_name("Jura The Paps 19")]
        assert jura.abv == 45.6  # verified DramLog ABV preserved over Gemini's 40.0
        assert jura.cask_type == "Ex-Bourbon & Pedro Ximenez Sherry"
        assert "dramlog" in jura.source and "gemini" in jura.source
        assert jura.avg_price_usd == 146.05
        assert jura.price_range == "₹8,100 – ₹17,800 auction"

        accord = res1[normalize_bottle_name("Glenmorangie The Accord 12 Year")]
        assert accord.abv == 43.0
        assert accord.region == "Highlands"
        assert accord.source == "gemini"
        assert accord.price_range == "₹6,000 – ₹7,600"

        # Second call: 100% SQLite bottle_catalog cache hit (zero external API or Gemini calls!)
        prev_dramlog = dramlog_calls
        async with session_factory() as session:
            res2 = await svc.enrich_bottles(
                session,
                ["Jura The Paps 19", "Glenmorangie The Accord 12 Year"],
            )
        assert dramlog_calls == prev_dramlog
        assert len(gemini_batches) == 1
        assert res2[normalize_bottle_name("Jura The Paps 19")].source.startswith("cache")
        assert res2[normalize_bottle_name("Jura The Paps 19")].price_range == "₹8,100 – ₹17,800 auction"
        assert res2[normalize_bottle_name("Glenmorangie The Accord 12 Year")].abv == 43.0
        assert res2[normalize_bottle_name("Glenmorangie The Accord 12 Year")].price_range == "₹6,000 – ₹7,600"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_clairic_yolo_end_to_end_dedup_background_enrichment_and_local_rematch(
    tmp_path: Path,
) -> None:
    clairic_calls = 0

    def clairic_handler(request: httpx.Request) -> httpx.Response:
        nonlocal clairic_calls
        clairic_calls += 1
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {
                    "model": "clairic-27b",
                    "truncated": False,
                    "usage": {"passes": 8, "input_tokens": 1400, "image_tokens": 360},
                    "answers": {
                        "crop_0_name": {"value": "BenRiach 10", "p_null": 0.02},
                        "crop_1_name": {"value": "BenRiach 10", "p_null": 0.05},  # duplicate!
                        "crop_2_name": {"value": None, "guess": "Lagavulin 8", "p_null": 0.70},
                    },
                },
            },
        )

    async def fake_gemini_batch(names: list[str]) -> dict[str, EnrichedBottleData]:
        out: dict[str, EnrichedBottleData] = {}
        for n in names:
            key = normalize_bottle_name(n)
            if "benriach" in key:
                out[key] = EnrichedBottleData(
                    query_name=n,
                    normalized_key=key,
                    canonical_name="BenRiach The Original Ten 10 Year Old",
                    distillery="BenRiach",
                    category="Single Malt Scotch Whisky",
                    region="Speyside",
                    country="Scotland",
                    age_years=10.0,
                    abv=43.0,
                    cask_type="Bourbon, Sherry & Virgin Oak",
                    tasting_notes="Orchard fruit, honeyed malt, toasted oak.",
                    avg_price_usd=58.0,
                    price_range="$52–$65",
                    source="gemini",
                    found=True,
                )
            elif "lagavulin" in key:
                out[key] = EnrichedBottleData(
                    query_name=n,
                    normalized_key=key,
                    canonical_name="Lagavulin 8 Year Old",
                    distillery="Lagavulin",
                    category="Single Malt Scotch Whisky",
                    region="Islay",
                    country="Scotland",
                    age_years=8.0,
                    abv=48.0,
                    cask_type="Refill American Oak",
                    tasting_notes="Sweet smoke, maritime peat, crisp citrus.",
                    avg_price_usd=68.0,
                    price_range="$60–$75",
                    source="gemini",
                    found=True,
                )
        return out

    detector = _FakeBottleDetector(
        [
            YoloBottleBox(crop_index=0, box_2d=[100, 100, 460, 260], confidence=0.94),
            YoloBottleBox(crop_index=1, box_2d=[105, 280, 450, 420], confidence=0.87),
            YoloBottleBox(crop_index=2, box_2d=[105, 450, 460, 610], confidence=0.89),
        ]
    )
    clairic_client = ClairicVLMClient(
        account_id="acct-e2e",
        api_token="tok-e2e",
        crop_batch_size=8,
        transport=httpx.MockTransport(clairic_handler),
    )
    settings = Settings(
        vlm_provider="clairic_yolo",
        cloudflare_account_id="acct-e2e",
        cloudflare_api_token="tok-e2e",
        clairic_model="@cf/cloudflare/clairic",
        gemini_api_key="test-key",
        enrichment_enabled=True,
    )
    enrichment_svc = BottleEnrichmentService(
        settings=settings,
        http_transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"data": [], "products": []})),
        gemini_batch_fn=fake_gemini_batch,
    )

    app = create_app(
        settings=settings,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'yolo.db'}",
        upload_dir=tmp_path / "uploads",
        clairic_client=clairic_client,
        bottle_detector=detector,
        enrichment_service=enrichment_svc,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            wls = (await client.get("/api/wishlists")).json()
            wl_id = wls[0]["id"]
            await client.post(
                f"/api/wishlists/{wl_id}/items/bulk",
                json={"raw_text": "BenRiach 10\nLagavulin 16\n"},
            )

            upload = await client.post(
                "/api/scans",
                files={"file": ("shelf-yolo.jpg", _make_shelf_jpeg(), "image/jpeg")},
                data={"wishlist_id": wl_id},
            )
            assert upload.status_code == 202
            scan_id = upload.json()["id"]

            detail = None
            for _ in range(80):
                detail = (await client.get(f"/api/scans/{scan_id}")).json()
                if detail["status"] == "completed" and detail["enrichment_status"] != "enriching":
                    break
                await asyncio.sleep(0.05)

            assert detail is not None
            assert detail["status"] == "completed", detail.get("error_message")
            assert detail["enrichment_status"] == "completed"
            assert detail["raw_bottle_count"] == 3
            # Duplicate BenRiach 10 dropped -> 2 unique bottles kept!
            assert detail["bottle_count"] == 2
            assert detail["enriched_count"] == 2
            assert len(detail["detected_bottles"]) == 2

            b0, b1 = detail["detected_bottles"]
            assert b0["crop_index"] == 0
            assert b0["abv"] == 43.0
            assert b0["region"] == "Speyside"
            assert b0["cask_type"] == "Bourbon, Sherry & Virgin Oak"
            assert b0["tasting_notes"] and "Orchard fruit" in b0["tasting_notes"]
            assert b0["price_range"] == "₹4,400 – ₹5,500"
            assert b0["low_confidence"] is False

            assert b1["crop_index"] == 2
            assert b1["low_confidence"] is True
            assert b1["abv"] == 48.0
            assert b1["region"] == "Islay"
            assert b1["price_range"] == "₹5,100 – ₹6,400"

            # Matches: BenRiach 10 exact/likely + Lagavulin 8 vs 16 near_miss
            assert (detail["exact_match_count"] + detail["likely_match_count"]) == 1
            assert detail["near_miss_count"] == 1
            near = next(m for m in detail["matches"] if m["match_type"] == "near_miss")
            assert "8 yr detected vs 16 yr wanted" in (near["variant_diff"] or "")

            # Local rematch takes 0 extra YOLO calls and 0 extra Clairic calls!
            assert detector.calls == 1
            assert clairic_calls == 1
            rematched = (
                await client.post(
                    f"/api/scans/{scan_id}/rematch",
                    json={"wishlist_id": wl_id, "include_found": True},
                )
            ).json()
            assert detector.calls == 1
            assert clairic_calls == 1
            assert rematched["near_miss_count"] == 1


@pytest.mark.asyncio
async def test_sqlite_migration_upgrades_legacy_database(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE wishlists (id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, created_at DATETIME, updated_at DATETIME);
        CREATE TABLE wishlist_items (id TEXT PRIMARY KEY, wishlist_id TEXT NOT NULL, name TEXT NOT NULL, normalized_name TEXT NOT NULL, brand TEXT, category TEXT, target_price REAL, priority TEXT NOT NULL, status TEXT NOT NULL, notes TEXT, found_at DATETIME, created_at DATETIME, updated_at DATETIME);
        CREATE TABLE scans (id TEXT PRIMARY KEY, wishlist_id TEXT, original_filename TEXT NOT NULL, image_path TEXT NOT NULL, thumbnail_path TEXT NOT NULL, image_width INT NOT NULL, image_height INT NOT NULL, status TEXT NOT NULL, progress_pct INT NOT NULL, progress_message TEXT NOT NULL, tile_count INT NOT NULL, bottle_count INT NOT NULL, exact_match_count INT NOT NULL, likely_match_count INT NOT NULL, near_miss_count INT NOT NULL, model_used TEXT, processing_ms INT, error_message TEXT, created_at DATETIME, completed_at DATETIME);
        CREATE TABLE detected_bottles (id TEXT PRIMARY KEY, scan_id TEXT NOT NULL, canonical_name TEXT NOT NULL, brand TEXT, expression TEXT, age_or_vintage TEXT, category TEXT, raw_visible_text TEXT, visual_cues TEXT, confidence REAL NOT NULL, curved_or_occluded BOOLEAN NOT NULL, refined_via_crop BOOLEAN NOT NULL, box_ymin INT NOT NULL, box_xmin INT NOT NULL, box_ymax INT NOT NULL, box_xmax INT NOT NULL, crop_path TEXT, created_at DATETIME);
        CREATE TABLE scan_matches (id TEXT PRIMARY KEY, scan_id TEXT NOT NULL, detected_bottle_id TEXT NOT NULL, wishlist_item_id TEXT NOT NULL, match_type TEXT NOT NULL, confidence REAL NOT NULL, fuzzy_score REAL NOT NULL, reason TEXT NOT NULL, variant_diff TEXT, created_at DATETIME);
        """
    )
    conn.commit()
    conn.close()

    engine, session_factory = create_engine_and_sessionmaker(f"sqlite+aiosqlite:///{db_file}")
    try:
        await init_db(engine, session_factory, seed_default_wishlist=True)
    finally:
        await engine.dispose()

    verify = sqlite3.connect(db_file)
    tables = {row[0] for row in verify.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    scan_cols = {row[1] for row in verify.execute("PRAGMA table_info(scans)").fetchall()}
    bottle_cols = {row[1] for row in verify.execute("PRAGMA table_info(detected_bottles)").fetchall()}
    match_cols = {row[1] for row in verify.execute("PRAGMA table_info(scan_matches)").fetchall()}
    verify.close()

    assert "bottle_catalog" in tables
    assert {
        "raw_bottle_count",
        "enrichment_status",
        "enriched_count",
        "provider",
        "yolo_latency_ms",
        "clairic_latency_ms",
        "vlm_passes",
        "vlm_input_tokens",
        "vlm_image_tokens",
        "vlm_truncated",
    } <= scan_cols
    assert {
        "abv",
        "crop_index",
        "tile_index",
        "low_confidence",
        "p_null",
        "enrichment_status",
        "distillery",
        "region",
        "country",
        "cask_type",
        "tasting_notes",
        "avg_price_usd",
        "price_range",
        "enrichment_source",
        "enrichment_url",
    } <= bottle_cols
    assert {"p_null", "spotted_age", "tile_index"} <= match_cols


def test_inr_formatting_and_price_range_normalization() -> None:
    # Indian digit grouping
    assert _format_inr_amount(950) == "₹950"
    assert _format_inr_amount(4800) == "₹4,800"
    assert _format_inr_amount(125000) == "₹1,25,000"
    assert _format_inr_amount(1250000) == "₹12,50,000"

    # Rounding thresholds
    assert _round_inr(40) == 100
    assert _round_inr(960) == 950
    assert _round_inr(12420) == 12400

    # USD range conversion (with & without commas)
    assert _normalize_price_range_to_inr("$65–$85", 75.0) == "₹5,500 – ₹7,200"
    assert _normalize_price_range_to_inr("$1,200 - $1,500", 1350.0) == "₹1,02,000 – ₹1,27,500"
    assert _normalize_price_range_to_inr("USD 50–60", None) == "₹4,200 – ₹5,100"

    # GBP auction range conversion
    assert _normalize_price_range_to_inr("£75–£165 auction avg", 146.05) == "₹8,100 – ₹17,800 auction"
    assert _normalize_price_range_to_inr("~£115 auction avg", 146.05) == "~₹12,400 auction"
    assert _normalize_price_range_to_inr("£1,200–£1,500", None) == "₹1,29,600 – ₹1,62,000"

    # Existing INR passthrough & spacing / Indian grouping normalization
    assert _normalize_price_range_to_inr("₹4,200-₹5,200", 55.0) == "₹4,200 – ₹5,200"
    assert _normalize_price_range_to_inr("INR 125000 - 150000", None) == "₹1,25,000 – ₹1,50,000"
    assert _normalize_price_range_to_inr("₹4,800", None) == "₹4,800"
    assert _normalize_price_range_to_inr("~₹4,800", None) == "~₹4,800"

    # avg_price_usd fallback & empty input
    assert _normalize_price_range_to_inr(None, 56.5) == "~₹4,800"
    assert _normalize_price_range_to_inr("", 100.0) == "~₹8,500"
    assert _normalize_price_range_to_inr(None, None) is None

    # Gemini item parser guarantees INR output even if the model replies in USD
    parsed = BottleEnrichmentService._gemini_item_to_enriched(
        normalized_key="lagavulin 16",
        original_query_name="Lagavulin 16",
        item=GeminiBottleEnrichmentItem(
            query_name="Lagavulin 16",
            canonical_name="Lagavulin 16 Year Old",
            avg_price_usd=95.0,
            price_range="$85–$105",
            found=True,
        ),
    )
    assert parsed.avg_price_usd == 95.0
    assert parsed.price_range == "₹7,200 – ₹8,900"


@pytest.mark.asyncio
async def test_bottle_catalog_cache_normalizes_legacy_usd_and_gbp_to_inr(tmp_path: Path) -> None:
    engine, session_factory = create_engine_and_sessionmaker(f"sqlite+aiosqlite:///{tmp_path / 'legacy_cache.db'}")
    try:
        await init_db(engine, session_factory, seed_default_wishlist=False)
        async with session_factory() as session:
            session.add_all(
                [
                    BottleCatalog(
                        normalized_key=normalize_bottle_name("Ardbeg 10"),
                        canonical_name="Ardbeg 10 Year Old",
                        avg_price_usd=60.0,
                        price_range="$55–$65",
                        source="gemini",
                    ),
                    BottleCatalog(
                        normalized_key=normalize_bottle_name("Springbank 15"),
                        canonical_name="Springbank 15 Year Old",
                        avg_price_usd=190.5,
                        price_range="£120–£180 auction avg",
                        source="dramlog+whiskyhunter",
                    ),
                ]
            )
            await session.commit()

        svc = BottleEnrichmentService(
            settings=Settings(gemini_api_key="", enrichment_enabled=True),
        )
        async with session_factory() as session:
            cached = await svc.enrich_bottles(session, ["Ardbeg 10", "Springbank 15"])

        ardbeg = cached[normalize_bottle_name("Ardbeg 10")]
        springbank = cached[normalize_bottle_name("Springbank 15")]
        assert ardbeg.source == "cache (gemini)"
        assert ardbeg.price_range == "₹4,700 – ₹5,500"
        assert "$" not in (ardbeg.price_range or "")
        assert springbank.price_range == "₹13,000 – ₹19,400 auction"
        assert "£" not in (springbank.price_range or "")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_clairic_yolo_publishes_live_preview_boxes_over_sse(tmp_path: Path) -> None:
    # Sanity check ScanProgressEvent serialization omits preview_boxes when None
    plain_dict = ScanProgressEvent(
        scan_id="s-1",
        status="detecting",
        progress_pct=16,
        progress_message="Detecting…",
    ).to_dict()
    assert "preview_boxes" not in plain_dict

    expected_boxes = [
        [100, 120, 460, 260],
        [110, 310, 470, 450],
        [520, 140, 890, 290],
    ]
    detector = _FakeBottleDetector(
        [
            YoloBottleBox(crop_index=0, box_2d=expected_boxes[0], confidence=0.95),
            YoloBottleBox(crop_index=1, box_2d=expected_boxes[1], confidence=0.91),
            YoloBottleBox(crop_index=2, box_2d=expected_boxes[2], confidence=0.88),
        ]
    )

    def clairic_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {
                    "model": "clairic-27b",
                    "truncated": False,
                    "usage": {"passes": 4, "input_tokens": 900, "image_tokens": 240},
                    "answers": {
                        "crop_0_name": {"value": "Lagavulin 16", "p_null": 0.01},
                        "crop_1_name": {"value": "Ardbeg 10", "p_null": 0.02},
                        "crop_2_name": {"value": "Talisker 10", "p_null": 0.03},
                    },
                },
            },
        )

    clairic_client = ClairicVLMClient(
        account_id="acct-sse",
        api_token="tok-sse",
        crop_batch_size=8,
        transport=httpx.MockTransport(clairic_handler),
    )

    upload_dir = tmp_path / "uploads"
    scan_id = "scan-preview-sse"
    (upload_dir / scan_id).mkdir(parents=True, exist_ok=True)
    img_rel = f"{scan_id}/shelf.jpg"
    (upload_dir / img_rel).write_bytes(_make_shelf_jpeg())

    engine, session_factory = create_engine_and_sessionmaker(f"sqlite+aiosqlite:///{tmp_path / 'sse.db'}")
    try:
        await init_db(engine, session_factory, seed_default_wishlist=False)
        async with session_factory() as session:
            session.add(
                Scan(
                    id=scan_id,
                    wishlist_id=None,
                    original_filename="shelf.jpg",
                    image_path=img_rel,
                    thumbnail_path=img_rel,
                    image_width=2000,
                    image_height=1400,
                    status="queued",
                    progress_pct=2,
                    progress_message="Queued",
                )
            )
            await session.commit()

        worker = ScanWorker(
            session_factory=session_factory,
            settings=Settings(
                vlm_provider="clairic_yolo",
                cloudflare_account_id="acct-sse",
                cloudflare_api_token="tok-sse",
                enrichment_enabled=False,
            ),
            upload_dir=upload_dir,
            clairic_client=clairic_client,
            bottle_detector=detector,
        )

        queue = worker.event_hub.subscribe(scan_id)
        try:
            await worker.process_scan(scan_id)
            events: list[dict[str, object]] = []
            while not queue.empty():
                events.append(queue.get_nowait())
        finally:
            worker.event_hub.unsubscribe(scan_id, queue)

        by_status = {ev["status"]: ev for ev in events}
        assert [ev["status"] for ev in events] == ["detecting", "refining", "matching", "completed"]
        assert "preview_boxes" not in by_status["detecting"]
        assert by_status["refining"]["preview_boxes"] == expected_boxes
        assert by_status["matching"]["preview_boxes"] == expected_boxes
        assert "preview_boxes" not in by_status["completed"]
    finally:
        await engine.dispose()
