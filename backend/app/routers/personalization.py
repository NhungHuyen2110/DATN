"""Session-owned data foundation only; no ranking or free text sent to graph."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from app.routers.customer_content import Customer, Database
from app.models import Category, Material, Gemstone, Collection
from app.models.personalization import DesignBrief
from app.services.personalization import refresh, lock

router = APIRouter(prefix='/atelier', tags=['Design Atelier data'])


class Brief(BaseModel):
    model_config = ConfigDict(extra='forbid')
    category: list[int] = Field(default_factory=list, max_length=20)
    material: list[int] = Field(default_factory=list, max_length=20)
    gemstone: list[int] = Field(default_factory=list, max_length=20)
    collection: list[int] = Field(default_factory=list, max_length=20)


@router.get('/profile')
def profile(user: Customer, db: Database):
    row = refresh(db, user.id)
    result = dict(row.payload, generation=row.generation,
                  graph_sync='synced' if row.synced_fingerprint == row.fingerprint else 'pending')
    db.commit()
    return result


@router.put('/brief')
def put_brief(body: Brief, user: Customer, db: Database):
    lock(db)
    preferences = body.model_dump()
    for dimension, model in [('category', Category), ('material', Material), ('gemstone', Gemstone), ('collection', Collection)]:
        for ident in preferences[dimension]:
            if ident <= 0 or db.get(model, ident) is None:
                raise HTTPException(422, 'Unknown preference reference')
        preferences[dimension] = sorted(set(preferences[dimension]))
    row = db.get(DesignBrief, user.id)
    if row is None:
        db.add(DesignBrief(user_id=user.id, preferences=preferences))
    else:
        row.preferences = preferences
    db.flush()
    refresh(db, user.id)
    db.commit()
    return {'preferences': preferences}


@router.get('/brief')
def get_brief(user: Customer, db: Database):
    row = db.get(DesignBrief, user.id)
    return {'preferences': row.preferences if row else {}}


@router.delete('/brief')
def delete_brief(user: Customer, db: Database):
    lock(db)
    row = db.get(DesignBrief, user.id)
    if row:
        db.delete(row)
    db.flush()
    refresh(db, user.id)
    db.commit()
    return {'deleted': True}
