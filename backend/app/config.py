from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parent.parent

VLMProviderLiteral = Literal["gemini", "clairic_yolo"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    vlm_provider: VLMProviderLiteral = "gemini"

    # Google Gemini settings (used when VLM_PROVIDER=gemini)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_refine_model: str = ""
    gemini_fallback_models: str = "gemini-3.5-flash-lite,gemini-3.8-flash,gemini-helium"
    vlm_timeout_seconds: int = 30

    # Local YOLO11s + Cloudflare Clairic settings (used when VLM_PROVIDER=clairic_yolo)
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = ""
    clairic_model: str = "@cf/cloudflare/clairic"
    clairic_timeout_seconds: int = 90
    clairic_crop_batch_size: int = 8
    clairic_crop_max_height: int = 512

    yolo_model: str = "yolo11s.pt"
    yolo_imgsz: int = 1280
    yolo_conf: float = 0.25
    yolo_device: str = "auto"

    # Background bottle enrichment (SQLite cache -> free whisky APIs -> cheapest Gemini batch fallback)
    enrichment_enabled: bool = True
    gemini_enrichment_model: str = "gemini-3.5-flash-lite"
    enrichment_timeout_seconds: int = 12

    max_tiles: int = 6
    max_refinement_crops: int = 8
    tile_overlap: float = 0.18
    vlm_concurrency: int = 2
    scan_worker_concurrency: int = 2

    upload_dir: str = "data/uploads"
    database_path: str = "data/smac.db"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @field_validator("vlm_provider", mode="before")
    @classmethod
    def _normalize_provider(cls, value: object) -> object:
        if isinstance(value, str):
            norm = value.strip().lower()
            # Map removed Option 1 alias cleanly so existing .env files keep working
            if norm == "clairic":
                return "clairic_yolo"
            return norm
        return value

    @property
    def is_gemini_configured(self) -> bool:
        key = self.gemini_api_key.strip()
        return bool(key) and key != "your_gemini_api_key_here"

    @property
    def is_clairic_configured(self) -> bool:
        acct = self.cloudflare_account_id.strip()
        token = self.cloudflare_api_token.strip()
        return (
            bool(acct)
            and bool(token)
            and acct != "your_cloudflare_account_id"
            and token != "your_cloudflare_api_token"
        )

    @property
    def is_vlm_configured(self) -> bool:
        if self.vlm_provider == "clairic_yolo":
            return self.is_clairic_configured
        return self.is_gemini_configured

    @property
    def active_model_name(self) -> str:
        if self.vlm_provider == "clairic_yolo":
            model = self.clairic_model.strip() or "@cf/cloudflare/clairic"
            return f"yolo11s + {model}"
        return self.gemini_model

    @property
    def effective_refine_model(self) -> str:
        if self.vlm_provider == "clairic_yolo":
            return self.clairic_model.strip() or "@cf/cloudflare/clairic"
        return self.gemini_refine_model.strip() or self.gemini_model

    @property
    def fallback_model_list(self) -> list[str]:
        return [m.strip() for m in self.gemini_fallback_models.split(",") if m.strip()]

    @property
    def resolved_upload_dir(self) -> Path:
        path = Path(self.upload_dir)
        return path if path.is_absolute() else BACKEND_ROOT / path

    @property
    def resolved_database_path(self) -> Path:
        path = Path(self.database_path)
        return path if path.is_absolute() else BACKEND_ROOT / path

    @property
    def resolved_yolo_weights_path(self) -> Path:
        raw = Path(self.yolo_model)
        if raw.is_absolute():
            return raw
        models_dir = self.resolved_database_path.parent / "models"
        models_dir.mkdir(parents=True, exist_ok=True)
        return models_dir / raw.name

    @property
    def database_url(self) -> str:
        return f"sqlite+aiosqlite:///{self.resolved_database_path}"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
