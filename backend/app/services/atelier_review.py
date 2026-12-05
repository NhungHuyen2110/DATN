"""Transactional customer submission and Admin review using schema0019 only."""
from datetime import datetime, timezone
import json
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import Field, StrictStr, field_validator, model_validator
from sqlalchemy import select
from app.models import AtelierDesign as Design, AtelierGenerationRun as Run, User
from app.services import atelier_admission as admission, atelier_persistence as persistence
from app.services import atelier_pricing as pricing
from shared.atelier_dispatch import digest

ACTIVE = ('queued','reserved','running','unknown')
LABELS = {'preparing':'Đang chuẩn bị','ready':'Đã lưu','submitted':'Chờ duyệt',
          'approved':'Đã phê duyệt','rejected':'Đã từ chối','archived':'Đã lưu trữ','failed':'Không hoàn thành'}


class Empty(pricing.StrictModel):
    pass


class Submission(pricing.StrictModel):
    expected_submission_revision: int = Field(ge=0, le=10000, strict=True)
    selected_generation_id: UUID
    pricing_sha256: str | None = Field(default=None, pattern=pricing.HASH)
    submission_mode: Literal['with_pricing', 'manual_quote'] = 'with_pricing'

    @model_validator(mode='after')
    def pricing_mode(self):
        if (self.submission_mode == 'manual_quote') != (self.pricing_sha256 is None):
            raise ValueError('Manual quotes require no pricing hash; priced submissions require one')
        return self


class Review(pricing.StrictModel):
    submission_revision: int = Field(ge=1, le=10000, strict=True)
    decision: Literal['approved','rejected']
    official_price_vnd: StrictStr | None = Field(default=None, min_length=1, max_length=16, pattern=r'^[0-9]+$')
    note: StrictStr = Field(min_length=1, max_length=2000)

    @field_validator('note')
    @classmethod
    def note_text(cls, value):
        if not value.strip() or any(ord(c) < 32 and c not in '\n\t\r' for c in value):
            raise ValueError('A review reason without control characters is required')
        return value.strip()

    @model_validator(mode='after')
    def decision_price(self):
        if self.decision == 'approved':
            pricing.official_amount(self.official_price_vnd)
        elif self.official_price_vnd is not None:
            raise ValueError('A rejected design cannot have an official price')
        return self


class Filters(pricing.StrictModel):
    status: Literal['submitted','approved','rejected'] | None = None
    category: int | None = Field(default=None, ge=1, le=2147483647)
    start: datetime | None = None
    end: datetime | None = None
    page: int = Field(default=1, ge=1, le=10000)
    page_size: int = Field(default=20, ge=1, le=50)

    @model_validator(mode='after')
    def dates(self):
        if any(v is not None and v.utcoffset() is None for v in (self.start,self.end)) or (self.start and self.end and self.end <= self.start):
            raise ValueError('Valid timezone-aware date interval required')
        return self


def admin(actor):
    if not actor.is_active or actor.role.name != 'admin':
        raise HTTPException(403, 'Admin access required.')


def no_active(db, user_id):
    if db.scalar(select(Run.id).where(Run.user_id == user_id, Run.status.in_(ACTIVE)).limit(1)):
        raise HTTPException(409, 'Một thao tác đang xử lý hoặc chưa xác định kết quả. Hãy kiểm tra lịch sử.')


def owner_lock(db, actor, design_id):
    user, design, _ = admission.lock_rows(db, actor.id, design_id)
    persistence.customer(user)
    return design


def selected(db, design):
    image = db.scalar(select(Run).where(Run.id == design.selected_generation_id,
        Run.design_id == design.id, Run.user_id == design.user_id).with_for_update()) if design.selected_generation_id else None
    if not image or image.kind != 'image' or image.status != 'succeeded' or image.proposal_sha256 != design.proposal_sha256:
        raise HTTPException(409, 'Hãy chọn một ảnh thành công thuộc thiết kế này.')
    return image


