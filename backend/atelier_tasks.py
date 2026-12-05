"""Internal stdin/stdout worker bridge; never exposed as an HTTP endpoint."""
import json
import sys
from sqlalchemy import select
from app.core.database import SessionLocal
from app.models.personalization import PreferenceProfile
from app.services.personalization import reconcile


def main():
    with SessionLocal.begin() as db:
        if sys.argv[1] == 'reconcile':
            print(json.dumps(reconcile(db)))
        elif sys.argv[1] == 'ack':
            for entry in json.load(sys.stdin):
                row = db.scalar(select(PreferenceProfile).where(PreferenceProfile.graph_key == entry['graph_key']).with_for_update())
                if row and row.fingerprint == entry['fingerprint']:
                    row.synced_fingerprint = entry['fingerprint']
            print('{}')
        else:
            raise ValueError('Unknown worker operation')


if __name__ == '__main__':
    main()
