"""Write-once feedback on an owned successful image; no provider side effects."""
from datetime import datetime, timezone
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from app.models import AtelierDesign as Design, AtelierGenerationRun as Run
from app.services.atelier_persistence import customer


class Feedback(BaseModel):
    model_config = ConfigDict(extra='forbid')
    rating: int = Field(strict=True, ge=1, le=5)
    comment: str | None = Field(default=None, strict=True, max_length=2000)

    @field_validator('comment')
    @classmethod
    def valid_comment(cls, value):
        if value is not None and '\x00' in value:
            raise ValueError('NUL is not allowed')
        return value


def submit(factory, user, run_id, payload):
    customer(user)
    payload = Feedback.model_validate(payload.model_dump() if isinstance(payload, Feedback) else payload)
    with factory.begin() as db:
        # The shared design/run ownership join also hides foreign run existence.
        run = db.scalar(select(Run).join(Design, (Design.id == Run.design_id) &
            (Design.user_id == Run.user_id)).where(Run.id == run_id, Run.user_id == user.id,
            Design.user_id == user.id).with_for_update(of=Run))
        if run is None:
            raise HTTPException(404, 'Not found')
        if run.kind != 'image' or run.status != 'succeeded':
            raise HTTPException(409, 'Feedback requires a successful image run.')
        if run.rating is not None:
            if (run.rating, run.feedback_comment) != (payload.rating, payload.comment):
                raise HTTPException(409, 'Feedback is write-once.')
        else:
            run.rating, run.feedback_comment = payload.rating, payload.comment
            run.feedback_at = datetime.now(timezone.utc)
        return {'run_id': str(run.id), 'rating': run.rating, 'comment': run.feedback_comment,
                'feedback_at': run.feedback_at}
