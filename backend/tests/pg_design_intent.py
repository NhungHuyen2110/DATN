"""Run only in the restored Phase 3.2A scratch DB; fixtures never reach serving stores."""
import json
import os
import uuid
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import engine
from app.models import User, Role, Product
from app.schemas.design_brief import IntentWrite, IntentReset
from app.services.design_intent import binding, write, read, context
from app.services.personalization import build


def main():
    assert os.environ['POSTGRES_DB'] == 'atelier32a_restore_20261201'
    checks = 0
    with engine.connect() as connection:
        outer = connection.begin()
        try:
            with Session(bind=connection, join_transaction_mode='create_savepoint') as db:
                role = db.scalar(select(Role).where(Role.name == 'customer'))
                user = User(role_id=role.id, full_name='Private scratch test', email=str(uuid.uuid4()) + '@example.invalid',
                            password_hash='not-a-login', is_active=True)
                db.add(user); db.flush()
                ident = user.id
                before = build(db, ident)
                saved = read(db, ident, 'scratch-session')
                forms = [
                    {'category': '1', 'ring-mode': 'pair', 'ring-engrave': 'yes', 'ring-engraving-1': 'A', 'ring-engraving-2': 'B'},
                    {'category': '2', 'pendant': 'letter', 'lettering-text': 'Đ', 'necklace-length': '45'},
                    {'category': '4', 'charm': 'name', 'lettering-text': 'Ánh', 'lettering-heart': 'yes', 'charm-count': '2'},
                    {'category': '3', 'earring-symmetry': 'asymmetric', 'earring-left-design': 'Trăng', 'earring-right-design': 'Sao'},
                ]
                for form in forms:
                    saved = write(db, ident, 'scratch-session', IntentWrite(brief=form, expected_revision=saved['revision'],
                                   session_binding=binding('scratch-session')))
                    assert saved['brief']['form'] == form
                    checks += 1
                    current = context(db, ident, 'scratch-session')
                    assert current['retrieval_input']['intent_revision'] == saved['revision']
                    assert current['current_design_intent']['brief']['form'] == form
                    checks += 1
                assert build(db, ident) == before
                checks += 1
                repeated = write(db, ident, 'scratch-session', IntentWrite(brief=forms[-1], expected_revision=saved['revision'],
                                 session_binding=binding('scratch-session')))
                assert repeated['revision'] == saved['revision']
                checks += 1
                cleared = write(db, ident, 'scratch-session', IntentReset(expected_revision=saved['revision'],
                                session_binding=binding('scratch-session')), reset=True)
                assert cleared['brief'] is None and cleared['revision'] > saved['revision']
                checks += 1
        finally:
            outer.rollback()
    print(json.dumps({'postgres_checks_passed': checks, 'outer_transaction_rolled_back': True, 'serving_graph_untouched': True}))


if __name__ == '__main__':
    main()
