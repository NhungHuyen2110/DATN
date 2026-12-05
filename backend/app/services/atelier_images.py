"""Business owns image reservation, lifecycle, artifacts and authorization."""
import os
from urllib.parse import urlsplit
import httpx
from fastapi import HTTPException
from sqlalchemy import select
from app.core.database import SessionLocal
from app.models import AtelierGenerationRun as Run
from app.services import atelier_admission as admission, atelier_usage as ledger, atelier_persistence as persistence
from app.services import atelier_image_storage as storage
from shared.atelier_image import ImageError, MAX_BYTES, inspect_image, optimize


def request_image(inputs, signed):
    base = os.getenv('LUMIERE_AI_INTERNAL_URL', 'http://ai-api:8000')
    parsed = urlsplit(base)
    token = os.getenv('LUMIERE_AI_DIAGNOSTICS_TOKEN', '')
    if (parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or
            parsed.path not in ('','/') or parsed.query or parsed.fragment or not token):
        raise ImageError('invalid_private_ai_configuration')
    try:
        with httpx.Client(verify=True, trust_env=False, follow_redirects=False, timeout=httpx.Timeout(80, connect=3)) as client:
            with client.stream('POST', base.rstrip('/')+'/internal/atelier/persistent-image',
                json={'input':inputs, **signed}, headers={'Authorization':'Bearer '+token, 'Accept-Encoding':'identity'}) as response:
                if response.status_code != 200:
                    raise ImageError('private_image_provider_rejected')
                if response.headers.get('content-encoding','identity') != 'identity':
                    raise ImageError('private_image_encoding')
                result = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    if len(result)+len(chunk) > MAX_BYTES:
                        raise ImageError('private_image_size')
                    result.extend(chunk)
                latency = response.headers.get('x-atelier-image-latency-ms','')
                latency = int(latency) if latency.isdigit() and len(latency) < 10 else None
                return bytes(result), latency
    except httpx.HTTPError:
        raise ImageError('private_image_transport_failed') from None


def create(user, design_id, parent_id, key, *, factory=None, regenerate=False, acceptance=False, confirmation=None):
    factory = factory or SessionLocal
    persistence.enabled(); persistence.customer(user)
    if acceptance:
        from app.services.atelier_local_acceptance import provider_policy
        policy = provider_policy('cloudflare', owner_id=user.id)
    else:
        policy = admission.load_image_policy()
    try:
        from PIL import features
        if not features.check('webp'):
            raise ImageError('webp_encoder_unavailable')
        store = storage.configured()  # fail before reservation if storage absent
    except (ImageError, OSError, ImportError):
        raise HTTPException(503, 'Persistent private image storage is unavailable.') from None
    reservation = admission.reserve_image(factory, policy, user.id, design_id, parent_id, key, regenerate=regenerate, confirmation=confirmation)
    if reservation['existing']:
        with factory() as db:
            return persistence.run_state(db, user.id, reservation['run_id'])
    finalizing = False
    try:
        signed = ledger.bind_input(factory, reservation, reservation['input'])
        raw, latency = request_image(reservation['input'], signed)
        persistence.stage(factory, reservation, 'validation')
        original = inspect_image(raw, perceptual_hash=False)
        if original['width'] > policy.max_output_width or original['height'] > policy.max_output_height:
            raise ImageError('output_exceeds_approved_bound')
        raw, metadata = optimize(raw)
        persistence.stage(factory, reservation, 'storage')
        store.put(reservation['artifact_key'], raw, reservation['run_id'], metadata=metadata)
        finalizing = True
        ledger.finish_image(factory, reservation['usage_id'], {**metadata,'key':reservation['artifact_key']}, provider_latency_ms=latency)
    except Exception as error:
        if finalizing:
            # Commit may have succeeded while its acknowledgement was lost.
            # Keep immutable receipt/blob + reservation; no second finalize.
            raise HTTPException(503, 'Image finalization uncertain; durable artifact retained for reconciliation.') from None
        code = 'storage_failed' if isinstance(error, ImageError) and error.code.startswith('storage_') else 'validation_failed' if isinstance(error, ImageError) and error.code in ('output_exceeds_approved_bound','corrupt_or_bomb_image','image_format','image_dimensions','image_size') else 'provider_error'
        try:
            ledger.finish_image(factory, reservation['usage_id'], safe_error_code=code,
                bound_exceeded=isinstance(error, ImageError) and error.code=='output_exceeds_approved_bound')
        except Exception:
            raise HTTPException(503, 'Image outcome retained for reconciliation.') from None
        raise HTTPException(503, 'Image was not completed; content and usage are retained.') from None
    with factory() as db:
        return persistence.run_state(db, user.id, reservation['run_id'])


