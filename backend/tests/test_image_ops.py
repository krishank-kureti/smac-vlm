from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from PIL import Image

from app.services.image_ops import (
    ProjectedDetection,
    choose_tile_grid,
    deduplicate_detections,
    enhance_curved_label_crop,
    extract_bottle_crop,
    generate_shelf_tiles,
    normalize_uploaded_image,
    project_box_to_full_image,
)


def _make_jpeg_bytes(width: int, height: int, exif_orientation: int | None = None) -> bytes:
    img = Image.new("RGB", (width, height), color=(28, 22, 18))
    buf = io.BytesIO()
    if exif_orientation is not None:
        exif = img.getexif()
        exif[0x0112] = exif_orientation
        img.save(buf, format="JPEG", exif=exif)
    else:
        img.save(buf, format="JPEG")
    return buf.getvalue()


def test_normalize_uploaded_image_handles_exif_and_creates_thumb(tmp_path: Path) -> None:
    # 1200x800 with EXIF orientation 6 (90° CW) -> transposed to 800x1200
    raw = _make_jpeg_bytes(1200, 800, exif_orientation=6)
    res = normalize_uploaded_image(raw, tmp_path, "scan-exif")

    assert res.width == 800
    assert res.height == 1200
    assert (tmp_path / res.image_rel_path).exists()
    assert (tmp_path / res.thumbnail_rel_path).exists()

    with Image.open(tmp_path / res.thumbnail_rel_path) as thumb:
        assert thumb.width == 480
        assert thumb.height == 720


def test_generate_shelf_tiles_small_vs_wide_shelf() -> None:
    small = Image.new("RGB", (900, 700), (30, 30, 30))
    small_tiles = generate_shelf_tiles(small, max_tiles=6, overlap=0.18)
    assert len(small_tiles) == 1
    assert (small_tiles[0].ymin, small_tiles[0].xmin, small_tiles[0].ymax, small_tiles[0].xmax) == (
        0,
        0,
        1000,
        1000,
    )

    wide = Image.new("RGB", (3200, 1800), (30, 30, 30))
    assert choose_tile_grid(3200, 1800, max_tiles=6) == (2, 3)
    wide_tiles = generate_shelf_tiles(wide, max_tiles=6, overlap=0.18)
    assert len(wide_tiles) == 6
    # Verify overlapping horizontal boundaries between tile 0 and tile 1
    assert wide_tiles[0].xmax > wide_tiles[1].xmin
    # Verify full coverage from 0 to 1000 on both axes
    assert min(t.xmin for t in wide_tiles) == 0
    assert max(t.xmax for t in wide_tiles) == 1000
    assert min(t.ymin for t in wide_tiles) == 0
    assert max(t.ymax for t in wide_tiles) == 1000


def test_project_box_to_full_image_accuracy() -> None:
    wide = Image.new("RGB", (2400, 1600), (40, 40, 40))
    tiles = generate_shelf_tiles(wide, max_tiles=4, overlap=0.20)
    # Bottom-right tile
    br = tiles[-1]
    projected = project_box_to_full_image([500, 500, 1000, 1000], br)
    expected_y0 = round(br.ymin + 0.5 * (br.ymax - br.ymin))
    expected_x0 = round(br.xmin + 0.5 * (br.xmax - br.xmin))
    assert projected == [expected_y0, expected_x0, br.ymax, br.xmax]


def test_deduplicate_detections_prefers_unclipped_and_merges_fields() -> None:
    clipped = ProjectedDetection(
        canonical_name="Lagavulin 16",
        brand="Lagavulin",
        expression=None,
        age_or_vintage="16",
        category="scotch",
        raw_visible_text="...GAVULIN 16",
        visual_cues="Dark green glass, cream label",
        confidence=0.92,
        curved_or_occluded=True,
        box_2d=[200, 310, 620, 410],
        clipped_at_tile_edge=True,
    )
    unclipped = ProjectedDetection(
        canonical_name="Lagavulin 16 Year Old",
        brand="Lagavulin",
        expression="Islay Single Malt",
        age_or_vintage="16",
        category="scotch",
        raw_visible_text="LAGAVULIN 16",
        visual_cues=None,
        confidence=0.88,
        curved_or_occluded=False,
        box_2d=[198, 305, 622, 415],
        clipped_at_tile_edge=False,
    )
    distinct = ProjectedDetection(
        canonical_name="Blanton's Single Barrel",
        brand="Blanton's",
        expression="Single Barrel",
        age_or_vintage=None,
        category="bourbon",
        raw_visible_text="BLANTON'S",
        visual_cues="Horse stopper",
        confidence=0.91,
        curved_or_occluded=True,
        box_2d=[200, 500, 600, 620],
        clipped_at_tile_edge=False,
    )

    merged = deduplicate_detections([clipped, unclipped, distinct])
    assert len(merged) == 2
    lag = next(d for d in merged if "Lagavulin" in d.canonical_name)
    assert lag.canonical_name == "Lagavulin 16 Year Old"
    assert lag.visual_cues == "Dark green glass, cream label"
    assert lag.confidence > 0.92  # boosted by cross-tile agreement


def test_extract_and_enhance_curved_label_crop() -> None:
    # Dark bottle with bright specular highlight stripe + low-contrast embossed lettering band
    arr = np.full((600, 400, 3), 24, dtype=np.uint8)
    arr[200:380, 140:260] = 58  # dark foil label region
    arr[220:360, 195:205] = 250  # bright glass specular reflection
    img = Image.fromarray(arr, mode="RGB")

    crop = extract_bottle_crop(img, [250, 300, 750, 700])
    enhanced = enhance_curved_label_crop(crop)

    assert enhanced.mode == "RGB"
    assert enhanced.size == crop.size
    # Enhanced crop lifts dark-glass label luminance compared to raw dark crop
    assert float(np.mean(np.asarray(enhanced))) > float(np.mean(np.asarray(crop)))
