from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
import json
import logging
import re
import time
from typing import Any, Literal, Protocol

from google import genai
from google.genai import types
import httpx
from pydantic import BaseModel, Field

from app.services.image_ops import estimate_clairic_image_tokens
from app.services.matcher import CandidatePair

logger = logging.getLogger(__name__)


# --- Structured Output Schemas for Gemini ---


class RawBottleDetection(BaseModel):
    canonical_name: str = Field(
        description=(
            "Best full identifiable bottle name combining producer, expression, and age/vintage "
            "(e.g. 'Lagavulin 16 Year Old', 'Blanton\\'s Single Barrel Bourbon', 'Caymus Cabernet Sauvignon 2021'). "
            "If only partial name is certain, state the most specific accurate name without inventing an unverified age."
        )
    )
    brand: str | None = Field(
        default=None,
        description="Producer, distillery, or winery name (e.g. 'Lagavulin', 'Buffalo Trace', 'Macallan').",
    )
    expression: str | None = Field(
        default=None,
        description="Specific bottling, cask, style, or varietal (e.g. 'Double Cask', 'Single Barrel', 'Reposado').",
    )
    age_or_vintage: str | None = Field(
        default=None,
        description="Age statement (e.g. '12', '16') or wine vintage year (e.g. '2021'), if visible or certain.",
    )
    category: str | None = Field(
        default=None,
        description="Broad category: bourbon, scotch, whiskey, rye, wine, champagne, tequila, mezcal, gin, rum, vodka, cognac, liqueur, beer, or other.",
    )
    raw_visible_text: str | None = Field(
        default=None,
        description=(
            "Exact text characters visibly legible on the curved front/neck label or shelf tag underneath, "
            "using '...' where letters wrap around the cylinder or are occluded (e.g. '...GAVULIN 16...')."
        ),
    )
    visual_cues: str | None = Field(
        default=None,
        description="Concise (<=10 words) visual cues if helpful: wax seal, stopper, foil color, crest, shelf tag.",
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Calibrated confidence 0.0-1.0 in canonical_name. Lower (<0.75) if curved/blurry/ambiguous.",
    )
    curved_or_occluded: bool = Field(
        default=False,
        description="True if label curvature, specular glare, angle, or adjacent bottles obscure parts of the name.",
    )
    box_2d: list[int] = Field(
        min_length=4,
        max_length=4,
        description="Tight bounding box around the bottle in [ymin, xmin, ymax, xmax] normalized to 0-1000.",
    )


class TileDetectionOutput(BaseModel):
    bottles: list[RawBottleDetection] = Field(default_factory=list)


class CropRefinementOutput(BaseModel):
    canonical_name: str = Field(
        description="Refined full bottle name after inspecting the zoomed original and glare-enhanced crops."
    )
    brand: str | None = None
    expression: str | None = None
    age_or_vintage: str | None = None
    category: str | None = None
    raw_visible_text: str | None = Field(
        default=None,
        description="Exact visible characters recovered from the curved front label, neck band, cap, or shelf tag.",
    )
    visual_cues: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    still_ambiguous: bool = Field(
        default=False,
        description="True if critical details like age/vintage remain unreadable even after zooming in.",
    )


class MatchVerificationDecision(BaseModel):
    detected_bottle_id: str
    wishlist_item_id: str
    match_type: Literal["exact", "likely", "near_miss", "none"]
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(
        description="Concise 1-sentence justification referencing visible curved text, bottle cues, or variant differences."
    )
    variant_diff: str | None = Field(
        default=None,
        description="Required when match_type is 'near_miss': concise difference (e.g. 'Age: 8 yr vs 16 yr' or 'Variant: Special Reserve vs Antique 107').",
    )


class MatchVerificationOutput(BaseModel):
    decisions: list[MatchVerificationDecision] = Field(default_factory=list)


class VLMClient(Protocol):
    @property
    def model_name(self) -> str: ...

    async def detect_bottles_in_tile(
        self,
        tile_jpeg: bytes,
        tile_index: int,
        total_tiles: int,
    ) -> list[RawBottleDetection]: ...

    async def refine_curved_bottle(
        self,
        original_crop_jpeg: bytes,
        enhanced_crop_jpeg: bytes,
        initial_name: str,
        initial_visible_text: str | None,
    ) -> CropRefinementOutput: ...

    async def verify_matches(
        self,
        candidates: list[CandidatePair],
    ) -> list[MatchVerificationDecision]: ...