def deliver(db, user, run_id):
    persistence.customer(user)
    # Owner predicate before storage configuration or any filesystem access.
    run = db.scalar(select(Run).where(Run.id==run_id, Run.user_id==user.id, Run.kind=='image', Run.status=='succeeded'))
    if run is None:
        raise HTTPException(404, 'Not found')
    from app.models import AtelierDesign as Design
    owner = db.scalar(select(Design.id).where(Design.id==run.design_id, Design.user_id==user.id))
    if owner is None:
        raise HTTPException(404, 'Not found')
    return read_asset(run)


def read_asset(run):
    """Only call after customer ownership or frozen Admin review authorization."""
    try:
        raw = storage.configured().read(run.image_path, run.image_sha256, run.image_bytes)
        metadata = inspect_image(raw, perceptual_hash=False)
        if (metadata['mime'],metadata['width'],metadata['height']) != (run.image_mime,run.width,run.height):
            raise ImageError('storage_metadata_mismatch')
    except (ImageError, OSError):
        raise HTTPException(404, 'Not found') from None
    return raw, metadata['mime']


def regeneration_source(db, user, run_id):
    """Image-only regeneration input; never Groq, retrieval or a client prompt."""
    persistence.customer(user)
    run = db.scalar(select(Run).where(Run.id==run_id, Run.user_id==user.id,
                                     Run.kind=='image', Run.status=='succeeded'))
    if run is None:
        raise HTTPException(404, 'Not found')
    return {'source_image_run_id':run.id,'design_id':run.design_id,
            'proposal_sha256':run.proposal_sha256,'prompt':run.validated_prompt,'steps':4}


def regenerate(user, run_id, key, *, factory=None, acceptance=False, confirmation=None):
    factory = factory or SessionLocal
    persistence.enabled(); persistence.customer(user)
    with factory() as db:
        source = regeneration_source(db, user, run_id)
    return create(user, source['design_id'], source['source_image_run_id'], key,
                  factory=factory, regenerate=True, acceptance=acceptance, confirmation=confirmation)


def select_image(factory, user, design_id, run_id):
    from app.models import AtelierDesign as Design
    persistence.enabled(); persistence.customer(user)
    with factory.begin() as db:
        owner, design, run = admission.lock_rows(db, user.id, design_id, run_id)
        persistence.customer(owner)
        from app.services.atelier_review import no_active
        no_active(db, user.id)
        if design.pricing_snapshot is not None and design.selected_generation_id != run.id:
            raise HTTPException(409, 'Ảnh đã gắn với dự toán bất biến; hãy tạo thiết kế mới để chọn phương án khác.')
        if design.status != 'ready' or run.kind != 'image' or run.status != 'succeeded' or run.proposal_sha256 != design.proposal_sha256:
            raise HTTPException(409, 'A successful image of this ready design is required.')
        design.selected_generation_id = run.id
    return {'selected_generation_id':str(run_id)}


def artifact_recovery_candidates(db, store, limit=100):
    """Bounded read-only reconciliation inventory; never removes or retries."""
    from app.models import AtelierAIUsage as Usage
    result = []
    for name in store.recovery_candidates(limit):
        key = name[:-len('.receipt')] if name.endswith('.receipt') else None
        row = db.execute(select(Run.id,Run.status,Run.image_path).join(Usage,Usage.run_id==Run.id)
                         .where(Usage.usage_details['artifact_key'].astext==key)).one_or_none() if key else None
        result.append({'artifact_receipt':name,'run_id':str(row.id) if row else None,
                       'classification':'referenced_success' if row and row.status=='succeeded' and row.image_path==key else 'requires_reconciliation'})
    return result