def valid_submission_binding(design, image):
    """Validate the frozen design/image first; only priced requests need an estimate."""
    frozen = design.submission_snapshot or {}
    common = (bool(design.validated_proposal) and image is not None
        and image.kind == 'image' and image.status == 'succeeded'
        and image.design_id == design.id and image.user_id == design.user_id
        and image.id == design.selected_generation_id
        and image.proposal_sha256 == design.proposal_sha256
        and frozen.get('proposal') == design.validated_proposal
        and frozen.get('proposal_sha256') == design.proposal_sha256
        and frozen.get('requirements') == design.requirements_snapshot
        and frozen.get('requirements_sha256') == design.requirements_sha256
        and frozen.get('selected_generation_id') == str(image.id)
        and frozen.get('selected_image_sha256') == image.image_sha256
        and frozen.get('selected_image_version') == image.version
        and frozen.get('revision') == design.submission_revision
        and 'pricing' in frozen and frozen['pricing'] == design.pricing_snapshot)
    if not common:
        return False
    if frozen.get('submission_mode') == 'manual_quote':
        if design.submission_revision < 1:
            return False
        request = Submission(expected_submission_revision=design.submission_revision - 1,
            selected_generation_id=image.id, submission_mode='manual_quote')
        return (frozen.get('schema_version') == 'atelier-submission-v2'
            and frozen.get('design_id') == str(design.id) and frozen.get('user_id') == design.user_id
            and design.pricing_snapshot is None and design.estimated_price_vnd is None
            and frozen.get('request_sha256') == digest(request.model_dump(mode='json')))
    return (frozen.get('submission_mode', 'with_pricing') == 'with_pricing'
        and pricing.valid_snapshot(design, image))


def customer_action(factory, actor, design_id, action, body=None):
    persistence.customer(actor); persistence.enabled()
    with factory.begin() as db:
        design = owner_lock(db, actor, design_id)
        if action == 'save':
            if not design.validated_proposal:
                raise HTTPException(409, 'Đề xuất hợp lệ chưa được lưu.')
            # Creation already persists the design. Save never inserts a new row.
            return {'id':str(design.id), 'saved':True, 'status':design.status}
        if action == 'estimate':
            if design.pricing_snapshot:
                return design.pricing_snapshot
            if design.status != 'ready' or not design.validated_proposal:
                raise HTTPException(409, 'Chỉ tính giá cho đề xuất đã lưu và chưa gửi duyệt.')
            no_active(db, actor.id)
            image = selected(db, design)
            now = datetime.now(timezone.utc)
            try:
                snapshot = pricing.calculate(design, image, pricing.load_policy(now), now)
            except ValueError:
                raise HTTPException(409, 'Pricing policy không đáp ứng giới hạn; cần kiểm tra thủ công.') from None
            design.pricing_snapshot = snapshot
            design.estimated_price_vnd = pricing.official_amount(snapshot['total_vnd']) if snapshot['status']=='estimated' else None
            design.priced_at = now
            return snapshot
        if action != 'submit':
            raise ValueError('Unknown action')
        body = Submission.model_validate(body)
        manual = body.submission_mode == 'manual_quote'
        request_sha = digest(body.model_dump(mode='json'))
        if not manual and not design.pricing_snapshot:
            raise HTTPException(409, {'code':'pricing_required','message':'Hãy tạo snapshot dự toán hoặc yêu cầu báo giá thủ công trước khi gửi.'})
        same = (str(design.selected_generation_id) == str(body.selected_generation_id)
                and (design.pricing_snapshot is None and design.estimated_price_vnd is None if manual
                     else design.pricing_snapshot.get('sha256') == body.pricing_sha256))
        if design.submission_revision == body.expected_submission_revision + 1 and same:
            # A completed submit is replayable even if an Admin has since reviewed it.
            if manual and (design.submission_snapshot or {}).get('request_sha256') != request_sha:
                raise HTTPException(409, 'Yêu cầu gửi duyệt không khớp hồ sơ đã lưu.')
            return receipt(design)
        if design.submission_revision != body.expected_submission_revision or not same:
            raise HTTPException(409, 'Thiết kế đã thay đổi. Tải lại trước khi gửi duyệt.')
        if design.status not in ('ready','rejected') or not design.validated_proposal:
            raise HTTPException(409, 'Trạng thái thiết kế không cho phép gửi duyệt.')
        no_active(db, actor.id)
        image = selected(db, design)
        if not manual and not pricing.valid_snapshot(design, image):
            raise HTTPException(409, {'code':'pricing_required','message':'Snapshot dự toán hoặc yêu cầu báo giá thủ công chưa hợp lệ. Hãy kiểm tra lại ảnh và dữ liệu đã lưu.'})
        now = datetime.now(timezone.utc)
        snapshot = dict(schema_version='atelier-submission-v1', revision=design.submission_revision+1,
            proposal=design.validated_proposal, proposal_sha256=design.proposal_sha256,
            requirements=design.requirements_snapshot, requirements_sha256=design.requirements_sha256,
            selected_generation_id=str(image.id), selected_image_sha256=image.image_sha256,
            selected_image_version=image.version, pricing=design.pricing_snapshot, submitted_at=now.isoformat())
        if manual:
            snapshot.update(schema_version='atelier-submission-v2', submission_mode='manual_quote',
                design_id=str(design.id), user_id=design.user_id, request_sha256=request_sha)
        # Conservative UTF-8 bounds leave room for PostgreSQL JSONB formatting and history.
        if len(json.dumps(snapshot,ensure_ascii=False).encode()) > 220000 or len(json.dumps(
                [*design.submission_history, {'submission_snapshot':design.submission_snapshot,
                 'pricing_snapshot':design.pricing_snapshot,'review_note':design.review_note}],ensure_ascii=False).encode()) > 850000:
            raise HTTPException(409, 'Lịch sử đã đạt giới hạn an toàn; cần hỗ trợ từ LUMIÈRE.')
        design.status, design.submitted_at, design.submission_snapshot = 'submitted', now, snapshot
        design.reviewed_by = design.reviewed_role = design.reviewed_at = design.review_note = None
        design.confirmed_price_vnd = design.confirmed_pricing_snapshot = None
        db.flush()  # Trigger appends the previous rejection, never application code.
        db.refresh(design)
        return receipt(design)


