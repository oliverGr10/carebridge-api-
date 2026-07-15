"""
API v1 — Router principal.

Monta los routers de cada módulo bajo el prefijo /api/v1/.
Cada módulo expone su propio router en modules/{modulo}/api/router.py.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/api/v1")

# --- Module routers (se agregan a medida que se implementan las fases) ---
from app.modules.accounts.api.router import router as accounts_router
from app.modules.catalog.api.router import me_router as catalog_me_router
from app.modules.catalog.api.router import router as catalog_router
from app.modules.clients.api.router import router as clients_router
from app.modules.holidays.api.router import router as holidays_router
from app.modules.inventory.api.router import me_router as inventory_me_router
from app.modules.inventory.api.router import router as inventory_router
from app.modules.mobile_auth.api.router import router as mobile_auth_router
from app.modules.notifications.api.router import me_router as notifications_me_router
from app.modules.notifications.api.router import router as notifications_router
from app.modules.payroll.api.router import me_router as payroll_me_router
from app.modules.payroll.api.router import router as payroll_router
from app.modules.public.api.router import router as public_router
from app.modules.reports.api.router import router as reports_router
from app.modules.service_orders.api.router import appointments_router
from app.modules.service_orders.api.router import me_router as orders_me_router
from app.modules.service_orders.api.router import router as orders_router
from app.modules.site_content.api.router import router as site_content_router
from app.modules.staff.api.router import router as staff_router

router.include_router(accounts_router)
router.include_router(clients_router)
router.include_router(staff_router)
router.include_router(catalog_router)
router.include_router(catalog_me_router)
router.include_router(inventory_router)
router.include_router(inventory_me_router)
router.include_router(holidays_router)
router.include_router(orders_router)
router.include_router(appointments_router)
router.include_router(orders_me_router)
router.include_router(reports_router)
router.include_router(notifications_router)
router.include_router(notifications_me_router)
router.include_router(site_content_router)
router.include_router(payroll_router)
router.include_router(payroll_me_router)
router.include_router(public_router)
router.include_router(mobile_auth_router)
