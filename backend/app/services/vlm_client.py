from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Literal, Protocol

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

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
