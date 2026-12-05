"""Ranking-blind factual reference. No ranking, capture, path or history input.

Hard compatibility and subjective relevance are separate axes. Unknown is never
converted to a negative relevance grade. All known matches have the SAME gain.
"""
from collections import Counter
from decimal import Decimal
import math

VERSION = 'atelier32c34-factual-reference-v1'
SUBJECTIVE = {'theme', 'occasion', 'season', 'color', 'notes', 'other'}
TAXONOMY = {'category', 'material', 'gemstone'}


def judge(product, intent, reviews_enabled=False):
    """Use only explicit catalog facts and normalized requested constraints."""
    checks = []

    def add(field, state, reason):
        checks.append({'field': field, 'state': state, 'reason': reason})

    visible, stock = product.get('is_visible'), product.get('stock')
    if visible is False or (stock is not None and stock <= 0):
        add('availability', 'mismatch', 'explicitly hidden or out of stock')
    elif visible is True and stock is not None:
        add('availability', 'known_match', 'visible and positive stock')
    else:
        add('availability', 'insufficient_evidence', 'availability fact missing')
    form = intent['form']
    for field in sorted(TAXONOMY & form.keys()):
        actual = product.get('attributes', {}).get(field)
        state = ('insufficient_evidence' if actual is None else
                 'known_match' if int(actual) == int(form[field]) else 'mismatch')
        add(field, state, 'structured taxonomy ID comparison')
    if intent.get('budget_vnd') is not None:
        price = product.get('price_vnd')
        state = ('insufficient_evidence' if price is None else
                 'known_match' if Decimal(price) <= Decimal(intent['budget_vnd']) else 'mismatch')
        add('budget', state, 'exact Decimal sale price <= requested maximum')
    for field, label in [('style', 'Style'), ('audience', 'Audience')]:
        if field in form:
            # The frozen store contains positive, nonexhaustive review evidence.
            proof = product.get('reviews', {}).get(label + ':' + str(form[field]))
            add(field, 'known_match' if reviews_enabled and proof else 'insufficient_evidence',
                'active permitted positive review' if reviews_enabled and proof else
                'no permitted positive proof; other reviews do not imply negation')
    if intent.get('stone_policy') == 'without_stones':
        proof = product.get('verified_stone_free')
        add('stone_free', 'known_match' if proof is True else
            'mismatch' if proof is False else 'insufficient_evidence',
            'requires explicit verified stone-free fact; absent links/text are not proof')
    subjective = sorted(SUBJECTIVE & form.keys())
    # The frozen v1 catalog has no structured manufacturing/dimension store.
    # Fail closed for every unrecognized form field instead of relying on family ID.
    for field in sorted(form.keys() - TAXONOMY - SUBJECTIVE - {'budget', 'style', 'audience'}):
        add(field, 'insufficient_evidence', 'no verified structural attribute in frozen schema')
    states = {c['state'] for c in checks}
    hard = ('mismatch' if 'mismatch' in states else 'insufficient_evidence'
            if 'insufficient_evidence' in states else 'known_match')
    return {'hard_state': hard, 'subjective_relevance': 'unjudged',
            'subjective_requested_fields': subjective,
            'hard_gain': 1 if hard == 'known_match' else 0 if hard == 'mismatch' else None,
            'checks': checks}


def query_reference(labels):
    counts = Counter(v['hard_state'] for v in labels.values())
    # Exhaustive catalog support is required even if some matches are known.
    complete = not counts['insufficient_evidence']
    state = ('known_match' if counts['known_match'] else
             'insufficient_evidence' if not complete else 'known_no_match')
    return {'reference_state': state, 'counts': dict(counts),
            'catalog_labels_complete': complete, 'known_match_count': counts['known_match'],
            'ranking_supported': complete and bool(counts['known_match'])}


def ranking_metrics(ids, labels, k):
    """Exhaustive binary hard-compatibility reference, never pool/human Recall."""
    if not query_reference(labels)['ranking_supported']:
        return {'precision_at_k': None, 'recall_at_k': None, 'ndcg_at_k': None}
    matches = {pid for pid, v in labels.items() if v['hard_state'] == 'known_match'}
    gains = [int(pid in matches) for pid in ids[:k]]
    dcg = sum(g / math.log2(i + 2) for i, g in enumerate(gains))
    ideal = sum(1 / math.log2(i + 2) for i in range(min(k, len(matches))))
    return {'precision_at_k': sum(gains) / k, 'recall_at_k': sum(gains) / len(matches),
            'ndcg_at_k': dcg / ideal}
