from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from app.routers.customer_content import Customer, Database
from app.routers.atelier_persistence import PrivateRoute
from app.routers.auth import COOKIE_NAME, hash_session_token
from app.services import customer_atelier_chat as service

router = APIRouter(tags=['Customer Atelier read-only chat'],route_class=PrivateRoute)


class Query(BaseModel):
    model_config = ConfigDict(extra='forbid')
    query: str = Field(min_length=1,max_length=500)
    conversation_id: str | None = Field(default=None,max_length=128)


@router.post('/customer/ai/atelier/query')
def query(body: Query, user: Customer, db: Database, request: Request):
    return service.answer(db,user,body.query,body.conversation_id,
        hash_session_token(request.cookies.get(COOKIE_NAME,'')))
