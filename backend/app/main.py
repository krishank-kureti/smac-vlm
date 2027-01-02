from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s:     %(name)s - %(message)s",
)

from app.config import Settings, get_settings
from app.database import create_engine_and_sessionmaker, init_db
from app.routers import scans, wishlists
from app.schemas import HealthOut
from app.services.bottle_enrichment import BottleEnrichmentService
from app.services.scan_worker import ScanWorker
from app.services.vlm_client import ClairicVLMClient, VLMClient
from app.services.yolo_detector import BottleDetector


def create_app(
    *,
    settings: Settings | None = None,
    database_url: str | None = None,
    upload_dir: Path | None = None,
    vlm_client: VLMClient | None = None,
    clairic_client: ClairicVLMClient | None = None,
    bottle_detector: BottleDetector | None = None,
    enrichment_service: BottleEnrichmentService | None = None,
    seed_default_wishlist: bool = True,
) -> FastAPI:
    cfg = settings or get_settings()
    resolved_upload_dir = upload_dir or cfg.resolved_upload_dir
    resolved_upload_dir.mkdir(parents=True, exist_ok=True)
    db_url = database_url or cfg.database_url

    engine, session_factory = create_engine_and_sessionmaker(db_url)
    worker = ScanWorker(
        session_factory=session_factory,
        settings=cfg,
        upload_dir=resolved_upload_dir,
        vlm_client=vlm_client,
        clairic_client=clairic_client,
        bottle_detector=bottle_detector,
        enrichment_service=enrichment_service,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await init_db(engine, session_factory, seed_default_wishlist=seed_default_wishlist)
        await worker.start()
        try:
            yield
        finally:
            await worker.stop()
            await engine.dispose()

    app = FastAPI(
        title="SMAC Bottle Vision API",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.state.settings = cfg
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.upload_dir = resolved_upload_dir
    app.state.scan_worker = worker

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.mount("/uploads", StaticFiles(directory=str(resolved_upload_dir)), name="uploads")
    app.include_router(wishlists.router)
    app.include_router(scans.router)

    @app.get("/api/health", response_model=HealthOut, tags=["health"])
    async def health(request: Request) -> HealthOut:
        app_cfg: Settings = request.app.state.settings
        app_worker: ScanWorker = request.app.state.scan_worker
        provider = app_worker.active_provider
        if provider == "clairic_yolo":
            configured = app_cfg.is_clairic_configured or (app_worker._injected_clairic is not None)
            clairic_m = (
                app_worker._injected_clairic.model_name
                if app_worker._injected_clairic is not None
                else app_cfg.clairic_model
            )
            model = f"yolo11s + {clairic_m}"
            refine_model = clairic_m
        else:
            configured = app_cfg.is_gemini_configured or (app_worker._injected_vlm is not None)
            model = app_cfg.gemini_model
            refine_model = app_cfg.effective_refine_model
        return HealthOut(
            status="ok",
            provider=provider,
            configured=configured,
            gemini_configured=configured,
            model=model,
            refine_model=refine_model,
            active_jobs=app_worker.active_count,
        )

    return app


app = create_app()
