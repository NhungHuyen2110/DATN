"""Short committed usage/claim/recovery transactions. Never call a provider here."""
from uuid import UUID, uuid4
import time
from fastapi import HTTPException
from sqlalchemy import func, select, update, text
from app.models import AtelierDesign as Design, AtelierGenerationRun as Run, AtelierAIUsage as Usage
from app.services import atelier_admission as admission
from shared.atelier_dispatch import METRICS, digest, ticket, verify


def locked(db, usage_id):
    identity = db.execute(select(Usage.user_id, Usage.design_id, Usage.run_id, Usage.provider).where(Usage.id == usage_id)).one_or_none()
    if not identity:
        raise HTTPException(404, 'Not found')
    now = admission.locks(db, identity.provider, identity.user_id)
    user, design, run = admission.lock_rows(db, identity.user_id, identity.design_id, identity.run_id)
    usage = db.scalar(select(Usage).where(Usage.id == usage_id).with_for_update())
    return now, user, design, run, usage


def bind_input(factory, reservation, inputs):
    with factory.begin() as db:
        now, user, design, run, usage = locked(db, reservation['usage_id'])
        if usage.invocation_state != 'not_attempted' or usage.reservation_settled_at is not None or usage.reservation_expires_at <= now:
            raise HTTPException(409, 'Reservation is no longer dispatchable.')
        if run.kind == 'image' and inputs != {'prompt':run.validated_prompt,'steps':run.generation_parameters['steps']}:
            raise HTTPException(409, 'Image input must match the immutable accepted prompt.')
        input_hash = digest(inputs)
        details = dict(usage.usage_details or {})
        if details.get('input_sha256') not in (None, input_hash):
            raise HTTPException(409, 'Reservation input is immutable.')
        usage.usage_details = dict(details, input_sha256=input_hash)
        run.processing_stage, run.stage_updated_at = 'dispatch', now
        return ticket(run.id, usage.id, user.id, input_hash, run.request_sha256, usage.reservation_expires_at.timestamp(),
                      provider=usage.provider, model=usage.model,
                      operations=(usage.usage_details or {}).get('operations'),
                      acceptance=(usage.usage_details or {}).get('acceptance', {}).get('scope'))


def claim_bound(usage, wire_bytes, policy):
    details = usage.usage_details or {}
    if type(wire_bytes) is not int or not 0 < wire_bytes <= min(details.get('max_wire_bytes', 0), policy.max_wire_bytes):
        return False
    if getattr(policy, 'operations', None):
        return details.get('operations') == policy.operations
    if getattr(policy, 'acceptance', None):
        # Explicit risk allowance: these are local stop thresholds, NOT provider
        # resource/billing hard bounds. The production bound checks stay below.
        return details.get('acceptance', {}).get('scope') == policy.acceptance
    if usage.provider == 'groq':
        return wire_bytes + details.get('approved_overhead_tokens', 0) + 640 <= usage.reservation_units.get('tokens', 0)
    from decimal import Decimal
    from shared.atelier_image import estimated_neurons
    return (usage.provider == 'cloudflare' and policy.output_bound_verified and
            details.get('max_output_width') == policy.max_output_width and details.get('max_output_height') == policy.max_output_height and
            Decimal(str(usage.reservation_units.get('neurons', 0))) >= policy.reservation_neurons >=
            estimated_neurons(policy.max_output_width, policy.max_output_height))


def claim(factory, signed, wire_bytes, policy):
    body = verify(signed, expiry=False)
    with factory.begin() as db:
        now, user, design, run, usage = locked(db, UUID(body['usage_id']))
        admission.revalidate(policy, now)
        if (not user.is_active or user.role.name != 'customer' or str(run.id) != body['run_id'] or user.id != body['user_id'] or
                run.request_sha256 != body['request_sha256'] or usage.provider != body['provider'] or usage.model != body['model'] or
                usage.provider != policy.provider or usage.model != policy.model or
                usage.policy_version != policy.version or
                (usage.usage_details or {}).get('policy_sha256') != admission.policy_fingerprint(policy) or
                (usage.usage_details or {}).get('input_sha256') != body['input_sha256'] or
                (usage.usage_details or {}).get('operations') != body.get('operations') or
                usage.reservation_expires_at <= now or body['expires'] != int(usage.reservation_expires_at.timestamp()) or
                not claim_bound(usage, wire_bytes, policy) or
                run.status != 'reserved' or usage.reservation_settled_at is not None):
            raise HTTPException(409, 'Invocation does not match an active approved reservation.')
        # Preserve global -> provider -> account -> rows lock order. The reserved
        # row occupies the new window already; replace it once rather than adding
        # a second request. Policy changes require a fresh approved reservation.
        capacity = admission.check_image_capacity if usage.provider == 'cloudflare' else admission.check_capacity
        capacity(db, policy, user.id, now, claiming=usage.id)
        if getattr(policy, 'acceptance', None):
            from app.services.atelier_local_acceptance import admit
            admit(db, policy, user.id, now, run.operation, claiming=usage)
        claim_token = uuid4()
        claimed = db.execute(update(Usage).where(Usage.id == usage.id, Usage.invocation_state == 'not_attempted').values(
            invocation_state='dispatch_claimed', dispatch_claim_token=claim_token, dispatch_claimed_at=now).returning(Usage.id)).scalar_one_or_none()
        if claimed is None:
            raise HTTPException(409, 'Invocation was already claimed; redispatch is forbidden.')
        run.status, run.processing_stage, run.stage_updated_at, run.started_at = 'running', 'provider', now, now
        return {'claimed':True, 'claim_token':str(claim_token)}


