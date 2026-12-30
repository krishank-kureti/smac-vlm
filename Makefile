.PHONY: install dev dev-backend dev-frontend test test-backend test-frontend build

install:
	cd backend && uv sync --dev
	cd frontend && pnpm install

dev-backend:
	cd backend && uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

dev-frontend:
	cd frontend && pnpm dev

dev:
	@echo "Starting SMAC backend (http://127.0.0.1:8000) and frontend (http://localhost:5173)..."
	@(trap 'kill 0' INT TERM; \
	  (cd backend && uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000) & \
	  (cd frontend && pnpm dev) & \
	  wait)

test-backend:
	cd backend && uv run pytest -v

test-frontend:
	cd frontend && pnpm exec tsc --noEmit && pnpm build

test: test-backend test-frontend

build:
	cd frontend && pnpm build