TILE_DETECTION_PROMPT = """You are an expert spirits, whiskey, wine, and beverage sommelier performing fast, high-precision bottle extraction on a photo tile from a crowded bar or store shelf.

Your goal: Detect EVERY distinct liquor, wine, spirits, or beverage bottle/pack visible in this image tile.

CRITICAL INSTRUCTIONS FOR CURVED CYLINDRICAL LABELS & CROWDED SHELVES:
1. Scan systematically shelf-by-shelf, left-to-right.
2. DEDUPLICATE IDENTICAL ADJACENT FACINGS: If a shelf row has 5+ identical copies of the exact same bottle/pack side-by-side, emit ONLY 1-2 clearest front-facing representative detections for that SKU (do NOT repeat 10 identical entries). Cap at the 30 most distinct legible bottles in this tile.
3. Cylindrical curvature frequently hides the left and right edges of words (e.g. "...GAVULIN 16...", "...LANTON'S...", "...ENFIDDICH...").
   - Record exact visible characters in `raw_visible_text` (use '...' for curved/occluded edges).
   - Combine partial curved lettering with neck labels, wax dips, cap/stopper shapes, crests, label typography/colors, bottle silhouette, and any shelf price tag directly below to infer `canonical_name`.
4. Be STRICT about ages, vintages, proofs, and sub-expressions:
   - Never invent an age statement (12 vs 15 vs 18) or vintage year unless visible or uniquely implied.
   - If the label is curved, shadowed, glare-washed, or partially occluded, set `curved_or_occluded: true` and lower `confidence` honestly (<0.78) so our zoomed re-read stage inspects it.
5. Provide tight `box_2d` coordinates `[ymin, xmin, ymax, xmax]` normalized to `0..1000`. Keep `visual_cues` brief (<=10 words).
6. Ignore completely unreadable far-background silhouettes, reflections, glassware, or empty shelf gaps.
"""

CROP_REFINEMENT_PROMPT_TEMPLATE = """You are inspecting a zoomed-in crop of a single bottle from a crowded shelf to resolve curved cylindrical label text and glare.

You are given TWO images of the exact same bottle:
- Image 1: Original full-resolution crop (preserves true label colors, foil, wax, and cap cues).
- Image 2: Glare-reduced, high-local-contrast luminance-enhanced version of the same crop (reveals faint embossed or curved edge lettering).

Initial wide-shelf read:
- Initial name: {initial_name}
- Initial visible text: {initial_visible_text}

INSTRUCTIONS:
1. Examine BOTH images carefully — read the curved front label edge-to-edge, neck band/collar, cap/stopper, crest, and any shelf price tag at the bottom edge.
2. Correct any misread brand, expression, cask finish, proof, age statement, or wine vintage.
3. Do NOT fabricate an age statement or vintage that cannot be verified from the crops.
4. Return the most accurate `canonical_name`, structured fields, exact `raw_visible_text`, and calibrated `confidence`.
"""

MATCH_VERIFICATION_PROMPT_TEMPLATE = """You are a spirits and wine matching expert comparing bottles detected on a crowded shelf against a user's wishlist.

Evaluate each candidate pair below and classify `match_type` strictly:
- "exact": Same producer AND same core expression/age/vintage/style (ignore trivial wording differences like "The Macallan 12 Year Old" vs "Macallan 12", or "Blanton's Original Single Barrel Bourbon" vs "Blanton's Single Barrel").
- "likely": Curved/partially occluded label or strong visual cues make this very likely the wishlist bottle, OR the wishlist item is slightly broader (e.g. wishlist "Macallan 12", shelf shows "Macallan 12 Double Cask").
- "near_miss": Same producer/brand or bottle line, BUT a clearly different age statement, vintage year, proof/edition, cask finish, or style (e.g. detected "Lagavulin 8" vs wishlist "Lagavulin 16"; detected "Weller Special Reserve" vs wishlist "Weller Antique 107"; detected "Casamigos Blanco" vs wishlist "Casamigos Reposado"). You MUST populate `variant_diff` concisely (e.g. "Age: 8 yr vs 16 yr").
- "none": Different brand or unrelated bottle.

Candidate pairs JSON:
{candidates_json}

Return one decision per candidate pair using the exact `detected_bottle_id` and `wishlist_item_id` provided.
"""


def _thinking_config_for_model(model: str) -> types.ThinkingConfig | None:
    """Disable thinking budget on Gemini 2.5 models for lowest latency; omit on v1 models that reject thinking_level."""
    if "2.5" in model.lower():
        return types.ThinkingConfig(thinking_budget=0)
    return None


