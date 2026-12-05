"""Private customer management and separate Admin review endpoints."""
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, Query, Response
from app.core.database import SessionLocal
from app.models import User
from app.routers.orders import admin
from app.routers.customer_content import Customer, Database
from app.routers.atelier_persistence import PrivateRoute
from app.services import atelier_review as service

router = APIRouter(tags=['Atelier pricing and review'],route_class=PrivateRoute)
Admin = Annotated[User,Depends(admin)]


@router.post('/atelier/v1/designs/{design_id}/save')
def save(design_id: UUID, body: service.Empty, user: Customer):
    return service.customer_action(SessionLocal,user,design_id,'save')


@router.post('/atelier/v1/designs/{design_id}/estimate')
def estimate(design_id: UUID, body: service.Empty, user: Customer):
    return service.customer_action(SessionLocal,user,design_id,'estimate')


@router.post('/atelier/v1/designs/{design_id}/submit')
def submit(design_id: UUID, body: service.Submission, user: Customer):
    return service.customer_action(SessionLocal,user,design_id,'submit',body)


@router.get('/admin/atelier/designs')
def queue(actor: Admin, db: Database, filters: Annotated[service.Filters,Query()]):
    return service.queue(db,actor,filters)


@router.get('/admin/atelier/designs/{design_id}')
def detail(design_id: UUID, actor: Admin, db: Database):
    return service.detail(db,actor,design_id)


@router.post('/admin/atelier/designs/{design_id}/review')
def review(design_id: UUID, body: service.Review, actor: Admin):
    return service.decide(SessionLocal,actor,design_id,body)


@router.get('/admin/atelier/designs/{design_id}/images/{run_id}')
def image(design_id: UUID, run_id: UUID, actor: Admin, db: Database):
    raw,mime = service.deliver(db,actor,design_id,run_id)
    return Response(content=raw,media_type=mime,headers={'X-Content-Type-Options':'nosniff'})
