from app.routers import password_reset
import mimetypes
mimetypes.add_type("image/webp", ".webp")
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from shared.observability import install as install_observability
from fastapi.staticfiles import StaticFiles
from app.routers.auth import router as auth_router
from app.routers.catalog import router as catalog_router
from app.routers.taxonomy import router as taxonomy_router
from app.routers.contact import router as contact_router
from app.routers.cart import router as cart_router
from app.routers.orders import router as orders_router
from app.routers.payments import router as payments_router
from app.routers.admin_staff import router as admin_staff_router
from app.routers.admin_customers import router as admin_customers_router
from app.routers.coupons import router as coupons_router
from app.routers.dashboard import router as dashboard_router
from app.routers.customer_content import router as customer_content_router
from app.routers.ai_admin import router as ai_admin_router
from app.routers.ai_staff import router as ai_staff_router
from app.routers.product_attributes import router as product_attributes_router
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, InterfaceError, TimeoutError as PoolTimeoutError
from fastapi.middleware.cors import CORSMiddleware
import os
from app.core.database import check_database, engine
from contextlib import asynccontextmanager
from app.services.atelier_recovery import lifespan as atelier_recovery_lifespan

import logging

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app):
    try:
        from shared.verified_attributes import reviews_enabled
        if reviews_enabled():
            from sqlalchemy import inspect
            with engine.connect() as connection:
                if not inspect(connection).has_table('product_attribute_reviews'):
                    raise RuntimeError('Apply the reviewed-attribute migration before activation')
        async with atelier_recovery_lifespan(app):
            yield
    finally:
        engine.dispose()


app = FastAPI(
    title="LUMIÈRE Business API",
    description="Backend nghiệp vụ website bán trang sức",
    version="1.0.0",
    lifespan=lifespan,
)
install_observability(app, 'business-api')


async def database_unavailable(request, exc):
    # Do not echo SQL, bound values, connection URLs or the driver's message.
    logger.warning('LUMIERE_DATABASE_UNAVAILABLE: type=%s', type(exc).__name__)
    return JSONResponse(status_code=503,
        content={'detail': 'Dịch vụ dữ liệu tạm gián đoạn. Vui lòng thử lại sau.'},
        headers={'Retry-After': '5'})


for error_type in (OperationalError, InterfaceError, PoolTimeoutError):
    app.add_exception_handler(error_type, database_unavailable)

from app.routers.loyalty import router as loyalty_router
app.include_router(loyalty_router)
app.include_router(auth_router)
app.include_router(password_reset.router)
app.include_router(catalog_router)
app.include_router(taxonomy_router)
app.include_router(contact_router)
app.include_router(cart_router)
app.include_router(orders_router)
app.include_router(payments_router)
app.include_router(admin_staff_router)
app.include_router(admin_customers_router)
app.include_router(coupons_router)
app.include_router(dashboard_router)
app.include_router(customer_content_router)
app.include_router(ai_admin_router)
app.include_router(ai_staff_router)
app.include_router(product_attributes_router)
from app.routers.personalization import router as personalization_router
app.include_router(personalization_router)
from app.routers.design_intent import router as design_intent_router
app.include_router(design_intent_router)
from app.routers.atelier_recommendation import router as atelier_recommendation_router
app.include_router(atelier_recommendation_router)
from app.routers.atelier_rag import router as atelier_rag_router
app.include_router(atelier_rag_router)
from app.routers.atelier_generation import router as atelier_generation_router
app.include_router(atelier_generation_router)
from app.routers.atelier_persistence import router as atelier_persistence_router
app.include_router(atelier_persistence_router)
from app.routers.atelier_research import router as atelier_research_router
app.include_router(atelier_research_router)
from app.routers.atelier_review import router as atelier_review_router
app.include_router(atelier_review_router)
from app.routers.atelier_orders import router as atelier_orders_router
app.include_router(atelier_orders_router)
from app.routers.customer_atelier_chat import router as customer_atelier_chat_router
app.include_router(customer_atelier_chat_router)
allowed_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5500"
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.get("/health")
def health():
    try:
        database_ok = check_database()
    except Exception as exc:
        original = getattr(exc, "orig", None)
        message = str(original or exc).lower()

        if "password authentication failed" in message:
            reason = "PASSWORD_AUTH_FAILED"
        elif "could not translate host name" in message or "name or service not known" in message:
            reason = "HOSTNAME_RESOLUTION_FAILED"
        elif "connection refused" in message:
            reason = "CONNECTION_REFUSED"
        elif "timeout" in message or "timed out" in message:
            reason = "CONNECTION_TIMEOUT"
        elif "ssl" in message or "certificate" in message:
            reason = "SSL_ERROR"
        else:
            reason = "OTHER_DATABASE_ERROR"

        logger.error(
            "LUMIERE_DATABASE_ERROR: type=%s reason=%s sqlstate=%s",
            type(exc).__name__,
            reason,
            getattr(original, "sqlstate", None)
        )

        raise HTTPException(
            status_code=503,
            detail="Không thể kết nối PostgreSQL"
        ) from None

    if not database_ok:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL chưa sẵn sàng"
        )

    return {
        "status": "healthy",
        "database": "connected"
    }

@app.get('/health/live')
def liveness():
    return {'status': 'alive'}


@app.get('/health/ready')
def readiness():
    return health()


# Serve the frontend after all API routes.
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
app.mount(
    "/",
    StaticFiles(directory=str(FRONTEND_DIR), html=True),
    name="frontend",
)
