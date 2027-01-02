from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps
from rapidfuzz import fuzz

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:
    pass


MAX_STORED_LONG_EDGE = 3840
THUMBNAIL_MAX_WIDTH = 480
MAX_TILE_LONG_EDGE = 1920


@dataclass(slots=True)
class NormalizedImageResult:
    width: int
    height: int
    image_rel_path: str
    thumbnail_rel_path: str
    image: Image.Image


@dataclass(slots=True)
class TileSpec:
    index: int
    total: int
    ymin: int  # 0..1000 in full image
    xmin: int
    ymax: int
    xmax: int
    crop_box_px: tuple[int, int, int, int]  # (left, upper, right, lower)
    jpeg_bytes: bytes
    # Which edges of this tile are internal shared boundaries (not outer image edges)
    has_top_neighbor: bool
    has_left_neighbor: bool
    has_bottom_neighbor: bool
    has_right_neighbor: bool


@dataclass(slots=True)
class ProjectedDetection:
    canonical_name: str
    brand: str | None
    expression: str | None
    age_or_vintage: str | None
    category: str | None
    raw_visible_text: str | None
    visual_cues: str | None
    confidence: float
    curved_or_occluded: bool
    box_2d: list[int]  # [ymin, xmin, ymax, xmax] in 0..1000 full-image coords
    clipped_at_tile_edge: bool = False
    refined_via_crop: bool = False


def image_to_jpeg_bytes(img: Image.Image, quality: int = 90) -> bytes:
    buf = io.BytesIO()
    rgb = img if img.mode == "RGB" else img.convert("RGB")
    rgb.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def extract_yolo_bottle_crop(
    img: Image.Image,
    box_2d: list[int],
    padding: float = 0.05,
    max_height: int = 512,
) -> Image.Image:
    """
    Crop a YOLO-detected bottle from the high-res shelf image with ~5% padding margin,
    then resize proportionally so height <= max_height (keeping Clairic image tokens low).
    """
    w, h = img.size
    y0, x0, y1, x1 = clamp_box(box_2d)

    px_y0 = (y0 / 1000.0) * h
    px_x0 = (x0 / 1000.0) * w
    px_y1 = (y1 / 1000.0) * h
    px_x1 = (x1 / 1000.0) * w

    bw = max(8.0, px_x1 - px_x0)
    bh = max(8.0, px_y1 - px_y0)

    left = max(0, int(round(px_x0 - bw * padding)))
    right = min(w, int(round(px_x1 + bw * padding)))
    top = max(0, int(round(px_y0 - bh * padding)))
    bottom = min(h, int(round(px_y1 + bh * padding)))

    if right <= left:
        right = min(w, left + 1)
    if bottom <= top:
        bottom = min(h, top + 1)

    crop = img.crop((left, top, right, bottom)).convert("RGB")
    cw, ch = crop.size
    if ch > max_height:
        scale = max_height / ch
        crop = crop.resize(
            (max(16, round(cw * scale)), max_height),
            Image.Resampling.LANCZOS,
        )
    elif cw > max_height:
        scale = max_height / cw
        crop = crop.resize(
            (max_height, max(16, round(ch * scale))),
            Image.Resampling.LANCZOS,
        )
    return crop