def observe(factory, signed, claim_token, metrics, provider_request_id=None, latency_ms=None):
    body = verify(signed, expiry=False)  # A late response must remain recordable after lease expiry.
    with factory.begin() as db:
        now, user, design, run, usage = locked(db, UUID(body['usage_id']))
        if str(usage.dispatch_claim_token) != str(claim_token) or str(run.id) != body['run_id']:
            raise HTTPException(409, 'Invalid observation claim.')
        if usage.reservation_settled_at is not None:
            raise HTTPException(409, 'Usage is already settled.')
        # First receipt is a durable upper bound on invocation time, not billed
        # time. A duplicate/late callback cannot move this observation forward.
        if usage.invocation_state != 'response_received':
            usage.usage_details = dict(usage.usage_details or {}, response_observed_at_us=int(now.timestamp()*1000000))
        values = {key:metrics.get(key) for key in METRICS}
        if usage.provider == 'cloudflare' and any(value is not None for value in values.values()):
            # This FLUX endpoint documents image bytes, not billable metrics.
            raise HTTPException(422, 'Authoritative image usage evidence is unavailable.')
        for key, value in values.items():
            if value is not None and (type(value) is not int or not 0 <= value <= 10**9):
                raise HTTPException(422, 'Invalid usage metric.')
        if (all(values[k] is not None for k in ('input_tokens','output_tokens','total_tokens')) and
                values['total_tokens'] != values['input_tokens'] + values['output_tokens']):
            raise HTTPException(422, 'Inconsistent token usage.')
        if values['reasoning_tokens'] is not None and values['output_tokens'] is not None and values['reasoning_tokens'] > values['output_tokens']:
            raise HTTPException(422, 'Invalid reasoning subset.')
        basis = dict(usage.usage_basis)
        for key, value in values.items():
            previous = getattr(usage, key)
            if value is not None:
                if previous is not None and previous != value:
                    raise HTTPException(409, 'Observed metric cannot be overwritten.')
                setattr(usage, key, value); basis[key] = 'provider_reported'
        usage.usage_basis = basis
        usage.invocation_state = 'response_received'
        if usage.status == 'unknown':
            usage.status = 'reserved'
        if provider_request_id:
            if usage.provider_request_id not in (None, provider_request_id):
                raise HTTPException(409, 'Provider request identity changed.')
            usage.provider_request_id = provider_request_id
        if latency_ms is not None:
            usage.latency_ms = latency_ms
        if usage.provider == 'groq' and usage.total_tokens is not None and usage.total_tokens > usage.reservation_units['tokens']:
            usage.usage_details = dict(usage.usage_details or {}, bound_exceeded=True)
        # No settlement yet: semantic validation and result finalization may fail.
        return {'recorded':True}


def charge_window_known(usage):
    details = usage.usage_details or {}
    seconds, observed = details.get('accounting_window_seconds'), details.get('response_observed_at_us')
    if type(seconds) is not int or seconds <= 0 or type(observed) is not int or usage.dispatch_claimed_at is None:
        return False
    claimed = int(usage.dispatch_claimed_at.timestamp()*1000000)
    return observed >= claimed and claimed // (seconds*1000000) == observed // (seconds*1000000)


def can_settle(usage):
    return (usage.provider == 'groq' and usage.total_tokens is not None and
            usage.usage_basis.get('total_tokens') == 'provider_reported' and
            not (usage.usage_details or {}).get('bound_exceeded') and charge_window_known(usage))


