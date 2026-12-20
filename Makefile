.PHONY: setup migrate seed bootstrap-production cleanup-ai-uploads grant-project-admin dev dev-backend dev-worker dev-scheduler dev-frontend test test-backend test-frontend test-e2e load-smoke build check-branding

setup:
	python3 -m venv .venv
	.venv/bin/pip install -e 'backend[dev]'
	cd frontend && npm install

migrate:
	cd backend && ../.venv/bin/python -m alembic upgrade head

seed:
	cd backend && ../.venv/bin/python -m app.seed

bootstrap-production: migrate
	@test -n "$(SUPER_ADMIN_EMAIL)" || (echo "SUPER_ADMIN_EMAIL is required" && exit 1)
	cd backend && ../.venv/bin/python -m app.bootstrap_superadmin --email "$(SUPER_ADMIN_EMAIL)" --confirm-grant

cleanup-ai-uploads:
	cd backend && ../.venv/bin/python -m app.cleanup_ai_uploads

grant-project-admin:
	@test -n "$(EMAIL)" || (echo "EMAIL is required" && exit 1)
	@test -n "$(PROJECT_ID)" || (echo "PROJECT_ID is required" && exit 1)
	cd backend && ../.venv/bin/python -m app.grant_project_access --email "$(EMAIL)" --project-id "$(PROJECT_ID)"

dev:
	$(MAKE) -j3 dev-backend dev-worker dev-frontend

dev-backend: migrate
	cd backend && ../.venv/bin/python -m uvicorn app.main:app --reload --port 8010

dev-worker:
	cd backend && ../.venv/bin/python -m app.agent_worker

dev-scheduler:
	cd backend && ../.venv/bin/python -m app.scheduler

dev-frontend:
	cd frontend && npm run dev

test: test-backend test-frontend build check-branding

test-backend:
	cd backend && ../.venv/bin/python -m pytest

test-frontend:
	cd frontend && npm test -- --run

test-e2e:
	cd frontend && npm run test:e2e

load-smoke:
	cd backend && ../.venv/bin/python scripts/load_smoke.py

build:
	cd frontend && npm run build

check-branding:
	@test -z "$$PROHIBITED_BRAND" || ! grep -Rni --exclude-dir=.git --exclude-dir=node_modules "$$PROHIBITED_BRAND" .