def _recover_partial_tile_output(raw_text: str) -> TileDetectionOutput | None:
    """Salvage complete bottle objects if a huge shelf response hits max_output_tokens mid-JSON."""
    idx = raw_text.find('"bottles"')
    if idx == -1:
        return None
    arr_start = raw_text.find("[", idx)
    if arr_start == -1:
        return None

    bottles: list[RawBottleDetection] = []
    in_string = False
    escape = False
    depth = 0
    obj_start = -1

    for pos in range(arr_start + 1, len(raw_text)):
        ch = raw_text[pos]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue

        if ch == '"':
            in_string = True
        elif ch == "{":
            if depth == 0:
                obj_start = pos
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and obj_start != -1:
                    chunk = raw_text[obj_start : pos + 1]
                    try:
                        bottles.append(RawBottleDetection.model_validate_json(chunk))
                    except Exception:
                        pass
                    obj_start = -1
        elif ch == "]" and depth == 0:
            break

    return TileDetectionOutput(bottles=bottles) if bottles else None


def _is_not_found_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("404", "not_found", "not found", "no longer available"))


def _is_transient_error(exc: Exception) -> bool:
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return True
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "503",
            "unavailable",
            "high demand",
            "429",
            "resource_exhausted",
            "quota",
            "timeout",
            "timed out",
            "deadline",
            "500",
            "internal",
            "overloaded",
        )
    )


def _is_fallback_worthy_error(exc: Exception) -> bool:
    return _is_not_found_error(exc) or _is_transient_error(exc)


