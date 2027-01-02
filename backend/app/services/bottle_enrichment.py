from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import json
import logging
import re
import time
from typing import Any

from google import genai
from google.genai import types
import httpx
from pydantic import BaseModel, Field
from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import BottleCatalog
from app.services.matcher import (
    core_matching_text,
    detect_variant_difference,
    extract_bottle_attributes,
    normalize_bottle_name,
    strip_accents,
)

logger = logging.getLogger(__name__)

DRAMLOG_API_URL = "https://nzopuawtbskeanljyonb.supabase.co/functions/v1/public-api/whiskies"
WHISKYHUNTER_DISTILLERIES_URL = "https://whiskyhunter.net/api/distilleries_info/"
WHISKYHUNTER_DISTILLERY_DATA_URL = "https://whiskyhunter.net/api/distillery_data/{slug}/"
OPENFOODFACTS_SEARCH_URL = "https://world.openfoodfacts.org/api/v2/search"

OPENFOODFACTS_USER_AGENT = "SMAC-Bottle-Vision/1.0"
OPENFOODFACTS_TIMEOUT_SECONDS = 4.5
WHISKYHUNTER_TIMEOUT_SECONDS = 6.0
FREE_API_CONCURRENCY = 6
GBP_TO_USD_RATE = 1.27
USD_TO_INR_RATE = 85.0
GBP_TO_INR_RATE = 108.0

_PLACEHOLDER_RE = re.compile(
    r"^(?:bottle\s*#\s*\d*.*|bottle\s+\d+$|unreadable\b.*|unknown(?:\s+bottle)?)$",
    re.IGNORECASE,
)

_GENERIC_BRAND_TOKENS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "year",
        "years",
        "old",
        "aged",
        "cask",
        "casks",
        "batch",
        "reserve",
        "edition",
        "release",
        "select",
        "double",
        "triple",
        "single",
        "small",
        "special",
        "limited",
        "rare",
        "malt",
        "whisky",
        "whiskey",
        "scotch",
        "bourbon",
        "rye",
        "irish",
        "japanese",
        "distillery",
        "blend",
        "blended",
        "original",
        "classic",
        "strength",
        "proof",
    }
)

_GENERIC_DISTILLERY_KEYS = frozenset(
    {
        "the",
        "old",
        "new",
        "glen",
        "loch",
        "ben",
        "royal",
        "single",
        "double",
        "cask",
        "malt",
        "park",
        "isle",
        "island",
    }
)

_SCOTCH_REGIONS = frozenset(
    {
        "islay",
        "speyside",
        "highland",
        "highlands",
        "lowland",
        "lowlands",
        "campbeltown",
        "island",
        "islands",
    }
)

_NULLISH_STRINGS = frozenset({"", "none", "null", "n/a", "na", "unknown", "unspecified", "-"})


@dataclass(slots=True)
class EnrichedBottleData:
    query_name: str
    normalized_key: str
    canonical_name: str
    distillery: str | None = None
    category: str | None = None
    region: str | None = None
    country: str | None = None
    age_years: float | None = None
    abv: float | None = None
    cask_type: str | None = None
    tasting_notes: str | None = None
    avg_price_usd: float | None = None
    price_range: str | None = None
    peated: bool | None = None
    source: str = "unknown"
    source_url: str | None = None
    found: bool = True


class GeminiBottleEnrichmentItem(BaseModel):
    query_name: str = Field(
        description="Exact input bottle name echoed verbatim from the input list."
    )
    canonical_name: str = Field(
        description=(
            "Cleaned official bottle name with obvious OCR typos fixed "
            "(e.g. 'Glen Glassaug 12' -> 'Glenglassaugh 12 Year Old')."
        )
    )
    found: bool = Field(
        default=True,
        description="True if this is a recognizable real whisky/spirits/wine bottle; False if unrecognizable.",
    )
    distillery: str | None = Field(
        default=None,
        description="Distillery, producer, or brand house name.",
    )
    category: str | None = Field(
        default=None,
        description=(
            "Spirit or wine style (e.g. 'Single Malt Scotch Whisky', 'Kentucky Straight Bourbon', "
            "'Irish Whiskey', 'Japanese Whisky', 'Blended Scotch Whisky', 'Rye Whiskey')."
        ),
    )
    region: str | None = Field(
        default=None,
        description="Production region (e.g. 'Islay', 'Speyside', 'Highland', 'Campbeltown', 'Kentucky').",
    )
    country: str | None = Field(
        default=None,
        description="Country of origin (e.g. 'Scotland', 'USA', 'Ireland', 'Japan').",
    )
    age_years: float | None = Field(
        default=None,
        description="Age statement in years as a number if age-stated, otherwise null.",
    )
    abv: float | None = Field(
        default=None,
        description="Standard bottling ABV percentage (e.g. 43.0, 46.0), or null if unsure.",
    )
    cask_type: str | None = Field(
        default=None,
        description="Concise cask/maturation summary (e.g. 'Ex-Bourbon & Oloroso Sherry Casks').",
    )
    tasting_notes: str | None = Field(
        default=None,
        description="Concise 1-sentence tasting profile (e.g. 'Honey, vanilla, dried fruit, and gentle oak spice').",
    )
    avg_price_usd: float | None = Field(
        default=None,
        description="Typical global / duty-free retail price in USD as a number (e.g. 75.0), or null if unsure.",
    )
    price_range: str | None = Field(
        default=None,
        description=(
            "Global / duty-free equivalent retail price range in Indian Rupees (₹) "
            "(e.g. '₹4,200 – ₹5,200', '₹11,500 – ₹14,500')."
        ),
    )
    peated: bool | None = Field(
        default=None,
        description="True if peated/smoky whisky, False if unpeated whisky, null if non-whisky or unknown.",
    )


class BatchBottleEnrichmentOutput(BaseModel):
    items: list[GeminiBottleEnrichmentItem] = Field(default_factory=list)


GEMINI_BATCH_ENRICHMENT_PROMPT_TEMPLATE = """You are an expert spirits, whisky, and wine reference librarian.
For EACH bottle name in the JSON array below, return verified reference metadata in `items`.

Rules:
1. Echo each input string verbatim in `query_name` (one item per input).
2. Fix obvious OCR/label typos in `canonical_name` (e.g., "Glen Glassaug 12" -> "Glenglassaugh 12 Year Old", "Lagaulin 16" -> "Lagavulin 16 Year Old"). Do NOT invent an age statement if none is present or canonical.
3. Return concise, accurate reference details:
   - `tasting_notes`: 1 concise sentence (e.g., "Honey, vanilla, dried fruit, and gentle oak spice").
   - `cask_type`: concise maturation/cask summary (e.g., "Ex-Bourbon & Oloroso Sherry Casks").
   - `region`, `country`, `distillery`, `category`, `age_years`, `abv`, `peated`.
   - `avg_price_usd`: typical global / duty-free retail price in USD as a number (e.g., 55.0) and `price_range`: Global / Duty-Free equivalent retail price range in Indian Rupees (`₹`) formatted with Indian digit grouping (e.g., "₹4,200 – ₹5,200", "₹11,500 – ₹14,500").
4. If an input string is gibberish, generic, or unrecognizable as a real bottle, set `found` to `false` and leave uncertain fields as `null`.

Input bottle names JSON:
{bottle_names_json}
"""


def _is_placeholder_name(name: str) -> bool:
    cleaned = name.strip()
    if not cleaned:
        return True
    if _PLACEHOLDER_RE.match(cleaned):
        return True
    norm = normalize_bottle_name(cleaned)
    return len(norm) < 2


