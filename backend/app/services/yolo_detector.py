from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import threading
import time
from typing import Protocol

from PIL import Image

from app.services.image_ops import clamp_box

logger = logging.getLogger(__name__)

COCO_BOTTLE_CLASS_ID = 39


@dataclass(slots=True)
class YoloBottleBox:
    crop_index: int
    box_2d: list[int]  # [ymin, xmin, ymax, xmax] normalized 0..1000
    confidence: float


@dataclass(slots=True)
class YoloDetectionResult:
    boxes: list[YoloBottleBox]
    latency_ms: int
    device: str


class BottleDetector(Protocol):
    def detect_bottles(self, img: Image.Image) -> YoloDetectionResult: ...


def sort_boxes_by_shelf_rows(
    raw_boxes: list[tuple[list[int], float]],
) -> list[YoloBottleBox]:
    """
    Sort detected bottles deterministically top-to-bottom by shelf rows, then left-to-right.
    Uses adaptive median bottle height to group bottles standing on the same shelf row even
    under slight camera tilt or varying bottle heights.
    """
    if not raw_boxes:
        return []

    normalized = [(clamp_box(box), round(max(0.0, min(1.0, conf)), 3)) for box, conf in raw_boxes]
    heights = sorted(max(1, box[2] - box[0]) for box, _ in normalized)
    median_h = float(heights[len(heights) // 2])
    row_threshold = max(55.0, median_h * 0.55)

    # Sort initially by vertical center (top to bottom)
    by_y = sorted(normalized, key=lambda item: (item[0][0] + item[0][2]) / 2.0)

    rows: list[list[tuple[list[int], float]]] = []
    row_avg_cy: list[float] = []

    for entry in by_y:
        cy = (entry[0][0] + entry[0][2]) / 2.0
        if not rows or abs(cy - row_avg_cy[-1]) > row_threshold:
            rows.append([entry])
            row_avg_cy.append(cy)
        else:
            rows[-1].append(entry)
            n = len(rows[-1])
            row_avg_cy[-1] = ((row_avg_cy[-1] * (n - 1)) + cy) / n

    ordered: list[YoloBottleBox] = []
    idx = 0
    for row in rows:
        # Left-to-right by horizontal center within each shelf row
        row.sort(key=lambda item: (item[0][1] + item[0][3]) / 2.0)
        for box, conf in row:
            ordered.append(YoloBottleBox(crop_index=idx, box_2d=box, confidence=conf))
            idx += 1

    return ordered


def _select_device(preferred: str) -> str:
    pref = (preferred or "auto").strip().lower()
    if pref != "auto":
        return pref
    try:
        import torch

        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return "mps"
        if torch.cuda.is_available():
            return "cuda"
    except Exception:
        pass
    return "cpu"


class YoloBottleDetector:
    """
    Local YOLO11s bottle detector (strictly COCO class 39: bottle).
    Lazily loads weights on first use so Gemini-only deployments incur zero PyTorch startup overhead.
    """

    def __init__(
        self,
        *,
        weights_path: str | Path = "yolo11s.pt",
        imgsz: int = 1280,
        conf: float = 0.25,
        device: str = "auto",
    ) -> None:
        self._weights_path = str(weights_path)
        self._imgsz = max(320, int(imgsz))
        self._conf = max(0.05, min(0.95, float(conf)))
        self._preferred_device = device
        self._resolved_device: str | None = None
        self._model = None
        self._lock = threading.Lock()

    def _ensure_loaded(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            from ultralytics import YOLO

            self._resolved_device = _select_device(self._preferred_device)
            logger.info(
                "Loading YOLO bottle detector (%s) on device=%s (imgsz=%d, conf=%.2f)",
                self._weights_path,
                self._resolved_device,
                self._imgsz,
                self._conf,
            )
            self._model = YOLO(self._weights_path)
            return self._model

    def detect_bottles(self, img: Image.Image) -> YoloDetectionResult:
        model = self._ensure_loaded()
        device = self._resolved_device or "cpu"
        w, h = img.size

        t0 = time.perf_counter()
        results = model.predict(
            source=img,
            imgsz=self._imgsz,
            conf=self._conf,
            iou=0.55,
            classes=[COCO_BOTTLE_CLASS_ID],
            max_det=100,
            device=device,
            verbose=False,
        )
        latency_ms = int((time.perf_counter() - t0) * 1000)

        raw_boxes: list[tuple[list[int], float]] = []
        if results and results[0].boxes is not None and len(results[0].boxes) > 0:
            xyxy_list = results[0].boxes.xyxy.cpu().tolist()
            conf_list = results[0].boxes.conf.cpu().tolist()
            cls_list = results[0].boxes.cls.cpu().tolist()
            for coords, score, cls_id in zip(xyxy_list, conf_list, cls_list):
                if int(round(cls_id)) != COCO_BOTTLE_CLASS_ID:
                    continue
                x1, y1, x2, y2 = coords
                norm_box = clamp_box(
                    [
                        round((y1 / max(1, h)) * 1000),
                        round((x1 / max(1, w)) * 1000),
                        round((y2 / max(1, h)) * 1000),
                        round((x2 / max(1, w)) * 1000),
                    ]
                )
                # Drop degenerate sliver detections
                if (norm_box[2] - norm_box[0]) < 8 or (norm_box[3] - norm_box[1]) < 6:
                    continue
                raw_boxes.append((norm_box, float(score)))

        sorted_boxes = sort_boxes_by_shelf_rows(raw_boxes)
        logger.info(
            "YOLO11s detected %d bottles in %dms on %s (imgsz=%d, conf=%.2f)",
            len(sorted_boxes),
            latency_ms,
            device,
            self._imgsz,
            self._conf,
        )
        return YoloDetectionResult(
            boxes=sorted_boxes,
            latency_ms=latency_ms,
            device=device,
        )
