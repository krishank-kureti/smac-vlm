from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_refine_model: str = ""
    gemini_fallback_models: str = "gemini-3.5-flash-lite,gemini-2.5-flash,gemini-3.8-flash"
    vlm_timeout_seconds: int = 25

    max_tiles: int = 6
    max_refinement_crops: int = 8
    tile_overlap: float = 0.18
    vlm_concurrency: int = 2
    scan_worker_concurrency: int = 2

    upload_dir: str = "data/uploads"
    database_path: str = "data/smac.db"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def is_gemini_configured(self) -> bool:
        key = self.gemini_api_key.strip()
        return bool(key) and key != "your_gemini_api_key_here"

    @property
    def effective_refine_model(self) -> str:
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
    def database_url(self) -> str:
        return f"sqlite+aiosqlite:///{self.resolved_database_path}"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