def _clean_str(value: Any, *, max_len: int | None = None) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("name") or value.get("title") or value.get("label")
    elif isinstance(value, list):
        parts = [_clean_str(v) for v in value]
        joined = ", ".join(p for p in parts if p)
        value = joined or None
    if not isinstance(value, str):
        return None
    cleaned = re.sub(r"\s+", " ", value).strip()
    if cleaned.lower() in _NULLISH_STRINGS:
        return None
    if max_len is not None and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned or None


def _parse_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        fval = float(value)
        return fval if fval == fval else None  # reject NaN
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        match = re.search(r"-?\d+(?:\.\d+)?", text)
        if not match:
            return None
        try:
            return float(match.group(0))
        except ValueError:
            return None
    return None


def _parse_age(value: Any) -> float | None:
    fval = _parse_float(value)
    if fval is None or not (1.0 <= fval <= 100.0):
        return None
    return round(fval, 2)


def _parse_abv(value: Any) -> float | None:
    fval = _parse_float(value)
    if fval is None or not (3.0 <= fval <= 85.0):
        return None
    return round(fval, 2)


def _parse_price(value: Any) -> float | None:
    fval = _parse_float(value)
    if fval is None or not (1.0 <= fval <= 250000.0):
        return None
    return round(fval, 2)


def _round_inr(amount: float) -> int:
    if amount <= 0:
        return 100
    if amount >= 1000.0:
        rounded = int(round(amount / 100.0) * 100)
    else:
        rounded = int(round(amount / 50.0) * 50)
    return max(100, rounded)


def _format_inr_amount(amount: float) -> str:
    value = int(round(abs(amount)))
    digits = str(value)
    if len(digits) <= 3:
        grouped = digits
    else:
        last3 = digits[-3:]
        rest = digits[:-3]
        chunks: list[str] = []
        while len(rest) > 2:
            chunks.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            chunks.append(rest)
        chunks.reverse()
        grouped = ",".join(chunks) + "," + last3
    sign = "-" if amount < 0 else ""
    return f"{sign}₹{grouped}"


def _extract_price_numbers(text: str) -> list[float]:
    values: list[float] = []
    for match in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*([kK]\b)?", text):
        raw_num = match.group(1).replace(",", "")
        try:
            val = float(raw_num)
        except ValueError:
            continue
        if match.group(2):
            val *= 1000.0
        if val > 0:
            values.append(val)
    return values


def _normalize_price_range_to_inr(
    price_range: str | None,
    avg_price_usd: float | None,
) -> str | None:
    cleaned = _clean_str(price_range, max_len=120)
    if cleaned:
        suffix = " auction" if "auction" in cleaned.lower() else ""
        has_tilde = "~" in cleaned or "approx" in cleaned.lower()

        is_inr = "₹" in cleaned or bool(re.search(r"\b(?:inr|rs\.?)\b", cleaned, re.IGNORECASE))
        is_gbp = "£" in cleaned or bool(re.search(r"\bgbp\b", cleaned, re.IGNORECASE))
        is_usd = "$" in cleaned or bool(re.search(r"\busd\b", cleaned, re.IGNORECASE))

        if is_inr:
            inr_part = re.sub(r"\([^)]*[$£€][^)]*\)", "", cleaned)
            nums = _extract_price_numbers(inr_part)
            if len(nums) >= 2:
                low_val, high_val = sorted((nums[0], nums[1]))
                if int(round(low_val)) == int(round(high_val)):
                    prefix = "~" if has_tilde else ""
                    return f"{prefix}{_format_inr_amount(low_val)}{suffix}"
                return f"{_format_inr_amount(low_val)} – {_format_inr_amount(high_val)}{suffix}"
            if len(nums) == 1:
                prefix = "~" if has_tilde else ""
                plus = "+" if "+" in inr_part else ""
                return f"{prefix}{_format_inr_amount(nums[0])}{plus}{suffix}"
            normalized = re.sub(r"\s*[–—-]\s*", " – ", cleaned)
            return re.sub(r"₹\s+", "₹", normalized)

        if is_gbp or is_usd:
            rate = GBP_TO_INR_RATE if is_gbp else USD_TO_INR_RATE
            nums = _extract_price_numbers(cleaned)
            if len(nums) >= 2:
                low_inr = _round_inr(min(nums[0], nums[1]) * rate)
                high_inr = _round_inr(max(nums[0], nums[1]) * rate)
                if low_inr < high_inr:
                    return f"{_format_inr_amount(low_inr)} – {_format_inr_amount(high_inr)}{suffix}"
                return f"~{_format_inr_amount(low_inr)}{suffix}"
            if len(nums) == 1:
                single_inr = _round_inr(nums[0] * rate)
                plus = "+" if "+" in cleaned else ""
                prefix = "" if plus else "~"
                return f"{prefix}{_format_inr_amount(single_inr)}{plus}{suffix}"

    if avg_price_usd is not None and avg_price_usd > 0:
        return f"~{_format_inr_amount(_round_inr(avg_price_usd * USD_TO_INR_RATE))}"

    return None


def _parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"true", "yes", "1", "peated", "heavily peated", "lightly peated"}:
            return True
        if low in {"false", "no", "0", "unpeated", "non-peated"}:
            return False
    return None


def _format_age_token(age: float | None) -> str | None:
    if age is None or age <= 0:
        return None
    return str(int(age)) if float(age).is_integer() else f"{age:g}"


def _first_distinctive_brand_word(query_name: str) -> str | None:
    """Extract the first distinctive brand word for DramLog fallback search (skipping leading 'the')."""
    words = [w for w in re.split(r"\s+", strip_accents(query_name).strip()) if w]
    if len(words) < 2:
        return None

    idx = 0
    if words[0].lower() == "the":
        idx = 1

    for raw in words[idx:]:
        token = re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$", "", raw)
        if not token:
            continue
        low = token.lower()
        if low.isdigit() or low in {"year", "years", "yr", "yrs", "yo", "old"}:
            continue
        if len(token) >= 2:
            return token
    return None


def _extract_brand_tokens(text: str) -> list[str]:
    core = core_matching_text(text)
    tokens: list[str] = []
    for tok in core.split():
        if len(tok) < 3 or tok.isdigit() or tok in _GENERIC_BRAND_TOKENS:
            continue
        if tok not in tokens:
            tokens.append(tok)
    return tokens


def _has_brand_overlap(
    query_name: str,
    candidate_title: str,
    candidate_brand: str | None = None,
) -> bool:
    q_tokens = _extract_brand_tokens(query_name)[:3]
    c_tokens = _extract_brand_tokens(f"{candidate_brand or ''} {candidate_title}")
    if not q_tokens or not c_tokens:
        return False

    q_set = set(q_tokens)
    c_set = set(c_tokens)
    if q_set & c_set:
        return True

    # Allow close OCR-typo match on longer distinctive brand tokens (e.g., "laphroig" vs "laphroaig")
    for qt in q_tokens:
        if len(qt) < 5:
            continue
        for ct in c_tokens:
            if len(ct) >= 5 and fuzz.ratio(qt, ct) >= 86.0:
                return True

    # Handle split-word OCR brands (e.g., "glen glassaug" vs "glenglassaugh")
    if len(q_tokens) >= 2:
        q_concat = q_tokens[0] + q_tokens[1]
        for ct in c_tokens[:3]:
            if len(ct) >= 6 and fuzz.ratio(q_concat, ct) >= 88.0:
                return True
    if len(c_tokens) >= 2:
        c_concat = c_tokens[0] + c_tokens[1]
        for qt in q_tokens[:2]:
            if len(qt) >= 6 and fuzz.ratio(qt, c_concat) >= 88.0:
                return True

    return False


