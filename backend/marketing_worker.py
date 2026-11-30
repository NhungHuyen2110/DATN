"""Bounded, explicitly reviewed email batches; dry-run unless --apply.

Uses existing outbox/SMTP services. Never scans all queued campaigns. Campaigns
1..3 are permanently excluded from this operator entry point. No backfill.
Run one instance with the same persistent state directory across restarts.
"""
import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import signal
import threading
import time

HISTORICAL_MAX_ID = 3
INTERVAL_SECONDS = 20
ROLLING_LIMIT = 100


def reviewed_ids(values):
    ids = sorted(set(values))
    if not ids or any(i <= HISTORICAL_MAX_ID for i in ids):
        raise ValueError('Explicit reviewed campaign IDs greater than 3 are required')
    return ids


@contextmanager
def state_lock(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / 'worker.lock').open('a+b') as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def load_reservations(folder):
    path = folder / 'reservations.json'
    if not path.exists():
        return []
    values = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(values, list) or any(type(v) not in (int, float) or v < 0
                                          or not math.isfinite(v) for v in values)):
        raise ValueError('Invalid pacing state; operator review required')
    return sorted(values)


def reserve(folder, values):
    temp = folder / 'reservations.tmp'
    with temp.open('w', encoding='utf-8') as handle:
        json.dump(values, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, folder / 'reservations.json')


def run_batch(engine, ids, folder, *, apply=False, tier_notifications=False,
              limit=10, stop=None, transport=None, clock=time.time):
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.models import MarketingCampaign, CampaignRecipient
    from app.services.email_settings import setting, origin
    from app.services.marketing import process_one, now
    ids = reviewed_ids(ids)
    if not 1 <= limit <= 100:
        raise ValueError('Batch limit must be 1..100')
    stop = stop if stop is not None else threading.Event()
    folder = Path(folder)
    # Validate the entire allowlist before claiming anyone.
    with Session(engine) as db:
        campaigns = list(db.scalars(select(MarketingCampaign).where(MarketingCampaign.id.in_(ids))))
        if len(campaigns) != len(ids):
            raise ValueError('Reviewed campaign not found')
        if any(c.automatic_tier for c in campaigns) and not tier_notifications:
            raise ValueError('Tier notifications require separate explicit approval')
        if not apply:
            return {'dry_run': True, 'campaigns': [dict(id=c.id, **process_one(db, c.id)) for c in campaigns]}
    if transport is None and setting('MARKETING_EMAIL_ENABLED', 'false').lower() != 'true':
        raise RuntimeError('Marketing delivery disabled')
    origin(setting('MARKETING_PUBLIC_BASE_URL').rstrip('/'))
    processed = 0
    reason = 'batch_limit'
    with state_lock(folder):
        values = load_reservations(folder)
        while processed < limit:
            if stop.is_set() or (folder / 'STOP').exists():
                reason = 'stop_requested'
                break
            stamp = clock()
            values = [v for v in values if v > stamp - 86400]
            if len(values) >= ROLLING_LIMIT:
                reason = 'rolling_24h_budget'
                break
            delay = max(0, values[-1] + INTERVAL_SECONDS - stamp) if values else 0
            if delay:
                if stop.wait(min(delay, 1)):
                    continue
                continue
            with Session(engine) as db:
                ident = db.scalar(select(MarketingCampaign.id).where(
                    MarketingCampaign.id.in_(ids), MarketingCampaign.status == 'queued',
                    select(CampaignRecipient.id).where(
                        CampaignRecipient.campaign_id == MarketingCampaign.id,
                        CampaignRecipient.delivery_status == 'pending').exists()
                ).order_by(MarketingCampaign.id).limit(1))
            if ident is None:
                reason = 'no_pending_recipients'
                break
            # Reserve BEFORE claiming/sending; a crash consumes budget safely.
            values.append(stamp)
            reserve(folder, values)
            with Session(engine) as db:
                result = process_one(db, ident, dry_run=False, transport=transport)
                if not result['processed']:
                    reason = 'campaign_pacing_or_state_changed'
                    break
                processed += 1
                from sqlalchemy import func
                # Same campaign lock used by queue/claim and tier re-enqueue.
                db.rollback()
                c = db.scalar(select(MarketingCampaign).where(
                    MarketingCampaign.id == ident).with_for_update())
                counts = dict(db.execute(select(CampaignRecipient.delivery_status, func.count()).where(
                    CampaignRecipient.campaign_id == ident).group_by(CampaignRecipient.delivery_status)).all())
                if not any(counts.get(s, 0) for s in ('pending', 'sending', 'unknown')):
                    c.status, c.sent_at = 'completed', now()
                db.commit()
            print(json.dumps({'event': 'recipient_processed', 'campaign_id': ident, 'counts': counts}), flush=True)
        return {'processed': processed, 'dry_run': False, 'reason': reason}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--campaign-id', type=int, action='append', required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--tier-notifications', action='store_true')
    parser.add_argument('--limit', type=int, default=10)
    parser.add_argument('--state-dir', type=Path, required=True,
                        help='Persistent directory shared by every invocation; STOP file pauses claims')
    args = parser.parse_args()
    try:
        ids = reviewed_ids(args.campaign_id)
    except ValueError as exc:
        parser.error(str(exc))
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    # Existing backend environment supplies DB credentials, never command argv.
    from app.core.database import engine
    try:
        print(json.dumps(run_batch(engine, ids, args.state_dir, apply=args.apply,
            tier_notifications=args.tier_notifications, limit=args.limit, stop=stop)), flush=True)
    except Exception as exc:
        # SMTP exceptions and connection URLs can contain secrets.
        print(json.dumps({'event': 'worker_stopped', 'error_type': type(exc).__name__,
                          'action': 'operator_review_required'}), flush=True)
        raise SystemExit(1)
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
