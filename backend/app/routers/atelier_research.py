"""Admin-only private read APIs; no files published to public storage."""
from typing import Annotated
from fastapi import APIRouter, Depends, Query, Response
from app.models import User
from app.routers.orders import admin
from app.routers.customer_content import Database
from app.routers.atelier_persistence import PrivateRoute
from app.services import atelier_research as service

router = APIRouter(prefix='/admin/atelier/research', tags=['Atelier Research'], route_class=PrivateRoute)
Admin = Annotated[User, Depends(admin)]
Filters = Annotated[service.Filters, Query()]


@router.get('')
def statistics(actor: Admin, db: Database, filters: Filters):
    return service.statistics(*service.snapshot(db, actor, filters))


@router.get('/export.csv')
def export(actor: Admin, db: Database, filters: Filters):
    rows, _, _ = service.snapshot(db, actor, filters)
    return Response(content=service.export_csv(rows), media_type='text/csv; charset=utf-8', headers={
        'Content-Disposition':'attachment; filename="atelier-research.csv"', 'X-Content-Type-Options':'nosniff'})