def _attributes_compatible(
    query_name: str,
    candidate_text: str,
    candidate_age: str | None = None,
) -> bool:
    q_attrs = extract_bottle_attributes(query_name)
    c_attrs = extract_bottle_attributes(candidate_text, candidate_age)

    if detect_variant_difference(c_attrs, q_attrs) is not None:
        return False
    if q_attrs.ages != c_attrs.ages:
        return False
    if q_attrs.vintages != c_attrs.vintages:
        return False
    if (q_attrs.ages and c_attrs.vintages) or (q_attrs.vintages and c_attrs.ages):
        return False
    return True


def _combined_text_score(query_name: str, candidate_title: str) -> float:
    q_core = core_matching_text(query_name)
    c_core = core_matching_text(candidate_title)
    if not q_core or not c_core:
        return 0.0
    token_set = fuzz.token_set_ratio(q_core, c_core)
    ratio = fuzz.ratio(q_core, c_core)
    return round(0.5 * token_set + 0.5 * ratio, 2)


def _prepend_brand_if_missing(brand: str | None, title: str) -> str:
    clean_title = title.strip()
    if not brand:
        return clean_title
    clean_brand = brand.strip()
    if not clean_brand:
        return clean_title
    if not clean_title:
        return clean_brand
    norm_brand = normalize_bottle_name(clean_brand)
    norm_title = normalize_bottle_name(clean_title)
    if norm_brand and norm_brand not in norm_title:
        return f"{clean_brand} {clean_title}"
    return clean_title


def _append_source(base_source: str, suffix: str) -> str:
    parts = [p for p in base_source.split("+") if p]
    if suffix not in parts:
        parts.append(suffix)
    return "+".join(parts)


def _thinking_config_for_model(model: str) -> types.ThinkingConfig | None:
    if "2.5" in model.lower():
        return types.ThinkingConfig(thinking_budget=0)
    return None


def _is_not_found_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("404", "not_found", "not found", "no longer available"))


