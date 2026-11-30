from typing import Annotated, Literal
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from app.models import Coupon, MarketingCampaign
from app.routers.orders import Database, OrderID, Page, PageSize, admin, customer
from app.services import loyalty, marketing
from app.schemas.coupon import CouponResponse

router = APIRouter(tags=["Loyalty & Marketing"])
Customer = Annotated[object, Depends(customer)]
Admin = Annotated[object, Depends(admin)]


class Preference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    marketing_opt_in: bool = Field(strict=True)


class CampaignInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    campaign_name: str = Field(min_length=1, max_length=150)
    target_tier: Literal["all", "member", "vip", "pro"]
    coupon_id: int = Field(gt=0, le=2147483647)
    subject: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=20000)

    @field_validator("campaign_name", "subject", "content")
    @classmethod
    def safe_text(cls, value, info):
        if "\x00" in value or (info.field_name != "content" and ("\r" in value or "\n" in value)):
            raise ValueError("Invalid text")
        return value


class SendConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal[True]


@router.get("/loyalty/me")
def me(user: Customer, db: Database):
    return loyalty.summary(db, user.id) | {"marketing_opt_in": user.marketing_opt_in,
                                         "marketing_consented_at": user.marketing_consented_at}


@router.get("/loyalty/transactions")
def transactions(user: Customer, db: Database, page: Page = 1, page_size: PageSize = 20):
    return loyalty.history(db, user.id, page, page_size)


@router.get("/loyalty/offers")
def offers(user: Customer, db: Database):
    from app.services.coupons import failure_reason
    from datetime import datetime, timezone
    return {"items": [CouponResponse.model_validate(c).model_dump() for c in db.scalars(select(Coupon).where(
        Coupon.target_tier.in_(["all", loyalty.tier(loyalty.balance(db, user.id))])))
        if failure_reason(db, c, user.id, c.min_order_vnd, datetime.now(timezone.utc)) is None]}


@router.get('/loyalty/member-benefits')
def member_benefits(user: Customer, db: Database):
    from app.services.coupons import member_benefits as benefits
    return benefits(db, user.id)


@router.patch("/loyalty/preferences")
def preferences(request: Preference, user: Customer, db: Database):
    return marketing.preference(db, user.id, request.marketing_opt_in)


@router.get("/marketing/unsubscribe")
def unsubscribe(db: Database, token: Annotated[str, Query(min_length=32, max_length=64)]):
    return marketing.unsubscribe(db, token)


@router.get("/admin/marketing/campaigns")
def campaigns(actor: Admin, db: Database, page: Page = 1, page_size: PageSize = 20):
    return dict(items=[marketing.describe(db, c) for c in db.scalars(select(MarketingCampaign).order_by(
        MarketingCampaign.id.desc()).offset((page-1)*page_size).limit(page_size))], page=page, page_size=page_size,
        total=db.scalar(select(func.count()).select_from(MarketingCampaign)))


@router.post("/admin/marketing/campaigns", status_code=201)
def create(request: CampaignInput, actor: Admin, db: Database):
    return marketing.save(db, actor.id, request)


@router.get("/admin/marketing/campaigns/{id}")
def detail(id: OrderID, actor: Admin, db: Database):
    return marketing.describe(db, marketing.campaign(db, id))


@router.put("/admin/marketing/campaigns/{id}")
def edit(id: OrderID, request: CampaignInput, actor: Admin, db: Database):
    return marketing.save(db, actor.id, request, id)


@router.get("/admin/marketing/campaigns/{id}/preview")
def preview(id: OrderID, actor: Admin, db: Database):
    return marketing.preview(db, id)


@router.post("/admin/marketing/campaigns/{id}/send")
def send(id: OrderID, request: SendConfirmation, actor: Admin, db: Database):
    return marketing.queue(db, id)


@router.get("/admin/marketing/campaigns/{id}/recipients")
def recipients(id: OrderID, actor: Admin, db: Database, page: Page = 1, page_size: PageSize = 20):
    from app.models import CampaignRecipient as R
    marketing.campaign(db, id)
    query = select(R).where(R.campaign_id == id)
    return dict(items=[{k: getattr(r, k) for k in ("id", "user_id", "delivery_status", "attempt_count", "sent_at", "last_error")}
                       for r in db.scalars(query.order_by(R.id).offset((page-1)*page_size).limit(page_size))],
                total=db.scalar(select(func.count()).select_from(query.subquery())), page=page, page_size=page_size)
