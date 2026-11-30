"""Explicit operator commands; dry-run by default, no implicit live DB URL.

Examples (from backend, after reviewed migration):
  python loyalty_tasks.py --database-url ... backfill
  python loyalty_tasks.py --database-url ... backfill --apply
  python loyalty_tasks.py --database-url ... campaign 12
  python loyalty_tasks.py --database-url ... campaign 12 --apply
  python loyalty_tasks.py --database-url ... worker
  python loyalty_tasks.py --database-url ... worker --apply --campaign-id 12 --limit 100

Campaign apply processes one recipient only. Live worker requires explicitly
reviewed campaign IDs and drains only those queued campaigns in
bounded batches (one attempt per 2 seconds). Run a single worker using the
existing backend environment; no new broker/container is needed. Never reset
or retry 'sending' or 'unknown' recipients without SMTP reconciliation.
"""
import argparse
import os
import time
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    sub = parser.add_subparsers(dest="task", required=True)
    backfill = sub.add_parser("backfill")
    backfill.add_argument("--apply", action="store_true")
    campaign = sub.add_parser("campaign")
    campaign.add_argument("id", type=int)
    campaign.add_argument("--apply", action="store_true")
    worker = sub.add_parser("worker")
    worker.add_argument("--apply", action="store_true")
    worker.add_argument("--campaign-id", type=int, action="append",
                        help="Reviewed campaign ID; repeat to allow several campaigns")
    worker.add_argument("--limit", type=int, default=100, choices=range(1, 10001), metavar="1..10000")
    benefits = sub.add_parser('provision-benefits')
    benefits.add_argument('--apply', action='store_true')
    benefits.add_argument('--activate', action='store_true')
    args = parser.parse_args()
    if args.task == 'worker' and args.apply and not args.campaign_id:
        parser.error('worker --apply requires reviewed --campaign-id values')
    os.environ["LUMIERE_LOAD_DOTENV"] = "false"
    os.environ.setdefault("POSTGRES_DB", "unused")
    os.environ.setdefault("POSTGRES_PASSWORD", "unused")
    from app.services.loyalty import backfill as run_backfill
    from app.services.marketing import process_one
    engine = create_engine(args.database_url)
    try:
        with Session(engine) as db:
            if args.task == 'provision-benefits':
                from app.services.coupons import provision_member_benefits
                result = provision_member_benefits(db, apply=args.apply, activate=args.activate)
                if args.apply:
                    db.commit()
                else:
                    db.rollback()
            elif args.task == "backfill":
                result = run_backfill(db, apply=args.apply)
            elif args.task == "campaign":
                result = process_one(db, args.id, dry_run=not args.apply)
            else:
                from app.models import MarketingCampaign
                attempts = 0
                while attempts < args.limit:
                    query = select(MarketingCampaign.id).where(MarketingCampaign.status == "queued")
                    if args.campaign_id:
                        query = query.where(MarketingCampaign.id.in_(args.campaign_id))
                    ident = db.scalar(query.order_by(MarketingCampaign.id).limit(1))
                    if ident is None:
                        break
                    result = process_one(db, ident, dry_run=not args.apply)
                    if not args.apply:
                        print(result)
                        return
                    attempts += int(result["processed"])
                    time.sleep(2)
                result = {"processed": attempts, "dry_run": not args.apply}
            print(result)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
