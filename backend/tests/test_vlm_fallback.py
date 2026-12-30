from __future__ import annotations

import pytest

from app.services.vlm_client import GeminiVLMClient, TileDetectionOutput


@pytest.mark.asyncio
async def test_gemini_client_falls_back_on_503_and_remembers_healthy_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = GeminiVLMClient(
        api_key="test-key",
        model="gemini-3.5-flash-lite",
        fallback_models=["gemini-2.5-flash", "gemini-3.8-flash"],
        timeout_seconds=15,
    )

    attempted: list[str] = []

    async def fake_call_single_model(*, model: str, **_kwargs):
        attempted.append(model)
        if model == "gemini-3.5-flash-lite":
            raise RuntimeError("503 UNAVAILABLE: This model is currently experiencing high demand.")
        return TileDetectionOutput(bottles=[])

    monkeypatch.setattr(client, "_call_single_model", fake_call_single_model)

    # First call hits 503 on primary, automatically fails over to gemini-2.5-flash
    res1 = await client.detect_bottles_in_tile(b"fake-jpeg", 0, 1)
    assert res1 == []
    assert attempted == ["gemini-3.5-flash-lite", "gemini-2.5-flash"]
    assert client.model_name == "gemini-2.5-flash"

    # Second call goes straight to healthy gemini-2.5-flash without wasting time on degraded primary
    attempted.clear()
    res2 = await client.detect_bottles_in_tile(b"fake-jpeg", 0, 1)
    assert res2 == []
    assert attempted == ["gemini-2.5-flash"]