def receipt(design):
    return {'id':str(design.id),'status':design.status,'submission_revision':design.submission_revision}


def fields(design,db=None):
    # PostgreSQL's history trigger stores exact numeric JSON; expose authoritative
    # string amounts from the corresponding immutable snapshots to avoid JS float loss.
    history = [{**h, 'estimated_price_vnd':(h.get('pricing_snapshot') or {}).get('total_vnd'),
        'confirmed_price_vnd':(h.get('confirmed_pricing_snapshot') or {}).get('amount_vnd')} for h in design.submission_history]
    return dict(status_label=LABELS[design.status], pricing_snapshot=design.pricing_snapshot,
        pricing_status=design.pricing_snapshot.get('status','pricing_unavailable') if design.pricing_snapshot else 'pricing_unavailable',
        confirmed_pricing_snapshot=design.confirmed_pricing_snapshot,
        submission_revision=design.submission_revision, submission_snapshot=design.submission_snapshot,
        submission_history=history, submitted_at=design.submitted_at,
        reviewed_at=design.reviewed_at, review_note=design.review_note,
        can_estimate=design.status=='ready' and bool(design.selected_generation_id) and not design.pricing_snapshot,
        can_submit=design.status in ('ready','rejected') and bool(design.pricing_snapshot),
        can_submit_manual_quote=(design.status in ('ready','rejected') and bool(design.validated_proposal)
            and bool(design.selected_generation_id) and design.pricing_snapshot is None
            and design.estimated_price_vnd is None),
        custom_order=custom_order_availability(design,db))


def custom_order_availability(design,db=None):
    from app.services.atelier_orders import availability
    return availability(design,db)


def queue(db, actor, filters):
    admin(actor); persistence.enabled()
    query = select(Design).where(Design.submission_snapshot.is_not(None))
    for condition in (Design.status==filters.status if filters.status else None,
            Design.category_id==filters.category if filters.category else None,
            Design.submitted_at>=filters.start if filters.start else None,
            Design.submitted_at<filters.end if filters.end else None):
        if condition is not None:
            query = query.where(condition)
    rows = db.scalars(query.order_by(Design.submitted_at.desc(),Design.id)
        .offset((filters.page-1)*filters.page_size).limit(filters.page_size+1)).all()
    return dict(page=filters.page,page_size=filters.page_size,has_more=len(rows)>filters.page_size,
        designs=[{**receipt(d),'status_label':LABELS[d.status], 'category_id':d.category_id,
            'submitted_at':d.submitted_at, 'estimated_price_vnd':str(d.estimated_price_vnd) if d.estimated_price_vnd is not None else None,
            'custom_order':custom_order_availability(d,db),
            'confirmed_price_vnd':str(d.confirmed_price_vnd) if d.confirmed_price_vnd is not None else None} for d in rows[:filters.page_size]])