def _is_transient_error(exc: Exception) -> bool:
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return True
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in (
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


class BottleEnrichmentService:
    """Fast 3-layer batch enrichment pipeline for whisky/spirits bottles.

    Layer 1: SQLite `bottle_catalog` cache (0 ms)
    Layer 2: Parallel free whisky APIs (DramLog, Whisky Hunter, Open Food Facts)
    Layer 3: Single batched text-only Gemini call for misses and missing rich fields
    Layer 4: Persist newly resolved entries to `bottle_catalog` (including cleaned canonical alias)
    """

    def __init__(
        self,
        *,
        settings: Settings,
        http_transport: httpx.AsyncBaseTransport | None = None,
        gemini_batch_fn: Callable[[list[str]], Awaitable[dict[str, EnrichedBottleData]]] | None = None,
    ) -> None:
        self._settings = settings
        self._http_transport = http_transport
        self._gemini_batch_fn = gemini_batch_fn

        self._whiskyhunter_lock = asyncio.Lock()
        self._whiskyhunter_distilleries: dict[str, dict[str, Any]] | None = None
        self._whiskyhunter_slug_cache: dict[str, dict[str, Any] | None] = {}
        self._whiskyhunter_slug_locks: dict[str, asyncio.Lock] = {}

        self._genai_client: genai.Client | None = None
        self._unavailable_gemini_models: set[str] = set()

    async def enrich_bottles(
        self,
        session: AsyncSession,
        bottle_names: list[str],
    ) -> dict[str, EnrichedBottleData]:
        """Enrich a batch of bottle names and return resolved metadata keyed by `normalized_key`."""
        queries_by_key: dict[str, str] = {}
        for raw_name in bottle_names:
            if not isinstance(raw_name, str) or _is_placeholder_name(raw_name):
                continue
            key = normalize_bottle_name(raw_name)
            if len(key) < 2 or key in queries_by_key:
                continue
            queries_by_key[key] = raw_name.strip()

        if not queries_by_key:
            return {}

        # --- Layer 1: SQLite BottleCatalog Cache (0 ms) ---
        results: dict[str, EnrichedBottleData] = {}
        cached_rows = await self._fetch_catalog_rows(session, list(queries_by_key.keys()))
        for key, row in cached_rows.items():
            raw_source = (row.source or "").strip()
            if not raw_source or raw_source == "cache":
                cache_source = "cache"
            elif raw_source.startswith("cache ("):
                cache_source = raw_source
            else:
                cache_source = f"cache ({raw_source})"

            results[key] = EnrichedBottleData(
                query_name=queries_by_key[key],
                normalized_key=row.normalized_key,
                canonical_name=row.canonical_name,
                distillery=row.distillery,
                category=row.category,
                region=row.region,
                country=row.country,
                age_years=row.age_years,
                abv=row.abv,
                cask_type=row.cask_type,
                tasting_notes=row.tasting_notes,
                avg_price_usd=row.avg_price_usd,
                price_range=_normalize_price_range_to_inr(row.price_range, row.avg_price_usd),
                peated=row.peated,
                source=cache_source,
                source_url=row.source_url,
                found=True,
            )

        missed_keys = [k for k in queries_by_key if k not in results]
        if not missed_keys:
            return results

        # --- Layer 2: Parallel Batch Calls to Free Whisky APIs ---
        free_api_hits, wh_aux_by_key = await self._enrich_via_free_apis(
            {k: queries_by_key[k] for k in missed_keys}
        )

        # --- Layer 3: Single Batched Call to Cheapest Gemini Model ---
        to_gemini_keys: list[str] = []
        for key in missed_keys:
            hit = free_api_hits.get(key)
            if hit is None or self._needs_gemini_enrichment(hit):
                to_gemini_keys.append(key)

        gemini_results: dict[str, EnrichedBottleData] = {}
        if to_gemini_keys:
            to_gemini_names = [queries_by_key[k] for k in to_gemini_keys]
            gemini_results = await self._enrich_via_gemini_batch(to_gemini_keys, to_gemini_names)

        # Merge Layer 2 + Layer 3 cleanly
        newly_resolved: dict[str, EnrichedBottleData] = {}
        for key in missed_keys:
            query_name = queries_by_key[key]
            free_hit = free_api_hits.get(key)
            gem_hit = gemini_results.get(key)
            wh_aux = wh_aux_by_key.get(key)
            merged = self._merge_free_and_gemini(
                key=key,
                query_name=query_name,
                free_hit=free_hit,
                gem_hit=gem_hit,
                wh_aux=wh_aux,
            )
            if merged is not None and merged.found:
                if merged.country is None and merged.region and merged.region.lower() in _SCOTCH_REGIONS:
                    merged.country = "Scotland"
                merged.price_range = _normalize_price_range_to_inr(
                    merged.price_range, merged.avg_price_usd
                )
                newly_resolved[key] = merged
                results[key] = merged

        # --- Layer 4: Persist Newly Resolved Bottles to SQLite BottleCatalog ---
        if newly_resolved:
            await self._persist_catalog_entries(session, newly_resolved)

        return results

    # ------------------------------------------------------------------
    # Layer 1 & Layer 4: SQLite BottleCatalog Cache
    # ------------------------------------------------------------------

    async def _fetch_catalog_rows(
        self,
        session: AsyncSession,
        keys: list[str],
    ) -> dict[str, BottleCatalog]:
        if not keys:
            return {}
        rows_by_key: dict[str, BottleCatalog] = {}
        chunk_size = 500
        for idx in range(0, len(keys), chunk_size):
            chunk = keys[idx : idx + chunk_size]
            stmt = select(BottleCatalog).where(BottleCatalog.normalized_key.in_(chunk))
            res = await session.execute(stmt)
            for row in res.scalars().all():
                rows_by_key[row.normalized_key] = row
        return rows_by_key

    async def _persist_catalog_entries(
        self,
        session: AsyncSession,
        newly_resolved: dict[str, EnrichedBottleData],
    ) -> None:
        alias_entries: dict[str, EnrichedBottleData] = {}
        for orig_key, data in newly_resolved.items():
            if not data.found:
                continue
            canon_key = normalize_bottle_name(data.canonical_name)
            if (
                len(canon_key) >= 2
                and canon_key != orig_key
                and canon_key not in newly_resolved
                and canon_key not in alias_entries
            ):
                alias_entries[canon_key] = data

        all_keys = list(newly_resolved.keys()) + list(alias_entries.keys())
        existing_rows = await self._fetch_catalog_rows(session, all_keys)

        # Upsert primary normalized keys
        for orig_key, data in newly_resolved.items():
            if not data.found:
                continue
            existing = existing_rows.get(orig_key)
            if existing is not None:
                self._apply_data_to_catalog_row(existing, data)
            else:
                row = self._build_catalog_row(orig_key, data)
                try:
                    async with session.begin_nested():
                        session.add(row)
                        await session.flush()
                    existing_rows[orig_key] = row
                except IntegrityError:
                    logger.debug(
                        "Unique key conflict persisting primary catalog key '%s'; updating existing row",
                        orig_key,
                    )
                    refetched = await self._fetch_catalog_rows(session, [orig_key])
                    if orig_key in refetched:
                        self._apply_data_to_catalog_row(refetched[orig_key], data)

        # Cache under cleaned canonical alias key if not already present
        for canon_key, data in alias_entries.items():
            if canon_key in existing_rows:
                continue
            row = self._build_catalog_row(canon_key, data)
            try:
                async with session.begin_nested():
                    session.add(row)
                    await session.flush()
                existing_rows[canon_key] = row
            except IntegrityError:
                logger.debug(
                    "Unique key conflict caching canonical alias key '%s'; skipping",
                    canon_key,
                )

        try:
            await session.commit()
        except IntegrityError as exc:
            logger.warning("BottleCatalog commit hit integrity conflict: %s", exc)
            await session.rollback()

    @staticmethod
    def _build_catalog_row(normalized_key: str, data: EnrichedBottleData) -> BottleCatalog:
        return BottleCatalog(
            normalized_key=normalized_key[:255],
            canonical_name=(data.canonical_name or data.query_name)[:255],
            distillery=_clean_str(data.distillery, max_len=160),
            category=_clean_str(data.category, max_len=80),
            region=_clean_str(data.region, max_len=120),
            country=_clean_str(data.country, max_len=80),
            age_years=data.age_years,
            abv=data.abv,
            cask_type=_clean_str(data.cask_type, max_len=240),
            tasting_notes=_clean_str(data.tasting_notes),
            avg_price_usd=data.avg_price_usd,
            price_range=_clean_str(
                _normalize_price_range_to_inr(data.price_range, data.avg_price_usd),
                max_len=120,
            ),
            peated=data.peated,
            source=(data.source or "unknown")[:60],
            source_url=_clean_str(data.source_url, max_len=500),
        )

    @staticmethod
    def _apply_data_to_catalog_row(row: BottleCatalog, data: EnrichedBottleData) -> None:
        if data.canonical_name:
            row.canonical_name = data.canonical_name[:255]
        if data.distillery is not None:
            row.distillery = _clean_str(data.distillery, max_len=160)
        if data.category is not None:
            row.category = _clean_str(data.category, max_len=80)
        if data.region is not None:
            row.region = _clean_str(data.region, max_len=120)
        if data.country is not None:
            row.country = _clean_str(data.country, max_len=80)
        if data.age_years is not None:
            row.age_years = data.age_years
        if data.abv is not None:
            row.abv = data.abv
        if data.cask_type is not None:
            row.cask_type = _clean_str(data.cask_type, max_len=240)
        if data.tasting_notes is not None:
            row.tasting_notes = _clean_str(data.tasting_notes)
        if data.avg_price_usd is not None:
            row.avg_price_usd = data.avg_price_usd
        if data.price_range is not None or data.avg_price_usd is not None:
            normalized_price_range = _normalize_price_range_to_inr(
                data.price_range, data.avg_price_usd
            )
            if normalized_price_range is not None:
                row.price_range = _clean_str(normalized_price_range, max_len=120)
        if data.peated is not None:
            row.peated = data.peated
        if data.source:
            row.source = data.source[:60]
        if data.source_url is not None:
            row.source_url = _clean_str(data.source_url, max_len=500)

    # ------------------------------------------------------------------
    # Layer 2: Parallel Free Whisky APIs
    # ------------------------------------------------------------------

    async def _enrich_via_free_apis(
        self,
        queries_by_key: dict[str, str],
    ) -> tuple[dict[str, EnrichedBottleData], dict[str, dict[str, Any]]]:
        timeout_sec = max(1.0, float(self._settings.enrichment_timeout_seconds))
        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(timeout_sec),
            "follow_redirects": True,
        }
        if self._http_transport is not None:
            client_kwargs["transport"] = self._http_transport

        semaphore = asyncio.Semaphore(FREE_API_CONCURRENCY)
        results: dict[str, EnrichedBottleData] = {}
        wh_aux_by_key: dict[str, dict[str, Any]] = {}

        async with httpx.AsyncClient(**client_kwargs) as client:
            # Start lazily loading Whisky Hunter distillery list in parallel with DramLog
            wh_distilleries_task = asyncio.create_task(
                self._get_whiskyhunter_distilleries(client)
            )

            async def _process_one(key: str, query_name: str) -> None:
                hit = await self._lookup_dramlog(client, semaphore, key, query_name)

                # API 3: Open Food Facts ONLY for bottles that DramLog missed
                if hit is None:
                    hit = await self._lookup_openfoodfacts(client, semaphore, key, query_name)

                # API 2: Whisky Hunter non-destructive distillery country & auction pricing
                distilleries = await wh_distilleries_task
                if distilleries:
                    hit, wh_aux = await self._enrich_with_whiskyhunter(
                        client=client,
                        semaphore=semaphore,
                        distilleries=distilleries,
                        query_name=query_name,
                        existing=hit,
                    )
                    if wh_aux is not None:
                        wh_aux_by_key[key] = wh_aux

                if hit is not None:
                    results[key] = hit

            await asyncio.gather(*(_process_one(k, q) for k, q in queries_by_key.items()))

        return results, wh_aux_by_key

    # --- API 1: DramLog Open Whisky API ---

    async def _lookup_dramlog(
        self,
        client: httpx.AsyncClient,
        semaphore: asyncio.Semaphore,
        normalized_key: str,
        query_name: str,
    ) -> EnrichedBottleData | None:
        candidates = await self._fetch_dramlog_candidates(client, semaphore, query_name, limit=10)

        if not candidates:
            fallback_word = _first_distinctive_brand_word(query_name)
            if fallback_word and fallback_word.lower() != query_name.strip().lower():
                candidates = await self._fetch_dramlog_candidates(
                    client, semaphore, fallback_word, limit=25
                )

        if not candidates:
            return None

        best_score = 0.0
        best_candidate: dict[str, Any] | None = None

        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            score = self._score_dramlog_candidate(query_name, cand)
            if score is not None and score > best_score:
                best_score = score
                best_candidate = cand

        if best_candidate is None or best_score < 78.0:
            return None

        return self._parse_dramlog_candidate(normalized_key, query_name, best_candidate)

    async def _fetch_dramlog_candidates(
        self,
        client: httpx.AsyncClient,
        semaphore: asyncio.Semaphore,
        query: str,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        try:
            async with semaphore:
                resp = await client.get(
                    DRAMLOG_API_URL,
                    params={"q": query, "limit": limit},
                    headers={"Accept": "application/json"},
                )
            if resp.status_code != 200:
                logger.debug("DramLog returned HTTP %d for '%s'", resp.status_code, query)
                return []
            payload = resp.json()
        except Exception as exc:
            logger.debug("DramLog lookup failed for '%s': %s", query, exc)
            return []

        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if isinstance(payload, dict):
            for field_name in ("data", "whiskies", "results", "items"):
                raw_list = payload.get(field_name)
                if isinstance(raw_list, list):
                    return [item for item in raw_list if isinstance(item, dict)]
        return []

    def _score_dramlog_candidate(
        self,
        query_name: str,
        cand: dict[str, Any],
    ) -> float | None:
        raw_nickname = _clean_str(cand.get("nickname"))
        raw_name = _clean_str(cand.get("name"))
        distillery = _clean_str(cand.get("distillery")) or _clean_str(cand.get("brand"))
        age_val = _parse_age(cand.get("age"))
        age_str = _format_age_token(age_val)

        titles: list[str] = []
        for raw_t in (raw_nickname, raw_name):
            if raw_t:
                full_t = _prepend_brand_if_missing(distillery, raw_t)
                if full_t and full_t not in titles:
                    titles.append(full_t)

        if not titles:
            return None

        # Validate age/vintage/variant compatibility across all candidate text + explicit age
        combined_cand_text = " ".join(titles)
        if not _attributes_compatible(query_name, combined_cand_text, age_str):
            return None

        # Require producer/brand token overlap
        if not any(_has_brand_overlap(query_name, t, distillery) for t in titles):
            return None

        return max(_combined_text_score(query_name, t) for t in titles)

    def _parse_dramlog_candidate(
        self,
        normalized_key: str,
        query_name: str,
        cand: dict[str, Any],
    ) -> EnrichedBottleData:
        raw_nickname = _clean_str(cand.get("nickname"))
        raw_name = _clean_str(cand.get("name"))
        distillery = _clean_str(cand.get("distillery"), max_len=160) or _clean_str(
            cand.get("brand"), max_len=160
        )

        chosen_name = raw_nickname or raw_name or query_name
        canonical_name = _prepend_brand_if_missing(distillery, chosen_name)[:255]

        region = _clean_str(cand.get("region"), max_len=120)
        country = _clean_str(cand.get("country"), max_len=80)

        age_years = _parse_age(cand.get("age"))
        abv = _parse_abv(cand.get("abv"))
        cask_type = _clean_str(
            cand.get("cask_type") or cand.get("cask") or cand.get("casks"),
            max_len=240,
        )
        tasting_notes = _clean_str(cand.get("tasting_notes"))
        peated = _parse_bool(cand.get("peated"))

        raw_category = _clean_str(
            cand.get("category") or cand.get("style") or cand.get("type"),
            max_len=80,
        )
        combined_low = f"{raw_category or ''} {raw_name or ''} {raw_nickname or ''}".lower()
        if raw_category:
            if "single malt" in raw_category.lower():
                category = "Single Malt Whisky"
            else:
                category = raw_category
        elif any(tok in combined_low for tok in ("blend", "bourbon", "rye", "grain", "corn")):
            category = "Whisky"
        elif distillery or (region and region.lower() in _SCOTCH_REGIONS):
            category = "Single Malt Whisky"
        else:
            category = "Whisky"

        raw_url = _clean_str(cand.get("url"), max_len=500)
        source_url = (
            raw_url
            if raw_url and raw_url.startswith(("http://", "https://"))
            else "https://thedramlog.com"
        )

        return EnrichedBottleData(
            query_name=query_name,
            normalized_key=normalized_key,
            canonical_name=canonical_name,
            distillery=distillery,
            category=category,
            region=region,
            country=country,
            age_years=age_years,
            abv=abv,
            cask_type=cask_type,
            tasting_notes=tasting_notes,
            avg_price_usd=None,
            price_range=None,
            peated=peated,
            source="dramlog",
            source_url=source_url,
            found=True,
        )

    # --- API 2: Whisky Hunter API ---

    async def _get_whiskyhunter_distilleries(
        self,
        client: httpx.AsyncClient,
    ) -> dict[str, dict[str, Any]]:
        if self._whiskyhunter_distilleries is not None:
            return self._whiskyhunter_distilleries

        async with self._whiskyhunter_lock:
            if self._whiskyhunter_distilleries is not None:
                return self._whiskyhunter_distilleries

            index: dict[str, dict[str, Any]] = {}
            try:
                timeout = min(WHISKYHUNTER_TIMEOUT_SECONDS, float(self._settings.enrichment_timeout_seconds))
                resp = await client.get(
                    WHISKYHUNTER_DISTILLERIES_URL,
                    headers={"Accept": "application/json"},
                    timeout=httpx.Timeout(timeout),
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    if isinstance(payload, list):
                        for item in payload:
                            if not isinstance(item, dict):
                                continue
                            slug = _clean_str(item.get("slug"))
                            name = _clean_str(item.get("name"))
                            if not slug or not name:
                                continue
                            country = _clean_str(item.get("country"), max_len=80)
                            entry = {"name": name, "slug": slug, "country": country}
                            for candidate_key in (
                                normalize_bottle_name(name),
                                core_matching_text(name),
                                normalize_bottle_name(slug.replace("-", " ").replace("_", " ")),
                            ):
                                if (
                                    len(candidate_key) >= 3
                                    and candidate_key not in _GENERIC_DISTILLERY_KEYS
                                    and candidate_key not in index
                                ):
                                    index[candidate_key] = entry
                else:
                    logger.debug(
                        "Whisky Hunter distilleries_info returned HTTP %d", resp.status_code
                    )
            except Exception as exc:
                logger.debug("Whisky Hunter distilleries_info failed (fail-soft): %s", exc)

            self._whiskyhunter_distilleries = index
            return index

    def _match_whiskyhunter_distillery(
        self,
        distilleries: dict[str, dict[str, Any]],
        query_name: str,
        existing: EnrichedBottleData | None,
    ) -> dict[str, Any] | None:
        lookup_candidates: list[str] = []

        if existing and existing.distillery:
            for k in (
                normalize_bottle_name(existing.distillery),
                core_matching_text(existing.distillery),
            ):
                if k and k not in lookup_candidates:
                    lookup_candidates.append(k)

        for source_text in (
            existing.canonical_name if existing else None,
            query_name,
        ):
            if not source_text:
                continue
            for cleaned in (normalize_bottle_name(source_text), core_matching_text(source_text)):
                words = [w for w in cleaned.split() if not w.isdigit() and w != "year"]
                for length in (3, 2, 1):
                    if len(words) >= length:
                        prefix = " ".join(words[:length])
                        if prefix not in lookup_candidates:
                            lookup_candidates.append(prefix)

        for cand_key in lookup_candidates:
            if len(cand_key) < 3 or cand_key in _GENERIC_DISTILLERY_KEYS:
                continue
            matched = distilleries.get(cand_key)
            if matched is not None:
                return matched
        return None

    async def _fetch_whiskyhunter_distillery_data(
        self,
        client: httpx.AsyncClient,
        semaphore: asyncio.Semaphore,
        slug: str,
    ) -> dict[str, Any] | None:
        if slug in self._whiskyhunter_slug_cache:
            return self._whiskyhunter_slug_cache[slug]

        lock = self._whiskyhunter_slug_locks.setdefault(slug, asyncio.Lock())
        async with lock:
            if slug in self._whiskyhunter_slug_cache:
                return self._whiskyhunter_slug_cache[slug]

            parsed: dict[str, Any] | None = None
            try:
                timeout = min(
                    WHISKYHUNTER_TIMEOUT_SECONDS,
                    float(self._settings.enrichment_timeout_seconds),
                )
                async with semaphore:
                    resp = await client.get(
                        WHISKYHUNTER_DISTILLERY_DATA_URL.format(slug=slug),
                        headers={"Accept": "application/json"},
                        timeout=httpx.Timeout(timeout),
                    )
                if resp.status_code == 200:
                    payload = resp.json()
                    if isinstance(payload, list) and payload:
                        valid = [row for row in payload if isinstance(row, dict)]
                        if valid:
                            latest = max(valid, key=lambda r: str(r.get("dt") or ""))
                            parsed = self._compute_whiskyhunter_pricing(latest)
            except Exception as exc:
                logger.debug("Whisky Hunter distillery_data/%s failed (fail-soft): %s", slug, exc)

            self._whiskyhunter_slug_cache[slug] = parsed
            return parsed

    @staticmethod
    def _compute_whiskyhunter_pricing(entry: dict[str, Any]) -> dict[str, Any] | None:
        bid_mean = _parse_float(entry.get("winning_bid_mean"))
        bid_min = _parse_float(entry.get("winning_bid_min"))
        bid_max = _parse_float(entry.get("winning_bid_max"))

        avg_price_usd: float | None = None
        price_range: str | None = None

        if bid_mean is not None and bid_mean > 0:
            avg_price_usd = round(bid_mean * GBP_TO_USD_RATE, 2)
            mean_inr = _round_inr(bid_mean * GBP_TO_INR_RATE)
            if (
                bid_min is not None
                and bid_max is not None
                and bid_min > 0
                and bid_max >= bid_min
                and bid_max <= bid_mean * 3.0
                and bid_min <= bid_mean * 1.2
            ):
                low_inr = _round_inr(bid_min * GBP_TO_INR_RATE)
                high_inr = _round_inr(bid_max * GBP_TO_INR_RATE)
                price_range = (
                    f"{_format_inr_amount(low_inr)} – {_format_inr_amount(high_inr)} auction"
                    if low_inr < high_inr
                    else f"~{_format_inr_amount(mean_inr)} auction"
                )
            else:
                low_raw = max(bid_min if (bid_min is not None and bid_min > 0) else 0.0, bid_mean * 0.8)
                high_raw = (
                    min(bid_max, bid_mean * 1.25)
                    if (bid_max is not None and bid_max >= bid_mean)
                    else bid_mean * 1.25
                )
                low_inr = _round_inr(low_raw * GBP_TO_INR_RATE)
                high_inr = _round_inr(high_raw * GBP_TO_INR_RATE)
                price_range = (
                    f"{_format_inr_amount(low_inr)} – {_format_inr_amount(high_inr)} auction"
                    if low_inr < high_inr
                    else f"~{_format_inr_amount(mean_inr)} auction"
                )
        elif bid_min is not None and bid_max is not None and bid_min > 0 and bid_max >= bid_min:
            avg_price_usd = round(((bid_min + bid_max) / 2.0) * GBP_TO_USD_RATE, 2)
            low_inr = _round_inr(bid_min * GBP_TO_INR_RATE)
            high_inr = _round_inr(bid_max * GBP_TO_INR_RATE)
            price_range = (
                f"{_format_inr_amount(low_inr)} – {_format_inr_amount(high_inr)} auction"
                if low_inr < high_inr
                else f"~{_format_inr_amount(low_inr)} auction"
            )

        if avg_price_usd is None and price_range is None:
            return None
        return {"avg_price_usd": avg_price_usd, "price_range": price_range}

    async def _enrich_with_whiskyhunter(
        self,
        *,
        client: httpx.AsyncClient,
        semaphore: asyncio.Semaphore,
        distilleries: dict[str, dict[str, Any]],
        query_name: str,
        existing: EnrichedBottleData | None,
    ) -> tuple[EnrichedBottleData | None, dict[str, Any] | None]:
        matched = self._match_whiskyhunter_distillery(distilleries, query_name, existing)
        if matched is None:
            return existing, None

        slug = matched["slug"]
        wh_country = matched.get("country")
        wh_name = matched.get("name")
        pricing = await self._fetch_whiskyhunter_distillery_data(client, semaphore, slug)

        wh_avg_usd = pricing["avg_price_usd"] if pricing else None
        wh_price_range = pricing["price_range"] if pricing else None
        wh_aux = {
            "distillery": wh_name,
            "country": wh_country,
            "avg_price_usd": wh_avg_usd,
            "price_range": wh_price_range,
        }

        if existing is not None:
            added = False
            if existing.country is None and wh_country:
                existing.country = wh_country
                added = True
            if existing.distillery is None and wh_name:
                existing.distillery = wh_name
                added = True
            if existing.avg_price_usd is None and wh_avg_usd is not None:
                existing.avg_price_usd = wh_avg_usd
                added = True
            if existing.price_range is None and wh_price_range:
                existing.price_range = wh_price_range
                added = True
            if added:
                existing.source = _append_source(existing.source, "whiskyhunter")
            return existing, None

        return None, wh_aux

    # --- API 3: Open Food Facts API ---

    async def _lookup_openfoodfacts(
        self,
        client: httpx.AsyncClient,
        semaphore: asyncio.Semaphore,
        normalized_key: str,
        query_name: str,
    ) -> EnrichedBottleData | None:
        timeout = min(
            OPENFOODFACTS_TIMEOUT_SECONDS,
            float(self._settings.enrichment_timeout_seconds),
        )
        try:
            async with semaphore:
                resp = await client.get(
                    OPENFOODFACTS_SEARCH_URL,
                    params={
                        "search_terms": query_name,
                        "page_size": 5,
                        "fields": "product_name,brands,alcohol_value,nutriments,countries_en,url",
                    },
                    headers={
                        "User-Agent": OPENFOODFACTS_USER_AGENT,
                        "Accept": "application/json",
                    },
                    timeout=httpx.Timeout(timeout),
                )
            if resp.status_code != 200:
                logger.debug("OpenFoodFacts returned HTTP %d for '%s'", resp.status_code, query_name)
                return None
            payload = resp.json()
        except Exception as exc:
            logger.debug("OpenFoodFacts lookup failed for '%s' (fail-soft): %s", query_name, exc)
            return None

        if not isinstance(payload, dict):
            return None
        products = payload.get("products")
        if not isinstance(products, list):
            return None

        best_score = 0.0
        best_result: EnrichedBottleData | None = None

        for prod in products:
            if not isinstance(prod, dict):
                continue

            product_name = _clean_str(prod.get("product_name"))
            if not product_name:
                continue

            # Strict alcohol guard: reject non-alcohol food items
            nutriments = prod.get("nutriments") if isinstance(prod.get("nutriments"), dict) else {}
            abv = _parse_abv(prod.get("alcohol_value"))
            if abv is None:
                abv = _parse_abv(nutriments.get("alcohol_100g"))
            if abv is None:
                abv = _parse_abv(nutriments.get("alcohol_value"))
            if abv is None or not (3.0 <= abv <= 75.0):
                continue

            brands_raw = _clean_str(prod.get("brands"))
            first_brand = (
                _clean_str(brands_raw.split(",")[0], max_len=160) if brands_raw else None
            )
            cand_title = _prepend_brand_if_missing(first_brand, product_name)

            if not _attributes_compatible(query_name, cand_title):
                continue
            if not _has_brand_overlap(query_name, cand_title, brands_raw):
                continue

            score = _combined_text_score(query_name, cand_title)
            if score < 78.0 or score <= best_score:
                continue

            best_score = score
            country = self._parse_off_country(prod.get("countries_en"))
            c_attrs = extract_bottle_attributes(cand_title)
            age_years = float(sorted(c_attrs.ages)[0]) if c_attrs.ages else None
            raw_url = _clean_str(prod.get("url"), max_len=500)
            source_url = (
                raw_url
                if raw_url and raw_url.startswith(("http://", "https://"))
                else "https://world.openfoodfacts.org"
            )

            best_result = EnrichedBottleData(
                query_name=query_name,
                normalized_key=normalized_key,
                canonical_name=cand_title[:255],
                distillery=first_brand,
                country=country,
                age_years=age_years,
                abv=abv,
                source="openfoodfacts",
                source_url=source_url,
                found=True,
            )

        return best_result

    @staticmethod
    def _parse_off_country(raw_countries: Any) -> str | None:
        if isinstance(raw_countries, list):
            cleaned = [_clean_str(c, max_len=80) for c in raw_countries]
            valid = [c for c in cleaned if c]
            return valid[0] if valid else None
        if isinstance(raw_countries, str):
            parts = [_clean_str(p, max_len=80) for p in raw_countries.split(",")]
            valid = [p for p in parts if p]
            return valid[0] if valid else None
        return None

    # ------------------------------------------------------------------
    # Layer 3: Single Batched Gemini Fallback / Gap-Fill
    # ------------------------------------------------------------------

    @staticmethod
    def _needs_gemini_enrichment(hit: EnrichedBottleData) -> bool:
        return (
            hit.tasting_notes is None
            or hit.cask_type is None
            or (hit.avg_price_usd is None and hit.price_range is None)
        )

    async def _enrich_via_gemini_batch(
        self,
        keys: list[str],
        bottle_names: list[str],
    ) -> dict[str, EnrichedBottleData]:
        if not keys:
            return {}

        if self._gemini_batch_fn is not None:
            try:
                raw_map = await self._gemini_batch_fn(bottle_names)
            except Exception as exc:
                logger.warning("Injected gemini_batch_fn failed (fail-soft): %s", exc)
                return {}
            return self._normalize_injected_gemini_results(keys, bottle_names, raw_map)

        if not self._settings.is_gemini_configured:
            return {}

        output = await self._call_gemini_structured_batch(bottle_names)
        if output is None or not output.items:
            return {}

        return self._map_gemini_items_to_keys(keys, bottle_names, output.items)

    def _normalize_injected_gemini_results(
        self,
        keys: list[str],
        bottle_names: list[str],
        raw_map: dict[str, EnrichedBottleData],
    ) -> dict[str, EnrichedBottleData]:
        if not raw_map:
            return {}

        by_norm: dict[str, EnrichedBottleData] = {}
        for k, val in raw_map.items():
            if not isinstance(val, EnrichedBottleData):
                continue
            by_norm[k] = val
            norm_k = normalize_bottle_name(k)
            if norm_k:
                by_norm[norm_k] = val
            if val.normalized_key:
                by_norm[val.normalized_key] = val
            if val.query_name:
                q_norm = normalize_bottle_name(val.query_name)
                if q_norm:
                    by_norm[q_norm] = val

        mapped: dict[str, EnrichedBottleData] = {}
        for key, qname in zip(keys, bottle_names):
            hit = by_norm.get(key) or by_norm.get(qname)
            if hit is not None:
                mapped[key] = hit
        return mapped

    def _candidate_gemini_models(self) -> list[str]:
        ordered: list[str] = []
        for model in [
            self._settings.gemini_enrichment_model,
            "gemini-3.1-flash-lite",
            *self._settings.fallback_model_list,
        ]:
            clean = (model or "").strip()
            if clean and clean not in ordered and clean not in self._unavailable_gemini_models:
                ordered.append(clean)
        return ordered

    def _get_genai_client(self) -> genai.Client:
        if self._genai_client is None:
            timeout_ms = max(12, int(self._settings.enrichment_timeout_seconds) + 5) * 1000
            http_options = types.HttpOptions(
                timeout=timeout_ms,
                retry_options=types.HttpRetryOptions(attempts=1),
            )
            self._genai_client = genai.Client(
                api_key=self._settings.gemini_api_key.strip(),
                http_options=http_options,
            )
        return self._genai_client

    async def _call_gemini_structured_batch(
        self,
        bottle_names: list[str],
    ) -> BatchBottleEnrichmentOutput | None:
        models_to_try = self._candidate_gemini_models()
        if not models_to_try:
            return None

        prompt = GEMINI_BATCH_ENRICHMENT_PROMPT_TEMPLATE.format(
            bottle_names_json=json.dumps(bottle_names, ensure_ascii=False),
        )
        max_tokens = min(8192, max(2048, len(bottle_names) * 280))
        wait_timeout = max(15.0, float(self._settings.enrichment_timeout_seconds) + 8.0)
        client = self._get_genai_client()

        for idx, model in enumerate(models_to_try):
            t0 = time.perf_counter()
            try:
                result = await self._call_single_gemini_model(
                    client=client,
                    model=model,
                    prompt=prompt,
                    max_output_tokens=max_tokens,
                    wait_timeout=wait_timeout,
                    use_thinking_config=True,
                )
                logger.info(
                    "Gemini batch enrichment for %d bottles succeeded via %s in %.2fs",
                    len(bottle_names),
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
                        result = await self._call_single_gemini_model(
                            client=client,
                            model=model,
                            prompt=prompt,
                            max_output_tokens=max_tokens,
                            wait_timeout=wait_timeout,
                            use_thinking_config=False,
                        )
                        logger.info(
                            "Gemini batch enrichment for %d bottles succeeded via %s (no thinking_config) in %.2fs",
                            len(bottle_names),
                            model,
                            time.perf_counter() - t0,
                        )
                        return result
                    except Exception as inner_exc:
                        exc = inner_exc

                if _is_not_found_error(exc):
                    self._unavailable_gemini_models.add(model)
                    logger.warning(
                        "Gemini enrichment model %s unavailable (404); failing over",
                        model,
                    )
                    continue

                if _is_transient_error(exc):
                    logger.warning(
                        "Transient Gemini enrichment error on %s (%d/%d): %s",
                        model,
                        idx + 1,
                        len(models_to_try),
                        str(exc)[:180],
                    )
                    continue

                logger.warning(
                    "Gemini batch enrichment failed on %s (fail-soft): %s",
                    model,
                    str(exc)[:200],
                )
                return None

        logger.warning(
            "All Gemini enrichment models failed (%s); keeping free API results only",
            ", ".join(models_to_try),
        )
        return None

    async def _call_single_gemini_model(
        self,
        *,
        client: genai.Client,
        model: str,
        prompt: str,
        max_output_tokens: int,
        wait_timeout: float,
        use_thinking_config: bool,
    ) -> BatchBottleEnrichmentOutput:
        config_kwargs: dict[str, Any] = {
            "response_mime_type": "application/json",
            "response_schema": BatchBottleEnrichmentOutput,
            "temperature": 0.1,
            "max_output_tokens": max_output_tokens,
        }
        if use_thinking_config:
            tc = _thinking_config_for_model(model)
            if tc is not None:
                config_kwargs["thinking_config"] = tc

        config = types.GenerateContentConfig(**config_kwargs)
        response = await asyncio.wait_for(
            asyncio.to_thread(
                client.models.generate_content,
                model=model,
                contents=prompt,
                config=config,
            ),
            timeout=wait_timeout,
        )
        text = response.text
        if not text:
            raise ValueError(f"Gemini ({model}) returned an empty enrichment response.")
        return BatchBottleEnrichmentOutput.model_validate_json(text)

    def _map_gemini_items_to_keys(
        self,
        keys: list[str],
        bottle_names: list[str],
        items: list[GeminiBottleEnrichmentItem],
    ) -> dict[str, EnrichedBottleData]:
        key_to_query = dict(zip(keys, bottle_names))
        mapped: dict[str, EnrichedBottleData] = {}
        unmatched_items: list[GeminiBottleEnrichmentItem] = []

        for item in items:
            q_norm = normalize_bottle_name(item.query_name)
            c_norm = normalize_bottle_name(item.canonical_name)
            matched_key: str | None = None
            if q_norm in key_to_query and q_norm not in mapped:
                matched_key = q_norm
            elif c_norm in key_to_query and c_norm not in mapped:
                matched_key = c_norm

            if matched_key is not None:
                mapped[matched_key] = self._gemini_item_to_enriched(
                    matched_key, key_to_query[matched_key], item
                )
            else:
                unmatched_items.append(item)

        # Fallback fuzzy matching for any slightly altered query_name echoes
        remaining_keys = [k for k in keys if k not in mapped]
        for item in unmatched_items:
            if not remaining_keys:
                break
            q_norm = normalize_bottle_name(item.query_name)
            best_key: str | None = None
            best_score = 0.0
            for cand_key in remaining_keys:
                score = fuzz.ratio(q_norm, cand_key)
                if score > best_score:
                    best_score = score
                    best_key = cand_key
            if best_key is not None and best_score >= 82.0:
                mapped[best_key] = self._gemini_item_to_enriched(
                    best_key, key_to_query[best_key], item
                )
                remaining_keys.remove(best_key)

        return mapped

    @staticmethod
    def _gemini_item_to_enriched(
        normalized_key: str,
        original_query_name: str,
        item: GeminiBottleEnrichmentItem,
    ) -> EnrichedBottleData:
        canonical = _clean_str(item.canonical_name, max_len=255) or original_query_name
        avg_price_usd = _parse_price(item.avg_price_usd)
        return EnrichedBottleData(
            query_name=original_query_name,
            normalized_key=normalized_key,
            canonical_name=canonical,
            distillery=_clean_str(item.distillery, max_len=160),
            category=_clean_str(item.category, max_len=80),
            region=_clean_str(item.region, max_len=120),
            country=_clean_str(item.country, max_len=80),
            age_years=_parse_age(item.age_years),
            abv=_parse_abv(item.abv),
            cask_type=_clean_str(item.cask_type, max_len=240),
            tasting_notes=_clean_str(item.tasting_notes),
            avg_price_usd=avg_price_usd,
            price_range=_normalize_price_range_to_inr(item.price_range, avg_price_usd),
            peated=item.peated if isinstance(item.peated, bool) else _parse_bool(item.peated),
            source="gemini",
            source_url=None,
            found=bool(item.found),
        )

    @staticmethod
    def _merge_free_and_gemini(
        *,
        key: str,
        query_name: str,
        free_hit: EnrichedBottleData | None,
        gem_hit: EnrichedBottleData | None,
        wh_aux: dict[str, Any] | None = None,
    ) -> EnrichedBottleData | None:
        if free_hit is not None:
            if gem_hit is None or not gem_hit.found:
                return free_hit

            # Keep verified free-API fields (abv, age_years, distillery, region, country) when non-null,
            # and fill missing fields from Gemini.
            return EnrichedBottleData(
                query_name=query_name,
                normalized_key=key,
                canonical_name=free_hit.canonical_name,
                distillery=free_hit.distillery or gem_hit.distillery,
                category=free_hit.category or gem_hit.category,
                region=free_hit.region or gem_hit.region,
                country=free_hit.country or gem_hit.country,
                age_years=free_hit.age_years if free_hit.age_years is not None else gem_hit.age_years,
                abv=free_hit.abv if free_hit.abv is not None else gem_hit.abv,
                cask_type=free_hit.cask_type or gem_hit.cask_type,
                tasting_notes=free_hit.tasting_notes or gem_hit.tasting_notes,
                avg_price_usd=(
                    free_hit.avg_price_usd
                    if free_hit.avg_price_usd is not None
                    else gem_hit.avg_price_usd
                ),
                price_range=free_hit.price_range or gem_hit.price_range,
                peated=free_hit.peated if free_hit.peated is not None else gem_hit.peated,
                source=_append_source(free_hit.source, "gemini"),
                source_url=free_hit.source_url or gem_hit.source_url,
                found=True,
            )

        if gem_hit is not None and gem_hit.found:
            merged = EnrichedBottleData(
                query_name=query_name,
                normalized_key=key,
                canonical_name=gem_hit.canonical_name or query_name,
                distillery=gem_hit.distillery,
                category=gem_hit.category,
                region=gem_hit.region,
                country=gem_hit.country,
                age_years=gem_hit.age_years,
                abv=gem_hit.abv,
                cask_type=gem_hit.cask_type,
                tasting_notes=gem_hit.tasting_notes,
                avg_price_usd=gem_hit.avg_price_usd,
                price_range=gem_hit.price_range,
                peated=gem_hit.peated,
                source="gemini",
                source_url=gem_hit.source_url,
                found=True,
            )
            if wh_aux:
                added = False
                if merged.country is None and wh_aux.get("country"):
                    merged.country = wh_aux["country"]
                    added = True
                if merged.distillery is None and wh_aux.get("distillery"):
                    merged.distillery = wh_aux["distillery"]
                    added = True
                if merged.avg_price_usd is None and wh_aux.get("avg_price_usd") is not None:
                    merged.avg_price_usd = wh_aux["avg_price_usd"]
                    added = True
                if merged.price_range is None and wh_aux.get("price_range"):
                    merged.price_range = wh_aux["price_range"]
                    added = True
                if added:
                    merged.source = _append_source(merged.source, "whiskyhunter")
            return merged

        # If Gemini explicitly marked found=False, do not fabricate a bottle from distillery-only data.
        if gem_hit is not None and not gem_hit.found:
            return None

        # Offline / Gemini-unavailable fallback: only return Whisky Hunter if real auction pricing was fetched.
        if wh_aux and (wh_aux.get("avg_price_usd") is not None or wh_aux.get("price_range")):
            return EnrichedBottleData(
                query_name=query_name,
                normalized_key=key,
                canonical_name=query_name,
                distillery=wh_aux.get("distillery"),
                country=wh_aux.get("country"),
                avg_price_usd=wh_aux.get("avg_price_usd"),
                price_range=wh_aux.get("price_range"),
                source="whiskyhunter",
                source_url="https://whiskyhunter.net",
                found=True,
            )

        return None