def finish(factory, usage_id, proposal=None, safe_error_code=None):
    with factory.begin() as db:
        now, user, design, run, usage = locked(db, usage_id)
        if run.kind != 'content':
            raise HTTPException(409, 'Content invocation required.')
        if run.status in ('succeeded','failed','cancelled'):
            return  # No second provider invocation or output rewrite.
        if usage.invocation_state == 'not_attempted':
            usage.status, usage.finished_at, usage.reservation_settled_at = 'cancelled', now, now
            run.status, run.processing_stage, design.status = 'failed', 'failed', 'failed'
        elif usage.invocation_state in ('dispatch_claimed','outcome_unknown'):
            usage.invocation_state, usage.status = 'outcome_unknown', 'unknown'
            run.status, run.processing_stage = 'unknown', 'unknown'
            safe_error_code = 'outcome_unknown'
        else:
            success = proposal is not None
            usage.status, usage.finished_at = ('succeeded' if success else 'failed'), now
            run.status = 'succeeded' if success else 'failed'
            run.processing_stage, design.status = ('completed', 'ready') if success else ('failed', 'failed')
            if can_settle(usage):
                usage.reservation_settled_at = now
            if success:
                design.validated_proposal, design.proposal_sha256 = proposal, digest(proposal)
                design.proposal_schema_version = proposal['schema_version']
                design.validation_version, design.validated_at = 'atelier-v5-final-validation', now
                design.material_id, design.gemstone_id = proposal['material']['id'], proposal['gemstone']['id']
        if run.status != 'unknown':
            run.finished_at = now
        run.safe_error_code = usage.safe_error_code = safe_error_code
        run.stage_updated_at = now
        if run.started_at:
            run.latency_ms = max(0, int((now-run.started_at).total_seconds()*1000))


