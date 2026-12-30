# SMAC — Bottle Vision

Minimalist full-stack web app for photographing crowded liquor, wine, and spirits shelves, reading curved cylindrical bottle labels with Google Gemini Vision, and matching detected bottles against your wishlists.

## Architecture

- **Frontend (`frontend/`)**: React 19, Vite, TypeScript, Tailwind CSS v4 — light-first architectural minimalism with dark mode toggle, multi-wishlist manager, non-blocking background upload queue, and side-by-side annotated shelf inspection.
- **Backend (`backend/`)**: Python 3.14, FastAPI, async SQLAlchemy + SQLite (WAL mode), `google-genai` SDK, Pillow + `pillow-heif` + NumPy, `rapidfuzz`, and SSE live scan progress.
- **3-Stage Curved-Shelf Pipeline**:
  1. **Adaptive Overlapping Tiling & Blind Extraction**: Splits dense shelf photos into up to 6 overlapping high-res tiles (`18%` overlap) so curved labels remain legible without biasing the model with your wishlist.
  2. **Coordinate Projection, NMS & Curved-Crop Refinement**: Projects tile bounding boxes back to full-image `0–1000` coordinates, deduplicates overlapping border detections, and re-reads curved/low-confidence bottles using native full-resolution crops paired with glare-mitigated high-contrast companion crops.
  3. **Variant-Aware Wishlist Matching**: Combines deterministic normalization & age/vintage/proof parsing (`rapidfuzz`) with a structured Gemini verification pass classifying `exact`, `likely`, and `near_miss` matches (highlighting variant differences like `Age: 8 yr vs 16 yr`).

## Quick Start

### 1. Configure Gemini API Key

```bash
cp backend/.env.example backend/.env
```

Edit `backend/.env` and set `GEMINI_API_KEY`. Defaults to `GEMINI_MODEL=gemini-3.5-flash-lite` for low-latency scanning (you can optionally set `GEMINI_REFINE_MODEL=gemini-3.8-flash` for heavier curved-crop OCR).

### 2. Install Dependencies

```bash
make install
```

### 3. Run Locally

```bash
make dev
```

- Frontend: `http://localhost:5173`
- Backend API & Docs: `http://127.0.0.1:8000/docs`

### 4. Run Tests

```bash
make test
```

## Git Remote

Remote `origin` is configured to `https://github.com/krishank-kureti/smac-vlm.git`. Push whenever ready:

```bash
git push -u origin main
```
