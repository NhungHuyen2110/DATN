"""Bounded research snapshots. Identifiers are keyed per dataset, never reversible hashes."""
import csv
import hashlib
import hmac
import io
import secrets
from collections import Counter
from datetime import datetime
from decimal import Decimal
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import literal, select
from app.models import AtelierDesign as Design, AtelierGenerationRun as Run, AtelierAIUsage as Usage, Category

LIMIT = 5000
DISCLAIMER = 'Rating measures customer satisfaction, not semantic accuracy. pHash measures visual similarity, not design quality or attribute adherence. Human attribute adherence: not evaluated.'


class Filters(BaseModel):
    model_config = ConfigDict(extra='forbid')
    start: datetime | None = None
    end: datetime | None = None
    category: int | None = Field(default=None, ge=1)
    model: str | None = Field(default=None, min_length=1, max_length=160)
    status: Literal['queued','reserved','running','succeeded','failed','unknown','cancelled'] | None = None

    @model_validator(mode='after')
    def dates(self):
        if any(v is not None and v.utcoffset() is None for v in (self.start, self.end)):
            raise ValueError('Timezone required')
        if self.start and self.end and self.end <= self.start:
            raise ValueError('end must follow start (exclusive)')
        return self


def admin(actor):
    if not actor.is_active or actor.role.name != 'admin':
        raise HTTPException(403, 'Admin access required.')


def snapshot(db, actor, filters):
    admin(actor)
    query = select(Run, Design.category_id, Category.name, Usage).join(Design, Design.id == Run.design_id).join(
        Category, Category.id == Design.category_id).outerjoin(Usage, Usage.run_id == Run.id).where(Run.kind == 'image')
    for condition in [Run.created_at >= filters.start if filters.start else None,
                      Run.created_at < filters.end if filters.end else None,
                      Design.category_id == filters.category if filters.category else None,
                      Usage.model == filters.model if filters.model else None,
                      Run.status == filters.status if filters.status else None]:
        if condition is not None:
            query = query.where(condition)
    records = db.execute(query.order_by(Run.created_at, Run.id).limit(LIMIT+1)).all()
    if len(records) > LIMIT:
        raise HTTPException(422, 'Dataset exceeds 5000 image runs; narrow the filters.')
    # Bound ancestry traversal too, then select each content usage once with IN.
    parents = {r.parent_run_id for r, _, _, _ in records if r.parent_run_id}
    content_usage = []
    if parents:
        lineage = select(Run.id, Run.parent_run_id, Run.kind, literal(0).label('depth')).where(
            Run.id.in_(parents)).cte('lineage', recursive=True)
        lineage = lineage.union(select(Run.id, Run.parent_run_id, Run.kind, lineage.c.depth+1).join(
            lineage, Run.id == lineage.c.parent_run_id).where(lineage.c.depth < 100))
        if db.scalar(select(select(lineage.c.id).where(lineage.c.depth == 100,
                lineage.c.parent_run_id.is_not(None)).exists())):
            raise HTTPException(422, 'Content ancestry exceeds 100 links; dataset cannot be exported completely.')
        content_usage = db.scalars(select(Usage).where(Usage.run_id.in_(select(lineage.c.id).where(
            lineage.c.kind == 'content'))).order_by(Usage.id).limit(LIMIT+1)).all()
        if len(content_usage) > LIMIT:
            raise HTTPException(422, 'Content lineage exceeds dataset bound.')
    key = secrets.token_bytes(32)
    def anon(kind, value):
        return hmac.new(key, f'{kind}:{value}'.encode(), hashlib.sha256).hexdigest() if value else None
    rows, feedback = [], []
    for run, category_id, category, usage in records:
        details = (usage.usage_details or {}) if usage else {}
        original = details.get('original_image') or {}
        sim = run.similarity_result or {}
        row = dict(design_id=anon('design',run.design_id), run_id=anon('run',run.id),
            parent_run_id=anon('run',run.parent_run_id), category_id=category_id, category=category,
            image_version=run.version, operation=run.operation, status=run.status,
            provider=usage.provider if usage else None, model=usage.model if usage else None,
            timestamp=run.created_at.isoformat(), latency_ms=run.latency_ms,
            original_width=original.get('width'), original_height=original.get('height'),
            original_bytes=original.get('bytes'), original_format=original.get('format'),
            stored_width=run.width, stored_height=run.height, stored_bytes=run.image_bytes,
            stored_format=run.image_mime, storage_pipeline=details.get('storage_pipeline'),
            usage_scope='image_run_only', content_usage_scope='unique_content_ancestors_in_statistics_only',
            input_tokens=usage.input_tokens if usage else None, output_tokens=usage.output_tokens if usage else None,
            total_tokens=usage.total_tokens if usage else None,
            input_tokens_basis=(usage.usage_basis or {}).get('input_tokens') if usage else None,
            output_tokens_basis=(usage.usage_basis or {}).get('output_tokens') if usage else None,
            total_tokens_basis=(usage.usage_basis or {}).get('total_tokens') if usage else None,
            estimated_neurons=usage.neurons if usage and usage.usage_basis.get('neurons') == 'estimated' else None,
            actual_neurons=usage.neurons if usage and usage.usage_basis.get('neurons') == 'provider_reported' else None,
            estimated_cost=usage.estimated_cost if usage else None, actual_cost=usage.actual_cost if usage else None,
            currency=usage.cost_currency if usage else None, cost_basis=usage.cost_basis if usage else None,
            similarity_percent=sim.get('similarity_percent'), compared_run_id=anon('run',run.compared_run_id),
            exact_duplicate=sim.get('exact_duplicate'), near_duplicate=sim.get('near_duplicate'),
            similarity_algorithm=sim.get('algorithm'), similarity_version=sim.get('version'),
            similarity_basis=sim.get('basis'), similarity_threshold=sim.get('threshold_percent'),
            rating=run.rating, feedback_present=run.rating is not None, feedback_comment_present=bool(run.feedback_comment),
            human_attribute_adherence=None, human_attribute_adherence_status='not_evaluated')
        rows.append(row)
        if run.rating is not None:
            feedback.append(dict(run_id=row['run_id'], image_version=run.version, category=category,
                rating=run.rating, comment=run.feedback_comment, feedback_at=run.feedback_at))
    resources = aggregate_usage([('image',u) for _,_,_,u in records if u] + [('content_ancestor',u) for u in content_usage])
    return rows, feedback, resources