def recover(factory, limit=100, *, time_budget_seconds=5, allowed=lambda: True):
    """Bounded operator/worker entry point. Never resends an invocation.

    Pre-dispatch expiry proves not_attempted under the same locks/CAS boundary;
    post-dispatch expiry retains the reservation and marks outcome unknown.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Recovery batch must be an integer in 1..100')
    if type(time_budget_seconds) is not int or not 1 <= time_budget_seconds <= 30:
        raise ValueError('Recovery time budget must be an integer in 1..30 seconds')
    if not allowed():
        return 0
    deadline = time.monotonic() + time_budget_seconds
    with factory() as db:
        db.execute(text("SET LOCAL statement_timeout = '2000ms'"))
        ids = list(db.scalars(select(Usage.id).join(Run,Run.id == Usage.run_id).where(Usage.reservation_settled_at.is_(None),
            Run.status.in_(('reserved','running','unknown')), Usage.reservation_expires_at < func.clock_timestamp(),
            Usage.invocation_state.in_(('not_attempted','dispatch_claimed','response_received')))
            .order_by(Usage.reserved_at, Usage.id).limit(limit)))
    recovered = 0
    for ident in ids:
        if time.monotonic() >= deadline or not allowed():
            break
        with factory.begin() as db:
            db.execute(text("SET LOCAL statement_timeout = '2000ms'"))
            db.execute(text("SET LOCAL lock_timeout = '1000ms'"))
            now, user, design, run, usage = locked(db, ident)
            if not allowed():
                break  # Recheck after lock waits and before any mutation.
            if (usage.reservation_settled_at is not None or usage.reservation_expires_at >= now or
                    run.status not in ('reserved','running','unknown')):
                continue
            if usage.invocation_state == 'not_attempted':
                usage.status, usage.finished_at, usage.reservation_settled_at = 'cancelled', now, now
                run.status, run.processing_stage, run.finished_at = 'cancelled','cancelled',now
                if run.kind == 'content':
                    design.status = 'failed'
            elif usage.invocation_state == 'dispatch_claimed':
                usage.invocation_state, usage.status = 'outcome_unknown','unknown'
                run.status, run.processing_stage = 'unknown','unknown'
                run.safe_error_code = usage.safe_error_code = 'outcome_unknown'
            elif usage.invocation_state == 'response_received':
                usage.status, usage.finished_at = 'failed', now
                run.status, run.processing_stage, run.finished_at = 'failed','failed',now
                if run.kind == 'content':
                    design.status = 'failed'
                run.safe_error_code = usage.safe_error_code = 'storage_failed'
                if can_settle(usage):
                    usage.reservation_settled_at = now
            else:
                continue
            run.stage_updated_at = now
            recovered += 1
    return recovered


def finish_image(factory, usage_id, artifact=None, safe_error_code=None, *, bound_exceeded=False, provider_latency_ms=None):
    """File is durably published first. DB commit never deletes that artifact.

    Unknown attempts and estimates retain their bound; there is no automatic
    billed-usage reconciliation, refund, redispatch or parent-content mutation.
    """
    from shared.atelier_image import estimate, similarity
    with factory.begin() as db:
        now, user, design, run, usage = locked(db, usage_id)
        if run.kind != 'image' or usage.provider != 'cloudflare':
            raise HTTPException(409, 'Image invocation required.')
        if run.status in ('succeeded', 'failed', 'cancelled'):
            return
        if bound_exceeded:
            usage.usage_details = dict(usage.usage_details or {}, bound_exceeded=True)
        if usage.invocation_state == 'not_attempted':
            usage.status, usage.finished_at, usage.reservation_settled_at = 'cancelled', now, now
            run.status, run.processing_stage = 'cancelled', 'cancelled'
        elif usage.invocation_state in ('dispatch_claimed', 'outcome_unknown'):
            usage.invocation_state, usage.status = 'outcome_unknown', 'unknown'
            run.status, run.processing_stage, safe_error_code = 'unknown', 'unknown', 'outcome_unknown'
        else:
            usage.status = run.status = 'succeeded' if artifact is not None else 'failed'
            run.processing_stage = 'completed' if artifact is not None else 'failed'
            usage.finished_at = now
            if artifact is not None:
                details = usage.usage_details or {}
                original = artifact['original']
                if (artifact['key'] != details.get('artifact_key') or original['width'] > details['max_output_width'] or
                        original['height'] > details['max_output_height']):
                    raise HTTPException(409, 'Artifact does not match the approved image reservation.')
                cost = estimate(original['width'], original['height'])
                usage.neurons, usage.estimated_cost = cost['neurons'], cost['estimated_cost']
                usage.cost_currency, usage.cost_basis, usage.pricing_snapshot = 'USD', 'estimated', cost['pricing_snapshot']
                usage.usage_basis = dict(usage.usage_basis, neurons='estimated')
                usage.usage_details = dict(details, estimate_basis='original_provider_dimensions_and_published_step_tile_price',
                    original_image=original, storage_pipeline=artifact['storage_pipeline'],
                    billed_usage_authoritative=False, artifact_receipt=artifact['key']+'.receipt')
                if provider_latency_ms is not None:
                    usage.latency_ms = provider_latency_ms
                run.image_path, run.image_mime, run.image_bytes = artifact['key'], artifact['mime'], artifact['bytes']
                run.width, run.height, run.image_sha256 = artifact['width'], artifact['height'], artifact['sha256']
                run.image_phash, run.phash_version = artifact['phash'], artifact['phash_version']
                with db.no_autoflush:
                    prior = db.execute(select(Run, Usage).join(Usage,Usage.run_id==Run.id).where(
                        Run.user_id==run.user_id, Run.design_id==run.design_id,
                        Run.proposal_sha256==run.proposal_sha256, Run.kind=='image',
                        Run.status=='succeeded', Run.version < run.version)).all()
                comparisons = []
                for earlier, earlier_usage in prior:
                    other = {'sha256':earlier.image_sha256,'phash':earlier.image_phash,
                             'phash_version':earlier.phash_version,
                             'storage_pipeline':(earlier_usage.usage_details or {}).get('storage_pipeline')}
                    value = similarity(artifact, other, details['similarity_threshold_percent'])
                    if value is not None:
                        comparisons.append((earlier.id, value))
                if comparisons:
                    compared_id, value = max(comparisons, key=lambda item:(item[1]['exact_duplicate'],item[1]['similarity_percent']))
                    run.compared_run_id = compared_id
                    run.similarity_result = dict(value, compared_run_id=str(compared_id),
                        compared_count=len(comparisons), policy_version=usage.policy_version)
            # Actual cost remains NULL. A 57.6-neuron estimate is never used as
            # evidence to settle/release an unknown provider charge.
        if run.status != 'unknown':
            run.finished_at = now
        run.safe_error_code = usage.safe_error_code = safe_error_code
        run.stage_updated_at = now
        if run.started_at:
            run.latency_ms = max(0, int((now-run.started_at).total_seconds()*1000))
        # Finalize the complete run before the design's selection guard reads it.
        if artifact is not None and run.status == 'succeeded' and design.selected_generation_id is None:
            db.flush([run])
            design.selected_generation_id = run.id