def enhance_crop_clahe_for_clairic(
    crop: Image.Image,
    quality: int = 85,
    max_bytes: int = 3_800_000,
) -> tuple[bytes, int, int]:
    """
    Apply gentle luminance-channel CLAHE glare/contrast enhancement to a bottle crop
    and encode as inline JPEG bytes for Cloudflare Clairic.
    """
    rgb = crop.convert("RGB")
    try:
        import cv2

        arr_rgb = np.asarray(rgb, dtype=np.uint8)
        lab = cv2.cvtColor(arr_rgb, cv2.COLOR_RGB2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        l_enhanced = clahe.apply(l_ch)
        merged_lab = cv2.merge((l_enhanced, a_ch, b_ch))
        enhanced_rgb = cv2.cvtColor(merged_lab, cv2.COLOR_LAB2RGB)
        enhanced = Image.fromarray(enhanced_rgb, mode="RGB").filter(
            ImageFilter.UnsharpMask(radius=1.0, percent=115, threshold=3)
        )
    except Exception:
        enhanced = enhance_curved_label_crop(rgb)

    w, h = enhanced.size
    encoded = image_to_jpeg_bytes(enhanced, quality=quality)
    cur_q = quality
    while len(encoded) > max_bytes and cur_q > 55:
        cur_q -= 10
        encoded = image_to_jpeg_bytes(enhanced, quality=cur_q)
    return encoded, w, h


def estimate_clairic_image_tokens(width: int, height: int) -> int:
    """Clairic rounds each side to a multiple of 32px, counts 1 token per 32x32 patch + 2 markers."""
    w_eff, h_eff = width, height
    area = max(1, w_eff * h_eff)
    if area < 65_536:
        scale = (65_536 / area) ** 0.5
        w_eff = round(w_eff * scale)
        h_eff = round(h_eff * scale)
    blocks_w = max(1, (w_eff + 31) // 32)
    blocks_h = max(1, (h_eff + 31) // 32)
    return (blocks_w * blocks_h) + 2


def normalize_uploaded_image(
    raw_bytes: bytes,
    upload_root: Path,
    scan_id: str,
) -> NormalizedImageResult:
    """Decode JPEG/PNG/WebP/HEIC, apply EXIF orientation, cap resolution, and save working image + thumbnail."""
    scan_dir = upload_root / scan_id
    scan_dir.mkdir(parents=True, exist_ok=True)

    with Image.open(io.BytesIO(raw_bytes)) as opened:
        img = ImageOps.exif_transpose(opened)
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[-1])
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")
        else:
            img = img.copy()

    w, h = img.size
    long_edge = max(w, h)
    if long_edge > MAX_STORED_LONG_EDGE:
        scale = MAX_STORED_LONG_EDGE / long_edge
        img = img.resize(
            (max(1, round(w * scale)), max(1, round(h * scale))),
            Image.Resampling.LANCZOS,
        )
        w, h = img.size

    image_rel = f"{scan_id}/original.jpg"
    thumb_rel = f"{scan_id}/thumb.jpg"

    img.save(upload_root / image_rel, format="JPEG", quality=92, optimize=True)

    thumb = img.copy()
    if w > THUMBNAIL_MAX_WIDTH:
        thumb_h = max(1, round(h * (THUMBNAIL_MAX_WIDTH / w)))
        thumb = thumb.resize((THUMBNAIL_MAX_WIDTH, thumb_h), Image.Resampling.LANCZOS)
    thumb.save(upload_root / thumb_rel, format="JPEG", quality=82, optimize=True)

    return NormalizedImageResult(
        width=w,
        height=h,
        image_rel_path=image_rel,
        thumbnail_rel_path=thumb_rel,
        image=img,
    )


def _overlapping_intervals(dim: int, count: int, overlap: float) -> list[tuple[int, int]]:
    if count <= 1:
        return [(0, dim)]
    overlap = max(0.05, min(0.4, overlap))
    tile_size = dim / (count - (count - 1) * overlap)
    step = tile_size * (1.0 - overlap)
    intervals: list[tuple[int, int]] = []
    for i in range(count):
        start = 0 if i == 0 else int(round(i * step))
        end = dim if i == count - 1 else int(round(i * step + tile_size))
        intervals.append((max(0, start), min(dim, end)))
    return intervals


def choose_tile_grid(width: int, height: int, max_tiles: int = 6) -> tuple[int, int]:
    """Choose (rows, cols) tailored for crowded multi-bottle shelf photos."""
    if max_tiles <= 1 or max(width, height) < 1400:
        return (1, 1)

    aspect = width / max(1, height)
    if aspect >= 1.65:
        cols = 3
        rows = 2 if height >= 1100 else 1
    elif aspect >= 1.15:
        cols = 2
        rows = 2 if height >= 1100 else 1
    elif aspect >= 0.85:
        cols = 2
        rows = 2
    else:
        cols = 2 if width >= 1100 else 1
        rows = 3 if aspect <= 0.62 else 2

    while rows * cols > max_tiles:
        if cols >= rows and cols > 1:
            cols -= 1
        elif rows > 1:
            rows -= 1
        else:
            break

    return (rows, cols)


def generate_shelf_tiles(
    img: Image.Image,
    max_tiles: int = 6,
    overlap: float = 0.18,
) -> list[TileSpec]:
    """Split high-res shelf photos into overlapping tiles so small curved labels stay legible."""
    w, h = img.size
    rows, cols = choose_tile_grid(w, h, max_tiles=max_tiles)
    y_spans = _overlapping_intervals(h, rows, overlap)
    x_spans = _overlapping_intervals(w, cols, overlap)

    total = rows * cols
    tiles: list[TileSpec] = []
    idx = 0

    for r_idx, (y0, y1) in enumerate(y_spans):
        for c_idx, (x0, x1) in enumerate(x_spans):
            crop = img.crop((x0, y0, x1, y1))
            cw, ch = crop.size
            if max(cw, ch) > MAX_TILE_LONG_EDGE:
                scale = MAX_TILE_LONG_EDGE / max(cw, ch)
                crop = crop.resize(
                    (max(1, round(cw * scale)), max(1, round(ch * scale))),
                    Image.Resampling.LANCZOS,
                )

            tiles.append(
                TileSpec(
                    index=idx,
                    total=total,
                    ymin=int(round((y0 / h) * 1000)),
                    xmin=int(round((x0 / w) * 1000)),
                    ymax=int(round((y1 / h) * 1000)),
                    xmax=int(round((x1 / w) * 1000)),
                    crop_box_px=(x0, y0, x1, y1),
                    jpeg_bytes=image_to_jpeg_bytes(crop, quality=90),
                    has_top_neighbor=r_idx > 0,
                    has_left_neighbor=c_idx > 0,
                    has_bottom_neighbor=r_idx < rows - 1,
                    has_right_neighbor=c_idx < cols - 1,
                )
            )
            idx += 1

    return tiles


def clamp_box(box_2d: list[int]) -> list[int]:
    if len(box_2d) != 4:
        return [0, 0, 1000, 1000]
    y0, x0, y1, x1 = (int(round(v)) for v in box_2d)
    if y0 > y1:
        y0, y1 = y1, y0
    if x0 > x1:
        x0, x1 = x1, x0
    y0 = max(0, min(999, y0))
    x0 = max(0, min(999, x0))
    y1 = max(y0 + 1, min(1000, y1))
    x1 = max(x0 + 1, min(1000, x1))
    return [y0, x0, y1, x1]


def is_clipped_at_internal_edge(local_box: list[int], tile: TileSpec, margin: int = 18) -> bool:
    y0, x0, y1, x1 = clamp_box(local_box)
    if tile.has_top_neighbor and y0 <= margin:
        return True
    if tile.has_left_neighbor and x0 <= margin:
        return True
    if tile.has_bottom_neighbor and y1 >= 1000 - margin:
        return True
    if tile.has_right_neighbor and x1 >= 1000 - margin:
        return True
    return False


def project_box_to_full_image(local_box: list[int], tile: TileSpec) -> list[int]:
    """Convert tile-local [ymin, xmin, ymax, xmax] (0..1000) into full-image 0..1000 coordinates."""
    ly0, lx0, ly1, lx1 = clamp_box(local_box)
    tile_h = tile.ymax - tile.ymin
    tile_w = tile.xmax - tile.xmin
    fy0 = tile.ymin + (ly0 / 1000.0) * tile_h
    fx0 = tile.xmin + (lx0 / 1000.0) * tile_w
    fy1 = tile.ymin + (ly1 / 1000.0) * tile_h
    fx1 = tile.xmin + (lx1 / 1000.0) * tile_w
    return clamp_box([round(fy0), round(fx0), round(fy1), round(fx1)])


def box_area(box: list[int]) -> float:
    return float(max(0, box[2] - box[0]) * max(0, box[3] - box[1]))


def box_intersection(a: list[int], b: list[int]) -> float:
    iy0 = max(a[0], b[0])
    ix0 = max(a[1], b[1])
    iy1 = min(a[2], b[2])
    ix1 = min(a[3], b[3])
    if iy1 <= iy0 or ix1 <= ix0:
        return 0.0
    return float((iy1 - iy0) * (ix1 - ix0))


def box_iou(a: list[int], b: list[int]) -> float:
    inter = box_intersection(a, b)
    if inter <= 0.0:
        return 0.0
    union = box_area(a) + box_area(b) - inter
    return inter / union if union > 0 else 0.0


def box_containment(a: list[int], b: list[int]) -> float:
    inter = box_intersection(a, b)
    min_area = min(box_area(a), box_area(b))
    return inter / min_area if min_area > 0 else 0.0


def deduplicate_detections(detections: list[ProjectedDetection]) -> list[ProjectedDetection]:
    """Merge overlapping cross-tile detections while preferring unclipped, higher-confidence reads."""
    if len(detections) <= 1:
        return list(detections)

    def sort_key(det: ProjectedDetection) -> tuple[int, float, int]:
        unclipped = 0 if det.clipped_at_tile_edge else 1
        richness = sum(
            1
            for field in (
                det.brand,
                det.expression,
                det.age_or_vintage,
                det.raw_visible_text,
                det.visual_cues,
            )
            if field
        )
        return (unclipped, det.confidence, richness)

    ordered = sorted(detections, key=sort_key, reverse=True)
    kept: list[ProjectedDetection] = []

    for cand in ordered:
        merged = False
        for existing in kept:
            iou = box_iou(existing.box_2d, cand.box_2d)
            contain = box_containment(existing.box_2d, cand.box_2d)
            name_sim = fuzz.token_set_ratio(
                existing.canonical_name.lower(), cand.canonical_name.lower()
            )

            # Centers proximity check for partially-clipped overlap across tile boundaries
            ay_c = (existing.box_2d[0] + existing.box_2d[2]) / 2.0
            ax_c = (existing.box_2d[1] + existing.box_2d[3]) / 2.0
            by_c = (cand.box_2d[0] + cand.box_2d[2]) / 2.0
            bx_c = (cand.box_2d[1] + cand.box_2d[3]) / 2.0
            avg_w = max(1.0, ((existing.box_2d[3] - existing.box_2d[1]) + (cand.box_2d[3] - cand.box_2d[1])) / 2.0)
            avg_h = max(1.0, ((existing.box_2d[2] - existing.box_2d[0]) + (cand.box_2d[2] - cand.box_2d[0])) / 2.0)
            centers_close = abs(ax_c - bx_c) <= 0.4 * avg_w and abs(ay_c - by_c) <= 0.35 * avg_h

            is_same = (
                iou >= 0.42
                or (contain >= 0.72 and (name_sim >= 55 or centers_close))
                or (iou >= 0.25 and name_sim >= 82)
            )
            if is_same:
                # Enrich kept record with any missing detail captured by the overlapping tile
                if not existing.brand and cand.brand:
                    existing.brand = cand.brand
                if not existing.expression and cand.expression:
                    existing.expression = cand.expression
                if not existing.age_or_vintage and cand.age_or_vintage:
                    existing.age_or_vintage = cand.age_or_vintage
                if not existing.category and cand.category:
                    existing.category = cand.category
                if cand.raw_visible_text and (
                    not existing.raw_visible_text
                    or len(cand.raw_visible_text) > len(existing.raw_visible_text)
                ):
                    existing.raw_visible_text = cand.raw_visible_text
                if cand.visual_cues and (
                    not existing.visual_cues
                    or len(cand.visual_cues) > len(existing.visual_cues)
                ):
                    existing.visual_cues = cand.visual_cues
                if name_sim >= 80:
                    existing.confidence = min(0.99, max(existing.confidence, cand.confidence) + 0.03)
                merged = True
                break

        if not merged:
            kept.append(cand)

    # Sort left-to-right, top-to-bottom by shelf row bands for clean reading order
    kept.sort(key=lambda d: (d.box_2d[0] // 140, d.box_2d[1]))
    return kept


def extract_bottle_crop(
    img: Image.Image,
    box_2d: list[int],
    padding_x: float = 0.14,
    padding_top: float = 0.14,
    padding_bottom: float = 0.16,
) -> Image.Image:
    """Crop full-resolution bottle with margin for neck labels, caps/wax, and shelf tags."""
    w, h = img.size
    y0, x0, y1, x1 = clamp_box(box_2d)

    px_y0 = (y0 / 1000.0) * h
    px_x0 = (x0 / 1000.0) * w
    px_y1 = (y1 / 1000.0) * h
    px_x1 = (x1 / 1000.0) * w

    bw = max(12.0, px_x1 - px_x0)
    bh = max(12.0, px_y1 - px_y0)

    left = max(0, int(round(px_x0 - bw * padding_x)))
    right = min(w, int(round(px_x1 + bw * padding_x)))
    top = max(0, int(round(px_y0 - bh * padding_top)))
    bottom = min(h, int(round(px_y1 + bh * padding_bottom)))

    if right <= left:
        right = min(w, left + 1)
    if bottom <= top:
        bottom = min(h, top + 1)

    crop = img.crop((left, top, right, bottom))
    cw, ch = crop.size
    min_side = min(cw, ch)
    max_side = max(cw, ch)

    if min_side < 320 and max_side < 1024:
        scale = min(320 / max(1, min_side), 1024 / max(1, max_side))
        crop = crop.resize(
            (max(1, round(cw * scale)), max(1, round(ch * scale))),
            Image.Resampling.BICUBIC,
        )
    elif max_side > 1280:
        scale = 1280 / max_side
        crop = crop.resize(
            (max(1, round(cw * scale)), max(1, round(ch * scale))),
            Image.Resampling.LANCZOS,
        )

    return crop


def enhance_curved_label_crop(crop: Image.Image) -> Image.Image:
    """
    Create a glare-mitigated, high-local-contrast companion crop for curved dark-glass
    and metallic-foil liquor/wine labels.
    Operates on YCbCr luminance only so label colors remain faithful while curved edge
    typography and low-contrast embossed lettering pop out clearly.
    """
    ycbcr = crop.convert("YCbCr")
    arr = np.asarray(ycbcr, dtype=np.float32)
    y = arr[:, :, 0]

    # Use 95th percentile as highlight ceiling so narrow bright specular glass glare
    # does not crush dark whiskey/wine labels into the bottom of the dynamic range.
    lo = float(np.percentile(y, 1.0)) * 0.5
    hi = max(float(np.percentile(y, 95.0)), lo + 24.0)
    y_norm = np.clip((y - lo) / (hi - lo), 0.0, 1.0)

    # Adaptive shadow lift: stronger lift for dark-glass bottles, milder for bright wine labels
    median_luma = float(np.median(y))
    gamma = 0.72 if median_luma < 110.0 else 0.88
    y_lifted = np.power(y_norm, gamma)

    out = arr.copy()
    out[:, :, 0] = np.clip(y_lifted * 255.0, 0.0, 255.0)
    enhanced = Image.fromarray(out.astype(np.uint8), mode="YCbCr").convert("RGB")
    enhanced = enhanced.filter(ImageFilter.UnsharpMask(radius=1.6, percent=150, threshold=2))
    return enhanced
