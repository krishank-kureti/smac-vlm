from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from rapidfuzz import fuzz

if TYPE_CHECKING:
    from app.services.vlm_client import MatchVerificationDecision, VLMClient


class BottleLike(Protocol):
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


class WishlistItemLike(Protocol):
    id: str
    name: str
    normalized_name: str
    brand: str | None
    category: str | None
    notes: str | None


STOP_PHRASES = (
    "kentucky straight bourbon whiskey",
    "kentucky straight rye whiskey",
    "single malt scotch whisky",
    "single malt scotch whiskey",
    "blended scotch whisky",
    "blended scotch whiskey",
    "straight bourbon whiskey",
    "straight rye whiskey",
    "small batch bourbon",
    "tennessee whiskey",
    "irish whiskey",
    "japanese whisky",
    "scotch whisky",
    "scotch whiskey",
    "single malt",
    "bourbon whiskey",
    "rye whiskey",
    "whisky",
    "whiskey",
    "spirits",
    "distillery",
    "distilled",
    "imported",
    "original",
    "750ml",
    "700ml",
    "1000ml",
    "1l",
)

# Mutually exclusive expression groups where crossing groups signals a near-miss
VARIANT_GROUPS: dict[str, tuple[str, ...]] = {
    "tequila_age": ("blanco", "silver", "plata", "reposado", "anejo", "extra anejo", "cristalino", "joven"),
    "color_label": (
        "red label",
        "black label",
        "double black",
        "green label",
        "gold label",
        "blue label",
        "platinum label",
        "white label",
    ),
    "cask_finish": (
        "double cask",
        "triple cask",
        "sherry oak",
        "sherry cask",
        "port wood",
        "port cask",
        "bourbon cask",
        "rum cask",
        "mizunara",
        "quarter cask",
        "pedro ximenez",
        "oloroso",
    ),
    "weller_line": ("special reserve", "antique 107", "antique", "full proof", "single barrel", "cypb", "12 year"),
    "cognac_grade": ("vs", "vsop", "napoleon", "xo", "paradis"),
    "wine_varietal": (
        "cabernet sauvignon",
        "pinot noir",
        "chardonnay",
        "sauvignon blanc",
        "merlot",
        "syrah",
        "shiraz",
        "malbec",
        "riesling",
        "zinfandel",
        "champagne",
        "prosecco",
        "rose",
        "brut",
    ),
    "grain_style": ("bourbon", "rye", "wheat", "wheated"),
}

ALL_VARIANT_TAGS: tuple[str, ...] = tuple(
    sorted(
        {tag for group in VARIANT_GROUPS.values() for tag in group}
        | {
            "single barrel",
            "small batch",
            "barrel proof",
            "cask strength",
            "bottled in bond",
            "full proof",
            "reserve",
            "rare",
            "select",
            "estate",
            "gran reserva",
            "reserva",
            "crianza",
        },
        key=len,
        reverse=True,
    )
)


@dataclass(slots=True)
class BottleAttributes:
    ages: set[int] = field(default_factory=set)
    vintages: set[int] = field(default_factory=set)
    proofs: set[int] = field(default_factory=set)
    variant_tags: set[str] = field(default_factory=set)


@dataclass(slots=True)
class CandidatePair:
    bottle: BottleLike
    wishlist_item: WishlistItemLike
    fuzzy_score: float
    brand_overlap: bool
    partial_text_score: float
    bottle_attrs: BottleAttributes
    item_attrs: BottleAttributes


@dataclass(slots=True)
class MatchResult:
    detected_bottle_id: str
    wishlist_item_id: str
    match_type: str  # "exact" | "likely" | "near_miss"
    confidence: float
    fuzzy_score: float
    reason: str
    variant_diff: str | None = None


def strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def normalize_bottle_name(text: str) -> str:
    """Produce a clean lowercase canonical key for bottle names."""
    s = strip_accents(text).lower().strip()
    s = s.replace("&", " and ")
    s = re.sub(r"['’`]", "", s)
    # Standardize age expressions: 12yo, 12 y.o., 12-yr, 12 years old -> 12 year
    s = re.sub(r"\b(\d{1,2})\s*(?:y\.?o\.?|yrs?\.?|years?(?:\s+old)?)\b", r"\1 year", s)
    s = re.sub(r"[^a-z0-9.\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if s.startswith("the "):
        s = s[4:]
    return s


def core_matching_text(text: str) -> str:
    """Strip generic spirit category filler words to focus fuzzy comparison on brand/expression."""
    s = normalize_bottle_name(text)
    for phrase in STOP_PHRASES:
        s = re.sub(rf"\b{re.escape(phrase)}\b", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s or normalize_bottle_name(text)


def extract_bottle_attributes(text: str, explicit_age_or_vintage: str | None = None) -> BottleAttributes:
    combined = normalize_bottle_name(f"{text} {explicit_age_or_vintage or ''}")
    attrs = BottleAttributes()

    # 4-digit vintage years (1950..2035)
    for m in re.finditer(r"\b(19[5-9]\d|20[0-3]\d)\b", combined):
        attrs.vintages.add(int(m.group(1)))

    # Explicit proof (e.g. "107 proof", "antique 107", "100 proof", "wild turkey 101")
    for m in re.finditer(r"\b(\d{2,3})\s*proof\b", combined):
        attrs.proofs.add(int(m.group(1)))
    for m in re.finditer(r"\b(?:antique|barrel|full|turkey)\s+(10[0-9]|1[1-5]\d)\b", combined):
        attrs.proofs.add(int(m.group(1)))

    # Explicit age statements: "12 year" or standalone 1-2 digit numbers commonly used as age (e.g. "Lagavulin 16")
    for m in re.finditer(r"\b(\d{1,2})\s+year\b", combined):
        val = int(m.group(1))
        if 2 <= val <= 60:
            attrs.ages.add(val)

    # Standalone numeric tokens in spirits (e.g. "Macallan 12", "Blanton's" has none, "Lagavulin 16")
    # Exclude numbers already tagged as proof or part of "no 7" / "batch 4" / "lot 12"
    cleaned_for_standalone = re.sub(r"\b(?:no|num|batch|lot|barrel|cask|edition|release)\s+\d+\b", " ", combined)
    for m in re.finditer(r"\b(\d{1,2})\b", cleaned_for_standalone):
        val = int(m.group(1))
        if 3 <= val <= 50 and val not in attrs.proofs:
            attrs.ages.add(val)

    for tag in ALL_VARIANT_TAGS:
        if re.search(rf"\b{re.escape(tag)}\b", combined):
            attrs.variant_tags.add(tag)

    return attrs


def _brand_tokens(name: str, explicit_brand: str | None = None) -> set[str]:
    source = explicit_brand or core_matching_text(name)
    norm = core_matching_text(source)
    tokens = [t for t in norm.split() if len(t) >= 3 and not t.isdigit() and t != "year"]
    # First 2 distinctive tokens usually capture the producer/distillery
    return set(tokens[:3])


def detect_variant_difference(
    bottle_attrs: BottleAttributes,
    item_attrs: BottleAttributes,
) -> str | None:
    """Return a crisp human-readable diff if bottle and wishlist item conflict on age/vintage/variant."""
    if bottle_attrs.ages and item_attrs.ages and not (bottle_attrs.ages & item_attrs.ages):
        b_age = sorted(bottle_attrs.ages)[0]
        i_age = sorted(item_attrs.ages)[0]
        return f"Age: {b_age} yr detected vs {i_age} yr wanted"

    if bottle_attrs.vintages and item_attrs.vintages and not (bottle_attrs.vintages & item_attrs.vintages):
        b_v = sorted(bottle_attrs.vintages)[0]
        i_v = sorted(item_attrs.vintages)[0]
        return f"Vintage: {b_v} detected vs {i_v} wanted"

    if bottle_attrs.proofs and item_attrs.proofs and not (bottle_attrs.proofs & item_attrs.proofs):
        b_p = sorted(bottle_attrs.proofs)[0]
        i_p = sorted(item_attrs.proofs)[0]
        return f"Proof: {b_p} detected vs {i_p} wanted"

    for group_name, tags in VARIANT_GROUPS.items():
        group_set = set(tags)
        b_tags = bottle_attrs.variant_tags & group_set
        i_tags = item_attrs.variant_tags & group_set
        if b_tags and i_tags and not (b_tags & i_tags):
            b_label = ", ".join(sorted(b_tags)).title()
            i_label = ", ".join(sorted(i_tags)).title()
            label_kind = "Varietal" if group_name == "wine_varietal" else "Variant"
            return f"{label_kind}: {b_label} vs {i_label}"

    return None


def generate_candidate_pairs(
    bottles: list[BottleLike],
    wishlist_items: list[WishlistItemLike],
    min_score: float = 52.0,
) -> list[CandidatePair]:
    """Shortlist plausible matches and same-brand near-misses between detected bottles and wishlist items."""
    candidates: list[CandidatePair] = []

    item_cache = [
        (
            item,
            core_matching_text(item.name),
            _brand_tokens(item.name, item.brand),
            extract_bottle_attributes(item.name),
        )
        for item in wishlist_items
    ]

    for bottle in bottles:
        b_full = " ".join(
            part for part in (bottle.canonical_name, bottle.expression, bottle.age_or_vintage) if part
        )
        b_core = core_matching_text(b_full or bottle.canonical_name)
        b_brand_tokens = _brand_tokens(bottle.canonical_name, bottle.brand)
        b_attrs = extract_bottle_attributes(b_full, bottle.age_or_vintage)
        b_raw_norm = normalize_bottle_name(bottle.raw_visible_text or "")

        for item, i_core, i_brand_tokens, i_attrs in item_cache:
            token_set = fuzz.token_set_ratio(b_core, i_core)
            token_sort = fuzz.token_sort_ratio(b_core, i_core)
            w_ratio = fuzz.WRatio(b_core, i_core)
            fuzzy_score = round(0.45 * token_set + 0.30 * token_sort + 0.25 * w_ratio, 1)

            # Check partial curved-label fragments (e.g. "...GAVULIN 16..." inside "lagavulin 16 year")
            partial_score = 0.0
            if len(b_raw_norm) >= 4:
                fragments = [tok for tok in b_raw_norm.split() if len(tok) >= 4]
                if fragments:
                    partial_score = float(fuzz.partial_ratio(b_raw_norm, i_core))
                    # Boost if distinctive fragment is a clean substring of wishlist item
                    if any(len(frag) >= 5 and frag in i_core for frag in fragments):
                        partial_score = max(partial_score, 78.0)

            brand_overlap = bool(b_brand_tokens and i_brand_tokens and (b_brand_tokens & i_brand_tokens))
            effective_score = max(fuzzy_score, round(partial_score * 0.85, 1))

            if effective_score >= min_score or (brand_overlap and effective_score >= 38.0):
                candidates.append(
                    CandidatePair(
                        bottle=bottle,
                        wishlist_item=item,
                        fuzzy_score=effective_score,
                        brand_overlap=brand_overlap,
                        partial_text_score=partial_score,
                        bottle_attrs=b_attrs,
                        item_attrs=i_attrs,
                    )
                )

    candidates.sort(key=lambda c: c.fuzzy_score, reverse=True)
    # Keep top candidates per bottle so huge shelves don't flood the VLM matcher
    per_bottle_counts: dict[str, int] = {}
    pruned: list[CandidatePair] = []
    for cand in candidates:
        cnt = per_bottle_counts.get(cand.bottle.id, 0)
        if cnt < 3:
            pruned.append(cand)
            per_bottle_counts[cand.bottle.id] = cnt + 1

    return pruned[:60]


def deterministic_classify_candidate(cand: CandidatePair) -> MatchResult | None:
    """Deterministic spirits/wine classifier used as baseline and offline fallback."""
    variant_diff = detect_variant_difference(cand.bottle_attrs, cand.item_attrs)
    score = cand.fuzzy_score
    b = cand.bottle

    if variant_diff is not None:
        if cand.brand_overlap or score >= 52.0:
            conf = min(0.92, max(0.55, (score / 100.0) * 0.85 + b.confidence * 0.15))
            return MatchResult(
                detected_bottle_id=b.id,
                wishlist_item_id=cand.wishlist_item.id,
                match_type="near_miss",
                confidence=round(conf, 2),
                fuzzy_score=score,
                reason=f"Same producer/line detected ({b.canonical_name}), but variant differs ({variant_diff}).",
                variant_diff=variant_diff,
            )
        return None

    # No explicit variant conflict
    if score >= 84.0 and b.confidence >= 0.65:
        conf = min(0.98, round(0.6 * (score / 100.0) + 0.4 * b.confidence, 2))
        text_note = f' (label text: "{b.raw_visible_text}")' if b.raw_visible_text else ""
        return MatchResult(
            detected_bottle_id=b.id,
            wishlist_item_id=cand.wishlist_item.id,
            match_type="exact",
            confidence=conf,
            fuzzy_score=score,
            reason=f"Strong name and expression match for {cand.wishlist_item.name}{text_note}.",
            variant_diff=None,
        )

    if score >= 66.0 or (cand.partial_text_score >= 76.0 and b.curved_or_occluded):
        conf = min(0.86, max(0.48, round(0.55 * (score / 100.0) + 0.45 * b.confidence, 2)))
        cues = f" Curved/partial text '{b.raw_visible_text}'." if b.raw_visible_text else ""
        return MatchResult(
            detected_bottle_id=b.id,
            wishlist_item_id=cand.wishlist_item.id,
            match_type="likely",
            confidence=conf,
            fuzzy_score=score,
            reason=f"Probable match to {cand.wishlist_item.name} from detected bottle '{b.canonical_name}'.{cues}",
            variant_diff=None,
        )

    return None


async def match_bottles_to_wishlist(
    bottles: list[BottleLike],
    wishlist_items: list[WishlistItemLike],
    vlm_client: VLMClient | None = None,
) -> list[MatchResult]:
    """
    Hybrid wishlist matching:
    1. Generate shortlisted candidates via normalized fuzzy + partial curved-text + brand overlap.
    2. Use Gemini structured verification (when available) to adjudicate exact/likely/near_miss
       with spirits/wine domain reasoning, enforcing deterministic variant guardrails.
    3. Deduplicate so each (bottle, wishlist_item) pair produces at most one clean match.
    """
    if not bottles or not wishlist_items:
        return []

    candidates = generate_candidate_pairs(bottles, wishlist_items)
    if not candidates:
        return []

    cand_by_key = {(c.bottle.id, c.wishlist_item.id): c for c in candidates}
    results_by_key: dict[tuple[str, str], MatchResult] = {}

    vlm_decisions: list[MatchVerificationDecision] = []
    if vlm_client is not None:
        try:
            vlm_decisions = await vlm_client.verify_matches(candidates)
        except Exception:
            vlm_decisions = []

    if vlm_decisions:
        for dec in vlm_decisions:
            key = (dec.detected_bottle_id, dec.wishlist_item_id)
            cand = cand_by_key.get(key)
            if cand is None or dec.match_type == "none":
                continue

            match_type = dec.match_type
            variant_diff = dec.variant_diff
            reason = dec.reason.strip() or f"Matched {cand.bottle.canonical_name} to {cand.wishlist_item.name}."

            # Guardrail: if deterministic attribute parser caught an explicit age/vintage/variant conflict,
            # prevent accidental promotion to "exact"
            det_diff = detect_variant_difference(cand.bottle_attrs, cand.item_attrs)
            if det_diff and match_type == "exact":
                match_type = "near_miss"
                variant_diff = variant_diff or det_diff

            results_by_key[key] = MatchResult(
                detected_bottle_id=dec.detected_bottle_id,
                wishlist_item_id=dec.wishlist_item_id,
                match_type=match_type,
                confidence=round(max(0.0, min(1.0, dec.confidence)), 2),
                fuzzy_score=cand.fuzzy_score,
                reason=reason,
                variant_diff=variant_diff if match_type == "near_miss" else None,
            )
    else:
        for cand in candidates:
            classified = deterministic_classify_candidate(cand)
            if classified is not None:
                results_by_key[(cand.bottle.id, cand.wishlist_item.id)] = classified

    # Sort exact -> likely -> near_miss, then confidence descending
    rank = {"exact": 0, "likely": 1, "near_miss": 2}
    ordered = sorted(
        results_by_key.values(),
        key=lambda r: (rank.get(r.match_type, 3), -r.confidence, -r.fuzzy_score),
    )
    return ordered
