from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.services.matcher import (
    extract_bottle_attributes,
    match_bottles_to_wishlist,
    normalize_bottle_name,
)
from app.services.vlm_client import MatchVerificationDecision


@dataclass
class DummyBottle:
    id: str
    canonical_name: str
    brand: str | None = None
    expression: str | None = None
    age_or_vintage: str | None = None
    category: str | None = None
    raw_visible_text: str | None = None
    visual_cues: str | None = None
    confidence: float = 0.85
    curved_or_occluded: bool = False


@dataclass
class DummyItem:
    id: str
    name: str
    normalized_name: str = ""
    brand: str | None = None
    category: str | None = None
    notes: str | None = None

    def __post_init__(self) -> None:
        if not self.normalized_name:
            self.normalized_name = normalize_bottle_name(self.name)


def test_normalize_bottle_name_standardizes_ages_and_accents() -> None:
    assert normalize_bottle_name("The Macallan 12yo") == "macallan 12 year"
    assert normalize_bottle_name("Lagavulin 16 Years Old") == "lagavulin 16 year"
    assert normalize_bottle_name("Fortaleza Añejo") == "fortaleza anejo"
    assert normalize_bottle_name("Blanton's Single Barrel") == "blantons single barrel"


def test_extract_bottle_attributes() -> None:
    attrs = extract_bottle_attributes("The Macallan 18 Year Old Sherry Oak")
    assert 18 in attrs.ages
    assert "sherry oak" in attrs.variant_tags

    wine = extract_bottle_attributes("Caymus Cabernet Sauvignon 2021")
    assert 2021 in wine.vintages
    assert "cabernet sauvignon" in wine.variant_tags


@pytest.mark.asyncio
async def test_deterministic_exact_likely_and_near_miss_matching() -> None:
    bottles = [
        DummyBottle(
            id="b1",
            canonical_name="Lagavulin 16 Year Old Single Malt Scotch Whisky",
            brand="Lagavulin",
            age_or_vintage="16",
            raw_visible_text="...GAVULIN 16...",
            confidence=0.91,
            curved_or_occluded=True,
        ),
        DummyBottle(
            id="b2",
            canonical_name="Lagavulin 8 Year Old",
            brand="Lagavulin",
            age_or_vintage="8",
            raw_visible_text="LAGAVULIN 8",
            confidence=0.90,
        ),
        DummyBottle(
            id="b3",
            canonical_name="Weller Special Reserve Bourbon",
            brand="Weller",
            expression="Special Reserve",
            raw_visible_text="WELLER SPECIAL RESERVE",
            confidence=0.92,
        ),
        DummyBottle(
            id="b4",
            canonical_name="Caymus Cabernet Sauvignon 2022",
            brand="Caymus",
            expression="Cabernet Sauvignon",
            age_or_vintage="2022",
            raw_visible_text="CAYMUS 2022",
            confidence=0.88,
        ),
        DummyBottle(
            id="b5",
            canonical_name="Casamigos Blanco Tequila",
            brand="Casamigos",
            expression="Blanco",
            raw_visible_text="CASAMIGOS BLANCO",
            confidence=0.93,
        ),
    ]

    wishlist = [
        DummyItem(id="w1", name="Lagavulin 16"),
        DummyItem(id="w2", name="Weller Antique 107"),
        DummyItem(id="w3", name="Caymus Cabernet Sauvignon 2021"),
        DummyItem(id="w4", name="Casamigos Reposado"),
    ]

    results = await match_bottles_to_wishlist(bottles, wishlist, vlm_client=None)
    by_pair = {(r.detected_bottle_id, r.wishlist_item_id): r for r in results}

    assert by_pair[("b1", "w1")].match_type == "exact"
    assert by_pair[("b2", "w1")].match_type == "near_miss"
    assert "8 yr" in (by_pair[("b2", "w1")].variant_diff or "")
    assert "16 yr" in (by_pair[("b2", "w1")].variant_diff or "")

    assert by_pair[("b3", "w2")].match_type == "near_miss"
    assert by_pair[("b4", "w3")].match_type == "near_miss"
    assert "2022" in (by_pair[("b4", "w3")].variant_diff or "")
    assert by_pair[("b5", "w4")].match_type == "near_miss"


@pytest.mark.asyncio
async def test_vlm_guardrail_downgrades_conflicting_age_exact() -> None:
    class OverconfidentVLM:
        @property
        def model_name(self) -> str:
            return "mock"

        async def verify_matches(self, candidates):
            return [
                MatchVerificationDecision(
                    detected_bottle_id=c.bottle.id,
                    wishlist_item_id=c.wishlist_item.id,
                    match_type="exact",
                    confidence=0.95,
                    reason="Looks like Macallan",
                )
                for c in candidates
            ]

    bottles = [DummyBottle(id="b1", canonical_name="Macallan 15 Double Cask", brand="Macallan", age_or_vintage="15")]
    wishlist = [DummyItem(id="w1", name="Macallan 12 Double Cask")]

    results = await match_bottles_to_wishlist(bottles, wishlist, vlm_client=OverconfidentVLM())  # type: ignore[arg-type]
    assert len(results) == 1
    assert results[0].match_type == "near_miss"
    assert results[0].variant_diff is not None and "15 yr" in results[0].variant_diff
