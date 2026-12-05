"""Customer-only retrieval and future-generation contract; no generation endpoint."""
from fastapi import APIRouter, Response
from pydantic import Field
from app.routers.customer_content import Customer, Database
from app.routers.design_intent import SessionCookie, private
from app.schemas.design_brief import IntentReset
from app.services.atelier_rag import retrieve
from shared.atelier_rag_contract import GroundedDesignContext, KnowledgeEntry, Mode, Strategy

router = APIRouter(prefix='/atelier', tags=['Atelier grounded retrieval'])


class RetrievalRequest(IntentReset):
    mode: Mode = 'design_inspiration'
    strategy: Strategy = 'hybrid'
    limit: int = Field(default=6, ge=1, le=8, strict=True)


@router.post('/rag-context', response_model=GroundedDesignContext)
def rag_context(body: RetrievalRequest, user: Customer, db: Database,
                lumiere_session: SessionCookie, response: Response):
    private(response)
    return retrieve(db, user, lumiere_session, body)


@router.get('/rag-schema')
def rag_schema(user: Customer, response: Response):
    private(response)
    return {'context_schema': GroundedDesignContext.model_json_schema(),
            'knowledge_base_schema_version': 'atelier-specialist-kb-v1',
            'knowledge_entry_schema': KnowledgeEntry.model_json_schema(),
            'knowledge_entries': [], 'generation_enabled': False}
