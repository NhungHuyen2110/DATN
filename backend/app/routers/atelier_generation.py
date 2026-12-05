from fastapi import APIRouter, Response
from pydantic import Field
from app.routers.customer_content import Customer, Database
from app.routers.design_intent import SessionCookie, private
from app.schemas.design_brief import IntentReset
from app.services import atelier_generation as service
from shared.atelier_rag_contract import Strategy
from shared.atelier_generation_contract import CreativeDraft, DesignProposal, GEN_VERSION

router = APIRouter(prefix='/atelier', tags=['Atelier design generation'])


class GenerateRequest(IntentReset):
    strategy: Strategy = 'hybrid'
    variation: int = Field(default=0, ge=0, le=4, strict=True)


@router.post('/design-proposals', response_model=DesignProposal)
def proposal(body: GenerateRequest, user: Customer, db: Database, lumiere_session: SessionCookie, response: Response):
    private(response)
    return service.create(db, user, lumiere_session, body)


@router.get('/generation-schema')
def schema(user: Customer, response: Response):
    private(response)
    return {'schema_version': GEN_VERSION, 'creative_draft_schema': CreativeDraft.model_json_schema(),
            'proposal_schema': DesignProposal.model_json_schema(),
            'provider': service.provider_status(), 'official_persistence': False, 'image_generation': False}