def aggregate_usage(items):
    groups = {}
    seen = set()
    for scope, usage in items:
        if usage.id in seen:
            continue
        seen.add(usage.id)
        for metric in ('input_tokens','output_tokens','total_tokens','reasoning_tokens','neurons','estimated_cost','actual_cost'):
            basis = (usage.usage_basis or {}).get(metric, 'unknown') if metric not in ('estimated_cost','actual_cost') else (
                'estimated' if metric == 'estimated_cost' else 'provider_reported')
            key = (scope,usage.provider,usage.model,metric,basis,usage.cost_currency if 'cost' in metric else None)
            group = groups.setdefault(key, dict(scope=scope,provider=usage.provider,model=usage.model,metric=metric,
                basis=basis,currency=key[-1],sum=None,samples=0,missing=0))
            value = getattr(usage,metric)
            if value is None:
                group['missing'] += 1
            else:
                group['sum'] = (group['sum'] if group['sum'] is not None else Decimal(0)) + Decimal(str(value))
                group['samples'] += 1
    return list(groups.values())


def statistics(rows, feedback, resources):
    ratings = [r['rating'] for r in rows if r['rating'] is not None]
    latencies = [r['latency_ms'] for r in rows if r['latency_ms'] is not None and r['latency_ms'] >= 0]
    comparisons = {}
    for row in rows:
        if row['similarity_percent'] is None:
            continue
        key = (row['similarity_algorithm'],row['similarity_version'],row['similarity_threshold'])
        group = comparisons.setdefault(key,dict(algorithm=key[0],version=key[1],threshold_percent=key[2],
            samples=0,similarity_percent_sum=0))
        group['samples'] += 1
        group['similarity_percent_sum'] += row['similarity_percent']
    for group in comparisons.values():
        group['average_similarity_percent'] = group.pop('similarity_percent_sum')/group['samples']
    recent_feedback = sorted(feedback, key=lambda r:str(r['feedback_at'] or ''), reverse=True)
    return dict(empty=not rows, total=len(rows), operations=dict(Counter(r['operation'] for r in rows)),
        statuses=dict(Counter(r['status'] for r in rows)), categories=dict(Counter(r['category'] for r in rows)),
        rated=len(ratings), rating_distribution={str(i):ratings.count(i) for i in range(1,6)},
        average_rating=sum(ratings)/len(ratings) if ratings else None,
        average_latency_ms=sum(latencies)/len(latencies) if latencies else None, latency_samples=len(latencies),
        exact_duplicates=sum(r['exact_duplicate'] is True for r in rows),
        near_duplicates=sum(r['near_duplicate'] is True for r in rows),
        similarity_samples=sum(r['similarity_percent'] is not None for r in rows),
        similarity_groups=list(comparisons.values()),
        resources=resources, feedback=recent_feedback[:100], feedback_has_more=len(feedback)>100,
        feedback_limit=100, bound=LIMIT, disclaimer=DISCLAIMER,
        content_scope='Unique content ancestors of filtered image runs; ancestor timestamps/models may be outside image filters.')


def cell(value):
    if value is None:
        return ''
    text = str(value)
    if text.lstrip().startswith(('=','+','-','@','\t','\r','\n')) or text.startswith(('\t','\r','\n')):
        text = "'" + text
    return text


def export_csv(rows):
    # The empty dataset still carries a stable schema, never a fake data row.
    fields = CSV_FIELDS
    output = io.StringIO(newline='')
    writer = csv.writer(output,lineterminator='\r\n')
    writer.writerow(fields)
    writer.writerows([[cell(row.get(field)) for field in fields] for row in rows])
    return ('\ufeff'+output.getvalue()).encode('utf-8')


CSV_FIELDS = ('design_id run_id parent_run_id category_id category image_version operation status provider model timestamp '
    'latency_ms original_width original_height original_bytes original_format stored_width stored_height stored_bytes '
    'stored_format storage_pipeline usage_scope content_usage_scope input_tokens output_tokens total_tokens '
    'input_tokens_basis output_tokens_basis total_tokens_basis estimated_neurons actual_neurons estimated_cost actual_cost '
    'currency cost_basis similarity_percent compared_run_id exact_duplicate near_duplicate similarity_algorithm '
    'similarity_version similarity_basis similarity_threshold rating feedback_present feedback_comment_present human_attribute_adherence '
    'human_attribute_adherence_status').split()
