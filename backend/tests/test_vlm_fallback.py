from __future__ import annotations

import pytest

from app.services.vlm_client import (
    GeminiVLMClient,
    TileDetectionOutput,
    _recover_partial_tile_output,
)


def test_recover_partial_tile_output_salvages_complete_bottles() -> None:
    truncated = """{
  "bottles": [
    {
      "canonical_name": "Lagavulin 16 Year Old",
      "brand": "Lagavulin",
      "confidence": 0.92,
      "curved_or_occluded": false,
      "box_2d": [100, 100, 500, 250]
    },
    {
      "canonical_name": "Blanton's Single Barrel",
      "brand": "Blanton's",
      "raw_visible_text": "...LANTON'S {curved}",
      "confidence": 0.85,
      "curved_or_occluded": true,
      "box_2d": [100, 300, 500, 460]
    },
    {
      "canonical_name": "Truncated Bottle",
      "curved_or_occluded": true"""

    recovered = _recover_partial_tile_output(truncated)
    assert recovered is not None
    assert len(recovered.bottles) == 2
    assert recovered.bottles[0].canonical_name == "Lagavulin 16 Year Old"
    assert recovered.bottles[1].canonical_name == "Blanton's Single Barrel"


@pytest.mark.asyncio
async def test_gemini_client_retries_503_skips_404_and_remembers_healthy_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("app.services.vlm_client.asyncio.sleep", no_sleep)

    client = GeminiVLMClient(
        api_key="test-key",
        model="gemini-3.5-flash-lite",
        fallback_models=["retired-model-404", "gemini-3.8-flash"],
        timeout_seconds=15,
    )

    attempted: list[str] = []

    async def fake_call_single_model(*, model: str, **_kwargs):
        attempted.append(model)
        if model == "gemini-3.5-flash-lite":
            raise RuntimeError("503 UNAVAILABLE: This model is currently experiencing high demand.")
        if model == "retired-model-404":
            raise RuntimeError("404 NOT_FOUND: This model is no longer available.")
        return TileDetectionOutput(bottles=[])

    monkeypatch.setattr(client, "_call_single_model", fake_call_single_model)

    # First call retries primary 3x on 503, skips 404 immediately (1x), succeeds on gemini-3.8-flash
    res1 = await client.detect_bottles_in_tile(b"fake-jpeg", 0, 1)
    assert res1 == []
    assert attempted == [
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash-lite",
        "retired-model-404",
        "gemini-3.8-flash",
    ]
    assert client.model_name == "gemini-3.8-flash"

    # Second call goes straight to healthy gemini-3.8-flash and never touches 404 model again
    attempted.clear()
    res2 = await client.detect_bottles_in_tile(b"fake-jpeg", 0, 1)
    assert res2 == []
    assert attempted == ["gemini-3.8-flash"]
