from fastapi import APIRouter, Response
from pydantic import Field, field_validator
from app.routers.customer_content import Customer, Database
from app.routers.design_intent import SessionCookie, private
from app.schemas.design_brief import IntentReset
from app.services.atelier_recommendation import recommend
from shared.atelier_contract import Component
from shared.atelier_ranking import COMPONENTS

router = APIRouter(prefix='/atelier', tags=['Atelier Recommendation'])


class RecommendationRequest(IntentReset):
    components: list[Component] = Field(default_factory=lambda: list(COMPONENTS), min_length=1, max_length=4)
    limit: int = Field(default=5, ge=1, le=5, strict=True)

    @field_validator('components')
    @classmethod
    def unique(cls, value):
        if len(set(value)) != len(value):
            raise ValueError('Scoring components must be unique')
        return value


@router.post('/recommendations')
def recommendations(body: RecommendationRequest, user: Customer, db: Database,
                    lumiere_session: SessionCookie, response: Response):
    private(response)
    return recommend(db, user, lumiere_session, body)
