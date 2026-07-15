# =============================================================================
# ICN Backend — Makefile
# Comandos estándar para desarrollo, testing, linting y despliegue.
# =============================================================================

.PHONY: help up down build logs restart lint format test migrate shell clean

# Variables
DOCKER_COMPOSE = docker compose
BACKEND_CONTAINER = hospital-backend-1

# --- Ayuda (default) ---
help: ## Mostrar esta ayuda
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

# --- Docker ---
up: ## Levantar backend en Docker (detached)
	$(DOCKER_COMPOSE) up -d

down: ## Detener todos los containers
	$(DOCKER_COMPOSE) down

build: ## Reconstruir imagen Docker (sin cache)
	$(DOCKER_COMPOSE) up --build -d --force-recreate

logs: ## Ver logs del backend en tiempo real
	$(DOCKER_COMPOSE) logs -f backend

restart: ## Reiniciar el backend (usa hot-reload por volume mount)
	$(DOCKER_COMPOSE) restart backend

# --- Código ---
lint: ## Ejecutar Ruff (linter) — reporta errores sin corregir
	cd backend && source .venv/bin/activate && ruff check app/

format: ## Formatear código con Ruff (auto-fix)
	cd backend && source .venv/bin/activate && ruff check app/ --fix && ruff format app/

typecheck: ## Verificar tipos con mypy
	cd backend && source .venv/bin/activate && mypy app/ --ignore-missing-imports

# --- Tests ---
test: ## Ejecutar tests
	cd backend && source .venv/bin/activate && pytest -v

test-cov: ## Tests con reporte de cobertura
	cd backend && source .venv/bin/activate && pytest --cov=app --cov-report=term-missing

# --- Database ---
migrate: ## Crear nueva migración de Alembic (uso: make migrate name=add_xyz)
	cd backend && source .venv/bin/activate && alembic revision --autogenerate -m "$(name)"

migrate-up: ## Aplicar migraciones pendientes
	cd backend && source .venv/bin/activate && alembic upgrade head

migrate-down: ## Revertir última migración
	cd backend && source .venv/bin/activate && alembic downgrade -1

# --- Utilidades ---
shell: ## Abrir shell dentro del container
	docker exec -it $(BACKEND_CONTAINER) /bin/sh

install: ## Instalar dependencias en venv local
	cd backend && python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"

clean: ## Limpiar archivos generados
	find backend -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find backend -type f -name "*.pyc" -delete 2>/dev/null || true
	rm -rf backend/.pytest_cache backend/.mypy_cache

# --- Desarrollo rápido ---
dev: up logs ## Levantar y ver logs (Ctrl+C para salir de logs)

health: ## Verificar que el backend está corriendo
	@curl -s http://localhost:8080/health | python3 -m json.tool

login-test: ## Probar login con admin de demo
	@curl -s -X POST http://localhost:8080/api/v1/auth/login \
		-H "Content-Type: application/json" \
		-d '{"email":"admin@icn.pe","password":"Demo1234!"}' | python3 -m json.tool