def review_design(db, actor, design_id):
    admin(actor); persistence.enabled()
    design = db.scalar(select(Design).where(Design.id==design_id, Design.submission_snapshot.is_not(None)))
    if design is None:
        raise HTTPException(404, 'Not found')
    return design


def detail(db, actor, design_id):
    design = review_design(db, actor, design_id)
    data = persistence.detail(db, design.user_id, design.id)
    # Admin images are only the frozen reviewed images, including old revisions.
    data['runs'] = []
    data['design']['reviewed_by'] = design.reviewed_by
    snapshots = [h['submission_snapshot'] for h in design.submission_history] + [design.submission_snapshot]
    data['review_images'] = [dict(run_id=s['selected_generation_id'], version=s['selected_image_version'],
        delivery=f'/admin/atelier/designs/{design.id}/images/{s["selected_generation_id"]}') for s in snapshots]
    return data


def decide(factory, actor, design_id, body):
    admin(actor); persistence.enabled()
    body = Review.model_validate(body)
    with factory.begin() as db:
        reviewer = db.scalar(select(User).where(User.id==actor.id).with_for_update())
        if reviewer is None:
            raise HTTPException(403,'Admin access required.')
        admin(reviewer)
        design = db.scalar(select(Design).where(Design.id==design_id).with_for_update())
        if design is None or design.submission_snapshot is None:
            raise HTTPException(404,'Not found')
        amount = pricing.official_amount(body.official_price_vnd) if body.decision=='approved' else None
        if design.submission_revision != body.submission_revision:
            raise HTTPException(409,'Phiên gửi duyệt đã thay đổi. Tải lại yêu cầu.')
        if design.status in ('approved','rejected'):
            if (design.status,design.reviewed_by,design.review_note,design.confirmed_price_vnd) == (body.decision,reviewer.id,body.note,amount):
                return receipt(design)
            raise HTTPException(409,'Yêu cầu đã được xử lý; không thể ghi đè kết quả.')
        if design.status != 'submitted':
            raise HTTPException(409,'Yêu cầu không còn chờ duyệt.')
        no_active(db, design.user_id)
        now = datetime.now(timezone.utc)
        if body.decision == 'approved':
            image = selected(db,design)
            frozen = design.submission_snapshot
            if not valid_submission_binding(design, image):
                raise HTTPException(409,'Snapshot gửi duyệt chưa hợp lệ; cần kiểm tra dữ liệu trước khi phê duyệt.')
            snapshot = dict(schema_version='atelier-official-price-v1',currency='VND',amount_vnd=str(amount),
                design_id=str(design.id),submission_revision=design.submission_revision,
                submission_sha256=digest(design.submission_snapshot),
                selected_generation_id=str(design.selected_generation_id),proposal_sha256=design.proposal_sha256,
                reviewer_id=reviewer.id,reviewed_at=now.isoformat(),note=body.note)
            persistence.approve_official_price(db,reviewer,design.id,amount,snapshot,body.note,reviewed_at=now)
        else:
            design.status,design.reviewed_by,design.reviewed_role = 'rejected',reviewer.id,'admin'
            design.reviewed_at,design.review_note = now,body.note
            db.flush()
        return receipt(design)


def deliver(db, actor, design_id, run_id):
    design = review_design(db,actor,design_id)
    snapshots = [h['submission_snapshot'] for h in design.submission_history] + [design.submission_snapshot]
    if not any(s['selected_generation_id']==str(run_id) for s in snapshots):
        raise HTTPException(404,'Not found')
    run = db.scalar(select(Run).where(Run.id==run_id,Run.design_id==design.id,Run.user_id==design.user_id,
        Run.kind=='image',Run.status=='succeeded'))
    if run is None:
        raise HTTPException(404,'Not found')
    from app.services.atelier_images import read_asset
    return read_asset(run)