class GeminiVLMClient:
    """Google Gemini API VLM client with bounded timeouts, minimal thinking, and automatic 503 model fallback."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        refine_model: str | None = None,
        fallback_models: list[str] | None = None,
        concurrency: int = 2,
        timeout_seconds: int = 45,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._refine_model = refine_model or model
        self._fallback_models = fallback_models or []
        self._timeout_seconds = max(15, timeout_seconds)
        self._active_model = model
        self._degraded_models: set[str] = set()
        self._unavailable_models: set[str] = set()

        # Fail fast on 503/timeout inside SDK so our model fallback chain switches immediately
        http_options = types.HttpOptions(
            timeout=self._timeout_seconds * 1000,
            retry_options=types.HttpRetryOptions(
                attempts=1,
            ),
        )
        self._client = genai.Client(api_key=api_key, http_options=http_options)
        self._semaphore = asyncio.Semaphore(max(1, concurrency))

    @property
    def model_name(self) -> str:
        return self._active_model

    def _candidate_models(self, preferred: str) -> list[str]:
        ordered: list[str] = []
        for m in [preferred, self._model, *self._fallback_models]:
            clean = m.strip()
            if clean and clean not in ordered and clean not in self._unavailable_models:
                ordered.append(clean)
        # Try healthy models first if a model repeatedly hit 503 during this scan
        healthy = [m for m in ordered if m not in self._degraded_models]
        degraded = [m for m in ordered if m in self._degraded_models]
        return healthy + degraded

    async def _call_single_model(
        self,
        *,
        model: str,
        contents: list[object],
        schema: type[BaseModel],
        media_resolution: types.MediaResolution | None,
        temperature: float,
        max_output_tokens: int,
        use_thinking_config: bool = True,
    ) -> BaseModel:
        config_kwargs: dict[str, object] = {
            "response_mime_type": "application/json",
            "response_schema": schema,
            "temperature": temperature,
            "max_output_tokens": max_output_tokens,
        }
        if media_resolution is not None:
            config_kwargs["media_resolution"] = media_resolution
        if use_thinking_config:
            tc = _thinking_config_for_model(model)
            if tc is not None:
                config_kwargs["thinking_config"] = tc

        config = types.GenerateContentConfig(**config_kwargs)

        response = await asyncio.wait_for(
            asyncio.to_thread(
                self._client.models.generate_content,
                model=model,
                contents=contents,
                config=config,
            ),
            timeout=self._timeout_seconds + 5.0,
        )
        text = response.text
        if not text:
            raise ValueError(f"Gemini ({model}) returned an empty response body.")
        try:
            return schema.model_validate_json(text)
        except Exception:
            if schema is TileDetectionOutput:
                recovered = _recover_partial_tile_output(text)
                if recovered is not None:
                    logger.warning(
                        "Gemini (%s) truncated JSON output; recovered %d complete bottles",
                        model,
                        len(recovered.bottles),
                    )
                    return recovered
            raise

    async def _generate_structured(
        self,
        *,
        preferred_model: str,
        contents: list[object],
        schema: type[BaseModel],
        media_resolution: types.MediaResolution | None = None,
        temperature: float = 0.1,
        max_output_tokens: int = 4096,
        op_label: str = "call",
    ) -> BaseModel:
        models_to_try = self._candidate_models(preferred_model)
        last_exc: Exception | None = None
        primary_transient_exc: Exception | None = None

        async with self._semaphore:
            for idx, model in enumerate(models_to_try):
                # Give the primary model 2 quick retries on brief 503 spikes before failing over
                max_attempts = 3 if idx == 0 else 2
                for attempt in range(max_attempts):
                    t0 = time.perf_counter()
                    try:
                        result = await self._call_single_model(
                            model=model,
                            contents=contents,
                            schema=schema,
                            media_resolution=media_resolution,
                            temperature=temperature,
                            max_output_tokens=max_output_tokens,
                            use_thinking_config=True,
                        )
                        self._active_model = model
                        self._degraded_models.discard(model)
                        logger.info(
                            "Gemini %s succeeded via %s in %.2fs",
                            op_label,
                            model,
                            time.perf_counter() - t0,
                        )
                        return result
                    except Exception as exc:
                        msg = str(exc).lower()
                        if "thinking" in msg and (
                            "400" in msg or "invalid" in msg or "not supported" in msg
                        ):
                            try:
                                result = await self._call_single_model(
                                    model=model,
                                    contents=contents,
                                    schema=schema,
                                    media_resolution=media_resolution,
                                    temperature=temperature,
                                    max_output_tokens=max_output_tokens,
                                    use_thinking_config=False,
                                )
                                self._active_model = model
                                self._degraded_models.discard(model)
                                logger.info(
                                    "Gemini %s succeeded via %s (no thinking_config) in %.2fs",
                                    op_label,
                                    model,
                                    time.perf_counter() - t0,
                                )
                                return result
                            except Exception as inner_exc:
                                exc = inner_exc

                        elapsed = time.perf_counter() - t0
                        if isinstance(exc, asyncio.TimeoutError):
                            exc = TimeoutError(
                                f"Gemini ({model}) timed out after {elapsed:.0f}s during {op_label}."
                            )
                        last_exc = exc

                        # Retired / nonexistent model -> skip immediately, never retry
                        if _is_not_found_error(exc):
                            self._unavailable_models.add(model)
                            logger.warning(
                                "Gemini model %s unavailable (404); skipping permanently",
                                model,
                            )
                            break

                        if _is_transient_error(exc):
                            if idx == 0 and primary_transient_exc is None:
                                primary_transient_exc = exc
                            if attempt < max_attempts - 1:
                                delay = 1.4 * (attempt + 1)
                                logger.warning(
                                    "Transient Gemini %s error on %s (attempt %d/%d, retrying in %.1fs): %s",
                                    op_label,
                                    model,
                                    attempt + 1,
                                    max_attempts,
                                    delay,
                                    str(exc)[:160],
                                )
                                await asyncio.sleep(delay)
                                continue
                            # Exhausted retries on this model -> mark degraded and try next fallback
                            self._degraded_models.add(model)
                            if idx < len(models_to_try) - 1:
                                logger.warning(
                                    "Gemini %s exhausted retries on %s; failing over to %s",
                                    op_label,
                                    model,
                                    models_to_try[idx + 1],
                                )
                            break

                        raise exc

        # Prefer surfacing the primary model's transient error over a secondary fallback 404
        err = primary_transient_exc or last_exc
        assert err is not None
        raise err

    async def detect_bottles_in_tile(
        self,
        tile_jpeg: bytes,
        tile_index: int,
        total_tiles: int,
    ) -> list[RawBottleDetection]:
        tile_note = (
            f"\nThis is tile {tile_index + 1} of {total_tiles} from a larger shelf photo. "
            "Detect all legible bottles in this tile; include bottles near tile edges only if at least half the bottle is visible."
            if total_tiles > 1
            else ""
        )
        image_part = types.Part.from_bytes(data=tile_jpeg, mime_type="image/jpeg")
        parsed = await self._generate_structured(
            preferred_model=self._model,
            contents=[image_part, TILE_DETECTION_PROMPT + tile_note],
            schema=TileDetectionOutput,
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            temperature=0.1,
            max_output_tokens=16384,
            op_label=f"tile {tile_index + 1}/{total_tiles}",
        )
        assert isinstance(parsed, TileDetectionOutput)
        return parsed.bottles

    async def refine_curved_bottle(
        self,
        original_crop_jpeg: bytes,
        enhanced_crop_jpeg: bytes,
        initial_name: str,
        initial_visible_text: str | None,
    ) -> CropRefinementOutput:
        orig_part = types.Part.from_bytes(data=original_crop_jpeg, mime_type="image/jpeg")
        enh_part = types.Part.from_bytes(data=enhanced_crop_jpeg, mime_type="image/jpeg")
        prompt = CROP_REFINEMENT_PROMPT_TEMPLATE.format(
            initial_name=initial_name,
            initial_visible_text=initial_visible_text or "(none captured)",
        )
        parsed = await self._generate_structured(
            preferred_model=self._refine_model,
            contents=[orig_part, enh_part, prompt],
            schema=CropRefinementOutput,
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            temperature=0.1,
            max_output_tokens=1024,
            op_label=f"crop refine ({initial_name[:28]})",
        )
        assert isinstance(parsed, CropRefinementOutput)
        return parsed

    async def verify_matches(
        self,
        candidates: list[CandidatePair],
    ) -> list[MatchVerificationDecision]:
        if not candidates:
            return []

        payload = [
            {
                "detected_bottle_id": c.bottle.id,
                "wishlist_item_id": c.wishlist_item.id,
                "detected_bottle": {
                    "canonical_name": c.bottle.canonical_name,
                    "brand": c.bottle.brand,
                    "expression": c.bottle.expression,
                    "age_or_vintage": c.bottle.age_or_vintage,
                    "category": c.bottle.category,
                    "raw_visible_text": c.bottle.raw_visible_text,
                    "visual_cues": c.bottle.visual_cues,
                    "confidence": c.bottle.confidence,
                    "curved_or_occluded": c.bottle.curved_or_occluded,
                },
                "wishlist_item": {
                    "name": c.wishlist_item.name,
                    "brand": c.wishlist_item.brand,
                    "category": c.wishlist_item.category,
                    "notes": c.wishlist_item.notes,
                },
                "local_fuzzy_score": c.fuzzy_score,
            }
            for c in candidates
        ]

        prompt = MATCH_VERIFICATION_PROMPT_TEMPLATE.format(
            candidates_json=json.dumps(payload, indent=2)
        )
        parsed = await self._generate_structured(
            preferred_model=self._model,
            contents=[prompt],
            schema=MatchVerificationOutput,
            media_resolution=None,
            temperature=0.05,
            max_output_tokens=8192,
            op_label=f"match verify ({len(candidates)} pairs)",
        )
        assert isinstance(parsed, MatchVerificationOutput)
        return parsed.decisions


# --- Cloudflare Workers AI Clairic REST Client (Shape C: YOLO11s Crops + Clairic Name Reads) ---

CLAIRIC_MAX_IMAGES_PER_REQUEST = 32
CLAIRIC_MAX_SINGLE_IMAGE_BYTES = 4 * 1024 * 1024
CLAIRIC_SAFE_BODY_BYTES = 12 * 1024 * 1024  # Safely under Cloudflare's 16 MiB request cap
CLAIRIC_CONTEXT_WINDOW_TOKENS = 65_536
CLAIRIC_MAX_IMAGE_TOKENS_BUDGET = 42_000


@dataclass(slots=True)
class BottleCropInput:
    crop_index: int
    jpeg_bytes: bytes
    width: int
    height: int


@dataclass(slots=True)
class ClairicCropNameRead:
    crop_index: int
    name: str | None
    confidence: float
    p_null: float | None = None
    low_confidence: bool = False
    used_guess: bool = False


@dataclass(slots=True)
class ClairicUsageStats:
    passes: int = 0
    input_tokens: int = 0
    image_tokens: int = 0
    clairic_latency_ms: int = 0
    truncated: bool = False
    raw_usage_chunks: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class ClairicCropAnalysis:
    bottle_reads: dict[int, ClairicCropNameRead]
    usage: ClairicUsageStats
    model_used: str


def _unwrap_clairic_scalar(raw: Any) -> Any:
    """Extract `.value` from a Clairic answer node when wrapped as a dict."""
    if isinstance(raw, dict) and ("value" in raw or "p_null" in raw or "guess" in raw):
        return raw.get("value")
    return raw


def _coerce_clean_str(val: Any) -> str | None:
    val = _unwrap_clairic_scalar(val)
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def _coerce_float(val: Any) -> float | None:
    val = _unwrap_clairic_scalar(val)
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        m = re.search(r"-?\d+(?:\.\d+)?", val.strip())
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    return None


def _coerce_int(val: Any) -> int | None:
    num = _coerce_float(val)
    if num is None:
        return None
    return int(round(num))


def _extract_usage_totals(usage: Any) -> tuple[int, int, int]:
    """Extract (passes, total_input_tokens, image_tokens) across Cloudflare Clairic usage schemas."""
    if not isinstance(usage, dict):
        return (0, 0, 0)

    passes = _coerce_int(usage.get("passes")) or 0
    image_tokens = _coerce_int(usage.get("image_tokens")) or 0

    if usage.get("total_input_tokens") is not None:
        input_tokens = _coerce_int(usage.get("total_input_tokens")) or 0
    elif usage.get("input_tokens") is not None:
        input_tokens = _coerce_int(usage.get("input_tokens")) or 0
    elif usage.get("prompt_tokens") is not None or usage.get("image_tokens") is not None:
        prompt_t = _coerce_int(usage.get("prompt_tokens")) or 0
        input_tokens = prompt_t + image_tokens
    elif usage.get("total_tokens") is not None:
        input_tokens = _coerce_int(usage.get("total_tokens")) or 0
    else:
        input_tokens = 0

    return (passes, input_tokens, image_tokens)


class ClairicVLMClient:
    """
    Cloudflare Workers AI Clairic REST client for Stage 2 batched bottle crop reading
    (paired with local YOLO11s Stage 1 bottle detection) using Shape C:
    - Sends resized, CLAHE-enhanced bottle crops as inline base64 JPEG objects.
    - Respects Clairic API limits (<= 32 images, <= 4 MiB/image, <= 12 MiB base64 body margin,
      and CLAIRIC_MAX_IMAGE_TOKENS_BUDGET).
    - Emits exactly one fixed `text` field (`crop_{c}_name`) per crop per batch.
    - Uses `answers.<field>.value` with calibrated `p_null` confidence and falls back to
      `guess` ONLY as a low-confidence read when `value` is null.
    """

    def __init__(
        self,
        *,
        account_id: str,
        api_token: str,
        model: str = "@cf/cloudflare/clairic",
        timeout_seconds: int = 90,
        crop_batch_size: int = 8,
        max_concurrency: int = 6,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._account_id = account_id.strip()
        self._api_token = api_token.strip()
        self._model = model.strip() or "@cf/cloudflare/clairic"
        self._timeout_seconds = max(15, timeout_seconds)
        self._crop_batch_size = max(1, min(CLAIRIC_MAX_IMAGES_PER_REQUEST, crop_batch_size))
        self._max_concurrency = max(1, min(8, max_concurrency))
        self._transport = transport

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def endpoint_url(self) -> str:
        return (
            f"https://api.cloudflare.com/client/v4/accounts/"
            f"{self._account_id}/ai/run/{self._model}"
        )

    def _pack_crop_batches(
        self,
        crops: list[BottleCropInput],
    ) -> list[list[tuple[BottleCropInput, str, int]]]:
        """
        Group encoded bottle crops into API-safe batches respecting crop_batch_size (default 8),
        <= 32 images, <= 4 MiB per image, <= 12 MiB base64 body margin, and
        CLAIRIC_MAX_IMAGE_TOKENS_BUDGET.
        """
        max_per_batch = min(self._crop_batch_size, CLAIRIC_MAX_IMAGES_PER_REQUEST)
        image_token_budget = CLAIRIC_MAX_IMAGE_TOKENS_BUDGET

        batches: list[list[tuple[BottleCropInput, str, int]]] = []
        current: list[tuple[BottleCropInput, str, int]] = []
        cur_b64_bytes = 0
        cur_img_tokens = 0

        for crop in crops:
            if len(crop.jpeg_bytes) > CLAIRIC_MAX_SINGLE_IMAGE_BYTES:
                logger.warning(
                    "Skipping crop_%d because encoded size (%d bytes) exceeds 4 MiB limit",
                    crop.crop_index,
                    len(crop.jpeg_bytes),
                )
                continue
            b64 = base64.b64encode(crop.jpeg_bytes).decode("ascii")
            img_tokens = estimate_clairic_image_tokens(crop.width, crop.height)

            would_exceed = (
                len(current) >= max_per_batch
                or (current and cur_b64_bytes + len(b64) > CLAIRIC_SAFE_BODY_BYTES)
                or (current and cur_img_tokens + img_tokens > image_token_budget)
            )
            if would_exceed:
                batches.append(current)
                current = []
                cur_b64_bytes = 0
                cur_img_tokens = 0

            current.append((crop, b64, img_tokens))
            cur_b64_bytes += len(b64)
            cur_img_tokens += img_tokens

        if current:
            batches.append(current)
        return batches

    def _build_crop_state_text(
        self,
        batch: list[tuple[BottleCropInput, str, int]],
    ) -> str:
        lines = [
            f"Batch of {len(batch)} cropped liquor/wine/spirits bottle photos from a retail or bar shelf.",
            "Attached images in exact 1-based order (Image 1 is the first attached image):",
        ]
        for local_pos, (crop, _, _) in enumerate(batch, start=1):
            lines.append(
                f"- Image {local_pos} of {len(batch)}: crop_{crop.crop_index} (crop_index={crop.crop_index})"
            )
        return "\n".join(lines)

    def _build_crop_fields_schema(
        self,
        batch: list[tuple[BottleCropInput, str, int]],
    ) -> dict[str, Any]:
        """Shape C: emit exactly one fixed `text` field (`crop_{c}_name`) per YOLO bottle crop."""
        fields: dict[str, Any] = {}
        for local_pos, (crop, _, _) in enumerate(batch, start=1):
            c = crop.crop_index
            fields[f"crop_{c}_name"] = {
                "type": "text",
                "instructions": (
                    f"Inspect ONLY attached Image {local_pos} of {len(batch)} (crop_{c}). "
                    "Read the exact bottle brand, expression, and age or vintage printed on the label "
                    "(e.g., 'Glenmorangie The Accord 12 Year' or 'BenRiach 2005'). "
                    "Return null if the label is completely unreadable."
                ),
            }
        return fields

    async def _post_clairic(
        self,
        payload: dict[str, Any],
        batch_label: str,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> tuple[dict[str, Any], int]:
        headers = {
            "Authorization": f"Bearer {self._api_token}",
            "Content-Type": "application/json",
        }
        t0 = time.perf_counter()
        if client is not None:
            resp = await client.post(self.endpoint_url, headers=headers, json=payload)
        else:
            client_kwargs: dict[str, Any] = {
                "timeout": httpx.Timeout(self._timeout_seconds, connect=15.0),
            }
            if self._transport is not None:
                client_kwargs["transport"] = self._transport
            async with httpx.AsyncClient(**client_kwargs) as owned_client:
                resp = await owned_client.post(self.endpoint_url, headers=headers, json=payload)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)

        try:
            body = resp.json()
        except Exception as exc:
            raise RuntimeError(
                f"Cloudflare Clairic returned non-JSON HTTP {resp.status_code}: {resp.text[:300]}"
            ) from exc

        if resp.status_code >= 400 or body.get("success") is not True:
            errors = body.get("errors") or body.get("messages") or resp.text[:300]
            raise RuntimeError(
                f"Cloudflare Clairic API error (HTTP {resp.status_code}, {batch_label}): {errors}"
            )

        result = body.get("result")
        if not isinstance(result, dict):
            raise RuntimeError(
                f"Cloudflare Clairic response missing `result` object ({batch_label})."
            )

        usage = result.get("usage")
        truncated = bool(result.get("truncated", False))
        passes, in_tokens, img_tokens = _extract_usage_totals(usage)
        logger.info(
            "Clairic %s succeeded via %s in %dms (passes=%d, input_tokens=%d, image_tokens=%d, truncated=%s, raw_usage=%s)",
            batch_label,
            self._model,
            elapsed_ms,
            passes,
            in_tokens,
            img_tokens,
            truncated,
            usage,
        )
        if truncated:
            logger.warning(
                "Clairic %s reported truncated=true (passes=%d, input_tokens=%d, image_tokens=%d) — "
                "response hit pass or context limit.",
                batch_label,
                passes,
                in_tokens,
                img_tokens,
            )
        return result, elapsed_ms

    def _parse_crop_name_reads(
        self,
        answers: dict[str, Any],
        batch_crop_indices: list[int],
    ) -> dict[int, ClairicCropNameRead]:
        reads: dict[int, ClairicCropNameRead] = {}

        for c_idx in batch_crop_indices:
            node = answers.get(f"crop_{c_idx}_name")
            if isinstance(node, dict):
                val_str = _coerce_clean_str(node.get("value"))
                guess_str = _coerce_clean_str(node.get("guess"))
                p_null = _coerce_float(node.get("p_null"))
                raw_conf = _coerce_float(node.get("confidence"))
            elif isinstance(node, str):
                val_str = _coerce_clean_str(node)
                guess_str = None
                p_null = None
                raw_conf = None
            else:
                val_str = None
                guess_str = None
                p_null = None
                raw_conf = None

            clamped_p_null = (
                round(max(0.0, min(1.0, p_null)), 4) if p_null is not None else None
            )

            if val_str is not None:
                if p_null is not None:
                    conf = max(0.05, min(0.99, 1.0 - p_null))
                else:
                    conf = max(
                        0.1,
                        min(0.99, raw_conf if raw_conf is not None and raw_conf > 0 else 0.8),
                    )
                low_conf = bool(p_null is not None and p_null >= 0.45)
                reads[c_idx] = ClairicCropNameRead(
                    crop_index=c_idx,
                    name=val_str,
                    confidence=round(conf, 3),
                    p_null=clamped_p_null,
                    low_confidence=low_conf,
                    used_guess=False,
                )
            elif guess_str is not None:
                base_conf = (1.0 - p_null) if p_null is not None else (raw_conf or 0.3)
                conf = max(0.08, min(0.45, base_conf))
                reads[c_idx] = ClairicCropNameRead(
                    crop_index=c_idx,
                    name=guess_str,
                    confidence=round(conf, 3),
                    p_null=clamped_p_null,
                    low_confidence=True,
                    used_guess=True,
                )
            else:
                reads[c_idx] = ClairicCropNameRead(
                    crop_index=c_idx,
                    name=None,
                    confidence=0.0,
                    p_null=clamped_p_null if clamped_p_null is not None else 1.0,
                    low_confidence=True,
                    used_guess=False,
                )

        return reads

    async def analyze_bottle_crops(
        self,
        *,
        crops: list[BottleCropInput],
    ) -> ClairicCropAnalysis:
        """
        Send YOLO-cropped, CLAHE-enhanced bottle images in parallel batches to Cloudflare Clairic
        using Shape C (one `crop_{c}_name` text field per crop) and return parsed bottle name reads.
        """
        if not crops:
            return ClairicCropAnalysis(
                bottle_reads={},
                usage=ClairicUsageStats(),
                model_used=self._model,
            )

        batches = self._pack_crop_batches(crops)
        if not batches:
            return ClairicCropAnalysis(
                bottle_reads={},
                usage=ClairicUsageStats(),
                model_used=self._model,
            )

        all_reads: dict[int, ClairicCropNameRead] = {}
        usage_stats = ClairicUsageStats()
        effective_model = self._model

        sem = asyncio.Semaphore(self._max_concurrency)
        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(self._timeout_seconds, connect=15.0),
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        wall_t0 = time.perf_counter()
        async with httpx.AsyncClient(**client_kwargs) as http_client:
            async def _run_batch(
                b_idx: int,
                batch: list[tuple[BottleCropInput, str, int]],
            ) -> tuple[list[int], dict[str, Any]]:
                batch_crop_indices = [crop.crop_index for crop, _, _ in batch]
                inline_images = [
                    {"content_type": "image/jpeg", "base64": b64} for _, b64, _ in batch
                ]
                state_text = self._build_crop_state_text(batch)
                fields = self._build_crop_fields_schema(batch)
                payload = {
                    "state": state_text,
                    "images": inline_images,
                    "fields": fields,
                }
                async with sem:
                    result, _elapsed_ms = await self._post_clairic(
                        payload,
                        batch_label=f"batch {b_idx + 1}/{len(batches)} ({len(batch)} crops)",
                        client=http_client,
                    )
                return batch_crop_indices, result

            batch_outcomes = await asyncio.gather(
                *(_run_batch(b_idx, batch) for b_idx, batch in enumerate(batches))
            )

        usage_stats.clairic_latency_ms = int((time.perf_counter() - wall_t0) * 1000)

        for batch_crop_indices, result in batch_outcomes:
            if isinstance(result.get("model"), str) and result["model"].strip():
                effective_model = result["model"].strip()

            answers = result.get("answers")
            if not isinstance(answers, dict):
                answers = {}

            all_reads.update(self._parse_crop_name_reads(answers, batch_crop_indices))

            passes, in_tokens, img_tokens = _extract_usage_totals(result.get("usage"))
            usage_stats.passes += passes
            usage_stats.input_tokens += in_tokens
            usage_stats.image_tokens += img_tokens
            if bool(result.get("truncated", False)):
                usage_stats.truncated = True
            if isinstance(result.get("usage"), dict):
                usage_stats.raw_usage_chunks.append(result["usage"])

        return ClairicCropAnalysis(
            bottle_reads=all_reads,
            usage=usage_stats,
            model_used=effective_model,
        )
