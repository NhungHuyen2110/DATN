"""Customer-only custom checkout; operational reads remain existing order APIs."""
from uuid import UUID
from fastapi import APIRouter
from app.routers.customer_content import Customer, Database
from app.routers.atelier_persistence import PrivateRoute
from app.services import atelier_orders as service
from app.schemas.order import OrderResponse

router = APIRouter(tags=['Atelier custom orders'],route_class=PrivateRoute)


@router.post('/atelier/v1/designs/{design_id}/quote-response')
def quote_response(design_id: UUID, body: service.QuoteDecision, user: Customer, db: Database):
    return service.respond(db, user, design_id, body)


@router.get('/atelier/v1/designs/{design_id}/checkout')
def preview(design_id: UUID, user: Customer, db: Database):
    return service.checkout(db,user,design_id)


@router.post('/atelier/v1/designs/{design_id}/orders',response_model=OrderResponse,status_code=201)
def purchase(design_id: UUID, body: service.Purchase, user: Customer, db: Database):
    return service.checkout(db,user,design_id,body)
