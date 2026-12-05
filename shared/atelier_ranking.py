"""Independent, deterministic Atelier scoring components; no I/O or product claims."""
from collections import Counter
import math
import re
import unicodedata

COMPONENTS = ('content', 'semantic', 'kg', 'behavior')
DEFAULT_WEIGHTS = dict(zip(COMPONENTS, (.40, .25, .20, .15)))


def weights(values=None):
    result = dict(DEFAULT_WEIGHTS if values is None else values)
    if set(result) != set(COMPONENTS) or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in result.values()):
        raise ValueError('Invalid Atelier weights')
    total = sum(result.values())
    if total <= 0:
        raise ValueError('At least one positive weight required')
    return {k: v / total for k, v in result.items()}


def unit(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('Score must be finite')
    return max(0., min(1., float(value)))


def tokens(text):
    return re.findall(r'\w+', unicodedata.normalize('NFC', text).casefold())


def content_scores(candidates, query):
    """TF-IDF cosine on actual catalog text, not inferred/verified attributes."""
    documents = [Counter(tokens(p['text'])) for p in candidates]
    q = Counter(tokens(query))
    if not q or not documents:
        return {}
    df = Counter(t for d in documents for t in d)
    idf = {t: math.log((1 + len(documents)) / (1 + df[t])) + 1 for t in set(df) | set(q)}
    vector = lambda d: {t: (1 + math.log(n)) * idf[t] for t, n in d.items()}
    qv = vector(q)
    qnorm = math.sqrt(sum(v * v for v in qv.values()))
    result = {}
    for product, d in zip(candidates, documents):
        dv = vector(d)
        norm = math.sqrt(sum(v * v for v in dv.values()))
        result[product['id']] = unit(sum(qv[t] * dv.get(t, 0.) for t in qv) / (qnorm * norm)) if norm else None
    return result


def deduplicate_evidence(evidence):
    """One history anchor per product. Purchases supersede wishlist; quantity can't inflate."""
    history, explicit = {}, {}
    for e in evidence:
        if e['source'] == 'brief':
            explicit[e['key']] = e
        elif 'product_id' in e:
            old = history.get(e['product_id'])
            priority = lambda row: (row['source'] == 'delivered_paid', row['key'])
            if old is None or priority(e) > priority(old):
                history[e['product_id']] = e
    return list(explicit.values()) + [history[k] for k in sorted(history)]


def behavioral_score(candidate, evidence, suppressed=(), consumed=()):
    """Weighted matching preferences; exclude source/dimension tokens used by KG."""
    consumed, suppressed = set(consumed), set(suppressed)
    numerator = denominator = 0.
    used = []
    for e in deduplicate_evidence(evidence):
        source_weight = {'brief': 3., 'delivered_paid': 2., 'wishlist': 1.}[e['source']]
        for dimension, value in e['preferences'].items():
            token = e['key'] + ':' + dimension
            if dimension in suppressed or token in consumed or dimension not in candidate['attributes']:
                continue
            denominator += source_weight
            match = candidate['attributes'][dimension] == value
            numerator += source_weight * int(match)
            used.append({'evidence_key': e['key'], 'source': e['source'], 'dimension': dimension,
                         'value': value, 'matched': match, 'token': token})
    return (unit(numerator / denominator) if denominator else None), used


def kg_score(paths, anchor_count):
    """Popularity-corrected structural affinity with bounded saturation."""
    unique = {(p['evidence_key'], p['dimension'], str(p['value'])): p for p in paths}
    mass = sum(1 / math.log2(2 + max(1, p['degree'])) for p in unique.values())
    return unit(1 - math.exp(-mass / max(1, anchor_count)))


def fuse(scores, configured=None, enabled=COMPONENTS):
    configured = weights(configured)
    active = {k: configured[k] for k in COMPONENTS if k in enabled and scores.get(k) is not None and configured[k] > 0}
    denominator = sum(active.values())
    effective = {k: active.get(k, 0.) / denominator if denominator else 0. for k in COMPONENTS}
    total = sum(unit(scores[k]) * effective[k] for k in active)
    return {'score': total if denominator else None, 'effective_weights': effective,
            'components': {k: {'score': unit(scores[k]) if scores.get(k) is not None and k in enabled else None,
                               'weight': effective[k], 'contribution': unit(scores[k]) * effective[k] if k in active else None}
                           for k in COMPONENTS}}
