"""Session-scoped current brief; Phase 3.1 preference APIs keep their contract."""
from typing import Annotated
from fastapi import APIRouter, Cookie, Response
from app.routers.customer_content import Customer, Database
from app.schemas.design_brief import IntentWrite, IntentReset
from app.schemas.design_brief import VERSION, GENERAL, CHOICES, DIMENSIONS, TEXT_LIMITS, CATEGORY_FIELDS, MAX_BUDGET
from app.services import design_intent as service

router = APIRouter(prefix='/atelier', tags=['Design brief normalization'])
SessionCookie = Annotated[str, Cookie(alias='lumiere_session')]


def private(response):
    response.headers['Cache-Control'] = 'no-store, private'
    response.headers['Vary'] = 'Cookie'


@router.get('/design-brief')
def get_brief(user: Customer, db: Database, lumiere_session: SessionCookie, response: Response):
    private(response)
    return service.read(db, user.id, lumiere_session)


@router.put('/design-brief')
def put_brief(body: IntentWrite, user: Customer, db: Database, lumiere_session: SessionCookie, response: Response):
    private(response)
    return service.write(db, user.id, lumiere_session, body)


@router.delete('/design-brief')
def delete_brief(body: IntentReset, user: Customer, db: Database, lumiere_session: SessionCookie, response: Response):
    private(response)
    return service.write(db, user.id, lumiere_session, body, reset=True)


@router.get('/design-context')
def design_context(user: Customer, db: Database, lumiere_session: SessionCookie, response: Response):
    private(response)
    return service.context(db, user.id, lumiere_session)


@router.get('/design-schema')
def design_schema(user: Customer, response: Response):
    private(response)
    return {'schema_version': VERSION, 'general_choices': GENERAL, 'custom_choices': CHOICES,
            'dimensions': DIMENSIONS, 'text_limits': TEXT_LIMITS,
            'category_fields': {k: sorted(v) for k, v in CATEGORY_FIELDS.items()}, 'max_budget_vnd': str(MAX_BUDGET),
            'inactive_fields': 'discard', 'contradictory_stone_requests': 'reject',
            'intent_scope': 'current_design_only'}
