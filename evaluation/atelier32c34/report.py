"""Reproduce with frozen files only: python -B -m evaluation.atelier32c34.report.

No clients, captures, deployment, weight search or human-signoff bypass. The C1
human scorer and protocol remain untouched. This is a separate reference study.
"""
import argparse
from collections import Counter
import csv
import hashlib
from html import escape
import json
import math
from pathlib import Path
import platform
import random
import time

from evaluation.atelier32c1.dataset import digest, load, save, verify_bundle, write_csv
from evaluation.atelier32c1.runner import replay
from evaluation.atelier32c2.audit import verify_run
from evaluation.atelier32c2.core import replay_signal
from shared.atelier_ranking import behavioral_score
from .reference import VERSION, judge, query_reference, ranking_metrics

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / 'evaluation/atelier32c1/data/benchmark-v1'
CAPTURE = ROOT / 'evaluation/atelier32c2/runs/capture-verified-20261201'
REPLAY = ROOT / 'evaluation/atelier32c2/runs/replay-verified-20261201'
FULL = 'content+semantic+kg+behavior'
ERRORS = {'scoring_unavailable', 'retrieval_error', 'timeout'}
METRICS = ('precision_at_k', 'recall_at_k', 'ndcg_at_k')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_jsonl(path):
    with Path(path).open(encoding='utf-8') as stream:
        return [json.loads(line) for line in stream]


def jsonl(path, rows):
    with Path(path).open('x', encoding='utf-8', newline='\n') as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n')


def table(path, rows):
    if not rows:
        raise ValueError('Empty export')
    write_csv(path, list(rows[0]), rows)


def protected_hashes():
    paths = []
    for folder in ['evaluation/atelier32c1', 'evaluation/atelier32c2']:
        paths.extend(p for p in (ROOT / folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts)
    paths += [ROOT / 'shared/atelier_ranking.py']
    paths += [ROOT / 'docs' / ('ATELIER_PHASE32' + suffix + '.md') for suffix in ['B', 'C1', 'C2']]
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in sorted(paths)}


def verified_inputs():
    benchmark = verify_bundle(BUNDLE)
    capture = verify_run(CAPTURE)
    audit = load(REPLAY / 'audit-manifest.json')
    if audit['dataset_id'] != benchmark['dataset_id'] or audit['capture_manifest_sha256'] != sha(CAPTURE / 'capture-manifest.json'):
        raise ValueError('Verified replay is not bound to this capture/dataset')
    for name, expected in audit['files'].items():
        if Path(name).name != name or sha(REPLAY / name) != expected:
            raise ValueError('Verified replay artifact changed: ' + name)
    with (REPLAY / 'pool-review.DRAFT.csv').open(encoding='utf-8', newline='') as stream:
        pool = list(csv.DictReader(stream))
    if len(pool) != 1308 or any(r['relevance'] or r['reviewer_id'] for r in pool):
        raise ValueError('Expected 1308 untouched unjudged pooled rows')
    return benchmark, capture, audit


def validate_predictions(rows, scenarios, variants, catalog):
    expected = {(s['scenario_id'], v['variant_id']) for s in scenarios for v in variants}
    by_s = {s['scenario_id']: s for s in scenarios}
    by_v = {v['variant_id']: v for v in variants}
    products = {p['id'] for p in catalog}
    seen, scopes = set(), set()
    for row in rows:
        key = row['scenario_id'], row['variant_id']
        if key not in expected or key in seen:
            raise ValueError('Duplicate or unregistered prediction')
        seen.add(key)
        s, v = by_s[key[0]], by_v[key[1]]
        if any(row[f] != s[f] for f in ('dataset_id', 'context_sha256', 'split')):
            raise ValueError('Prediction context/split differs')
        if row['components'] != v['components'] or row['configured_weights'] != v['weights']:
            raise ValueError('Prediction configuration differs')
        ids = row['product_ids']
        if len(ids) > 5 or len(ids) != len(set(ids)) or any(type(pid) is not int or pid not in products for pid in ids):
            raise ValueError('Invalid returned product IDs')
        if row['fault'] != 'none' or row['fault_is_simulated'] or row['constraints_relaxed']:
            raise ValueError('Main study must preserve constraints without faults')
        if row['status'] not in ERRORS | {'ok', 'no_eligible_candidates'} or bool(ids) != (row['status'] == 'ok'):
            raise ValueError('Prediction status/result contradiction')
        if len(row['scores']) != len(ids) or any(not math.isfinite(x) or not 0 <= x <= 1 for x in row['scores']):
            raise ValueError('Invalid ranking scores')
        latency = row['latency_seconds']
        if not math.isfinite(latency) or latency < 0:
            raise ValueError('Invalid offline latency')
        scopes.add(row['latency_scope'])
    if seen != expected or len(scopes) != 1:
        raise ValueError('Missing predictions or mixed timing scopes')


def metric_row(prediction, scenario, labels, k):
    ref = query_reference(labels)
    ids = prediction['product_ids'][:k]
    counts = Counter(labels[pid]['hard_state'] for pid in ids)
    noanswer = ref['reference_state'] != 'known_match'
    return {'scenario_id': scenario['scenario_id'], 'split': scenario['split'],
            'category_id': scenario['category_id'], 'family_id': scenario['family_id'],
            'evidence_origin': scenario['evidence_origin'], 'variant_id': prediction['variant_id'], 'k': k,
            'reference_state': ref['reference_state'], 'known_match_catalog_count': ref['known_match_count'],
            'ranking_supported': ref['ranking_supported'],
            'subjective_request': bool(next(iter(labels.values()))['subjective_requested_fields']),
            'human_relevance': None, **ranking_metrics(ids, labels, k),
            'returned': len(ids), 'product_ids': ids, 'status': prediction['status'],
            'known_violations': counts['mismatch'], 'unverified_violations': counts['insufficient_evidence'],
            'scoring_error': prediction['status'] in ERRORS,
            'reference_no_answer': noanswer,
            'correct_reference_abstention': noanswer and not ids and prediction['status'] == 'no_eligible_candidates',
            'unexpected_result': noanswer and bool(ids),
            'answerable_empty': ref['ranking_supported'] and not ids,
            'degraded': prediction['degraded'], 'component_status': prediction['component_status']}


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def ratio(a, b):
    return a / b if b else None


def aggregate(rows, labels_by_s, catalog):
    count = len(rows)
    returned = sum(r['returned'] for r in rows)
    supported = [r for r in rows if r['ranking_supported']]
    noanswer = [r for r in rows if r['reference_no_answer']]
    ids = {pid for r in rows for pid in r['product_ids']}
    eligible = {pid for sid in {r['scenario_id'] for r in rows} for pid, label in labels_by_s[sid].items()
                if label['hard_state'] == 'known_match'}
    sellable = {p['id'] for p in catalog if p['is_visible'] and p['stock'] > 0}
    return {'queries': count, 'ranking_supported_queries': len(supported),
            'ranking_excluded_queries': count - len(supported), 'returned_items': returned,
            **{m: mean(r[m] for r in supported) for m in METRICS},
            'query_coverage': ratio(sum(bool(r['returned']) for r in rows), count),
            'answerable_query_coverage': ratio(sum(bool(r['returned']) for r in supported), len(supported)),
            'answerable_empty_count': sum(r['answerable_empty'] for r in rows),
            'no_answer_queries': len(noanswer),
            'correct_reference_abstention_count': sum(r['correct_reference_abstention'] for r in noanswer),
            'correct_reference_abstention_rate': ratio(sum(r['correct_reference_abstention'] for r in noanswer), len(noanswer)),
            'unexpected_result_count': sum(r['unexpected_result'] for r in noanswer),
            'scoring_error_count': sum(r['scoring_error'] for r in rows),
            'known_violations': sum(r['known_violations'] for r in rows),
            'unverified_violations': sum(r['unverified_violations'] for r in rows),
            'constraint_violation_rate': ratio(sum(r['known_violations'] + r['unverified_violations'] for r in rows), returned),
            'degraded_count': sum(r['degraded'] for r in rows),
            'catalog_unique_returned': len(ids), 'catalog_denominator': len(catalog),
            'sellable_denominator': len(sellable), 'eligible_union_denominator': len(eligible),
            'catalog_coverage_all': ratio(len(ids), len(catalog)),
            'catalog_coverage_sellable': ratio(len(ids & sellable), len(sellable)),
            'catalog_coverage_eligible_union': ratio(len(ids & eligible), len(eligible)),
            'component_status_counts': {c: dict(Counter(r['component_status'][c] for r in rows))
                                        for c in ('content', 'semantic', 'kg', 'behavior')}}


def compare(rows, scenarios, labels, catalog, variants):
    output = []
    for split in ('all', 'calibration', 'final'):
        selected = [s for s in scenarios if split == 'all' or s['split'] == split]
        groups = [('all', 'all', {s['scenario_id'] for s in selected})]
        for field in ('category_id', 'evidence_origin', 'family_id'):
            groups += [(field, str(value), {s['scenario_id'] for s in selected if s[field] == value})
                       for value in sorted({s[field] for s in selected})]
        groups += [('tag', tag, {s['scenario_id'] for s in selected if tag in s['tags']})
                   for tag in sorted({t for s in selected for t in s['tags']})]
        for state in ('known_match', 'known_no_match', 'insufficient_evidence'):
            ids = {s['scenario_id'] for s in selected if query_reference(labels[s['scenario_id']])['reference_state'] == state}
            if ids:
                groups.append(('reference_state', state, ids))
        for dimension, group, ids in groups:
            for v in variants:
                for k in (1, 3, 5):
                    batch = [r for r in rows if r['scenario_id'] in ids and r['variant_id'] == v['variant_id'] and r['k'] == k]
                    output.append({'split': split, 'group_dimension': dimension, 'group': group,
                                   'variant_id': v['variant_id'], 'k': k, **aggregate(batch, labels, catalog)})
    return output


def paired_ablation(predictions, scenarios, labels):
    by_key = {(r['scenario_id'], r['variant_id']): r for r in predictions}
    triples = sorted({r['variant_id'] for r in predictions if len(r['components']) == 3})
    rows = []
    for s in scenarios:
        full = by_key[s['scenario_id'], FULL]
        for v in triples:
            other = by_key[s['scenario_id'], v]
            a, b = full['product_ids'], other['product_ids']
            fm, om = ranking_metrics(a, labels[s['scenario_id']], 5), ranking_metrics(b, labels[s['scenario_id']], 5)
            rows.append({'scenario_id': s['scenario_id'], 'split': s['split'], 'category_id': s['category_id'],
                         'ablation': v, 'full_ids': a, 'ablated_ids': b,
                         'ordered_ranking_changed': a != b, 'top5_membership_changed': set(a) != set(b),
                         'top5_jaccard': ratio(len(set(a) & set(b)), len(set(a) | set(b))),
                         **{'delta_full_minus_ablation_' + m: fm[m] - om[m] if fm[m] is not None else None for m in METRICS},
                         'interpretation': 'joint KG removal and Behavior reallocation' if 'kg' not in v.split('+') else 'component removal'})
    return rows


def allocation_audit(scenarios, catalog):
    by_s = {s['scenario_id']: s for s in scenarios}
    by_p = {p['id']: p for p in catalog}
    result = []
    weights = {'brief': 3, 'delivered_paid': 2, 'wishlist': 1}
    for row in read_jsonl(REPLAY / 'allocation-ablation.jsonl'):
        s = by_s[row['scenario_id']]
        suppressed = set(s['intent']['form']) & {'category', 'material', 'gemstone'}
        if s['intent']['stone_policy'] == 'without_stones':
            suppressed.add('gemstone')
        without = {a['product_id']: a for a in row['without_kg']}
        for a in row['full']:
            b = without[a['product_id']]
            kg, behavior, before = map(set, (a['kg_consumed_tokens'], a['behavior_used_tokens'], b['behavior_used_tokens']))
            if kg & behavior or before != set(a['behavior_available_tokens_without_kg']):
                raise ValueError('Invalid allocation or missing token restoration')
            after_score, after_use = behavioral_score(by_p[a['product_id']], s['evidence'], suppressed, kg)
            before_score, before_use = behavioral_score(by_p[a['product_id']], s['evidence'], suppressed, ())
            if after_score != a['behavior_score_after_kg'] or before_score != b['behavior_score_after_kg']:
                raise ValueError('Behavior denominator recomputation differs')
            numerator = lambda usage: sum(weights[e['source']] * int(e['matched']) for e in usage)
            denominator = lambda usage: sum(weights[e['source']] for e in usage)
            result.append({'scenario_id': s['scenario_id'], 'split': s['split'], 'product_id': a['product_id'],
                           'kg_tokens': len(kg), 'behavior_tokens_after': len(behavior),
                           'restored_tokens': len(before - behavior), 'overlap': len(kg & behavior),
                           'numerator_after_kg': numerator(after_use), 'denominator_after_kg': denominator(after_use),
                           'numerator_without_kg': numerator(before_use), 'denominator_without_kg': denominator(before_use),
                           'behavior_after_kg': after_score, 'behavior_without_kg': before_score,
                           'effective_weights_full': a['effective_weights'], 'effective_weights_without_kg': b['effective_weights']})
    return result


def fault_study(scenarios, catalog, signals, variant, labels, faults):
    rows = []
    for s in scenarios:
        for fault in faults:
            if fault == 'none':
                continue
            p = replay(s, catalog, variant, signals[s['scenario_id']], fault)
            r = metric_row(p, s, labels[s['scenario_id']], 5)
            for a in p['allocation']:
                if set(a['kg_consumed_tokens']) & set(a['behavior_used_tokens']):
                    raise ValueError('Fault double counting')
                if fault in ('kg_timeout', 'kg_stale', 'both_unavailable') and set(a['behavior_used_tokens']) != set(a['behavior_available_tokens_without_kg']):
                    raise ValueError('Fault did not restore Behavior')
            missing = {c: sum(a['component_scores'][c] is None for a in p['allocation']) for c in ('semantic', 'kg')}
            rows.append({**r, 'fault': fault, 'fault_is_simulated': True,
                         'semantic_missing_candidates': missing['semantic'], 'kg_missing_candidates': missing['kg'],
                         'eligible_count': p['eligible_count'],
                         'simulated_partial_semantic': fault == 'partial_semantic_coverage',
                         'allocation_sha256': digest(p['allocation']),
                         'latency_scope': 'offline simulated fault; no real network or recovery measurement'})
    return rows


def personalization_study(scenarios, catalog, signals, variant, predictions):
    full = {r['scenario_id']: r for r in predictions if r['variant_id'] == FULL}
    rows = []
    for s in scenarios:
        if not s['evidence']:
            continue
        # Semantic depends on the unchanged controlled query, not the profile.
        # KG is discarded; it cannot be reused for a different history context.
        counterfactual = {**s, 'evidence': [], 'profile_id': None, 'evidence_origin': 'simulated_empty_profile'}
        counterfactual['context_sha256'] = digest({'parent_context': s['context_sha256'], 'diagnostic': 'remove_history_and_explicit_preferences'})
        signal = {**signals[s['scenario_id']], 'context_sha256': counterfactual['context_sha256'],
                  'kg': {}, 'status': {**signals[s['scenario_id']]['status'], 'kg': 'no_evidence'}}
        p = replay(counterfactual, catalog, variant, signal)
        a, b = full[s['scenario_id']]['product_ids'], p['product_ids']
        rows.append({'scenario_id': s['scenario_id'], 'split': s['split'], 'category_id': s['category_id'],
                     'profile_id': s['profile_id'], 'evidence_origin': s['evidence_origin'],
                     'diagnostic': 'offline removal of all history/explicit preferences; same intent and semantic query',
                     'parent_context_sha256': s['context_sha256'], 'counterfactual_context_sha256': counterfactual['context_sha256'],
                     'full_ids': a, 'no_history_ids': b, 'ordered_ranking_changed': a != b,
                     'top5_membership_changed': set(a) != set(b),
                     'top5_jaccard': ratio(len(set(a) & set(b)), len(set(a) | set(b))),
                     'personalization_quality_or_lift': None})
    return rows


def quantile(values, q):
    return sorted(values)[max(0, math.ceil(len(values) * q) - 1)]


def timing_study(output, scenarios, catalog, signals, variants, repeats=5, warmups=2):
    rows = []
    rng = random.Random(3201)
    jobs = [(s, v) for s in scenarios for v in variants]
    # Every scenario/variant gets two warmups and five measured runs.
    for repeat in range(-warmups, repeats):
        order = jobs[:]
        rng.shuffle(order)
        for s, v in order:
            p = replay(s, catalog, v, signals[s['scenario_id']])
            if repeat >= 0:
                rows.append({'scenario_id': s['scenario_id'], 'split': s['split'], 'variant_id': v['variant_id'],
                             'repeat': repeat + 1, 'status': p['status'], 'latency_seconds': p['latency_seconds'],
                             'latency_scope': p['latency_scope']})
        print('offline timing pass', repeat + warmups + 1, '/', repeats + warmups, flush=True)
    table(output / 'offline-latency.csv', rows)
    summary = []
    for split in ('all', 'calibration', 'final'):
        for v in variants:
            for repeat in list(range(1, repeats + 1)) + ['all']:
                group = [r['latency_seconds'] for r in rows if r['variant_id'] == v['variant_id']
                         and (split == 'all' or r['split'] == split) and (repeat == 'all' or r['repeat'] == repeat)]
                summary.append({'split': split, 'variant_id': v['variant_id'], 'repeat': repeat,
                                'measurements': len(group), 'p50_seconds': quantile(group, .5),
                                'p95_seconds': quantile(group, .95), 'serving_latency': None})
    table(output / 'offline-latency-summary.csv', summary)
    return summary


def svg_bars(path, title, labels, series, maximum=1):
    """Standalone vector chart: explicit scales, text, legend, no dependencies."""
    width, left, right, rowh = 1280, 425, 70, 40
    height = 145 + rowh * len(labels)
    plot = width - left - right
    palette = ['#235789', '#b45f06', '#537a5a']
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
             '<rect width="100%" height="100%" fill="white"/>',
             '<style>text{font-family:Arial,sans-serif;font-size:13px;fill:#17202a}</style>',
             f'<text x="20" y="28" style="font-size:19px">{escape(title)}</text>']
    for j, (name, _) in enumerate(series):
        parts += [f'<rect x="{20+j*380}" y="45" width="12" height="12" fill="{palette[j]}"/>',
                  f'<text x="{38+j*380}" y="56">{escape(name)}</text>']
    for i in range(6):
        x = left + plot * i / 5
        parts += [f'<line x1="{x}" y1="85" x2="{x}" y2="{height-35}" stroke="#ddd"/>',
                  f'<text x="{x-12}" y="{height-14}">{maximum*i/5:.2f}</text>']
    for i, label in enumerate(labels):
        y = 96 + i * rowh
        parts.append(f'<text x="{left-12}" y="{y+8}" text-anchor="end">{escape(str(label))}</text>')
        for j, (_, values) in enumerate(series):
            value = values[i]
            if value is None:
                parts.append(f'<text x="{left+5}" y="{y+j*12}">N/A</text>')
                continue
            parts += [f'<rect x="{left}" y="{y-8+j*12}" width="{plot*value/maximum}" height="10" fill="{palette[j]}"/>',
                      f'<text x="{left+plot*value/maximum+4}" y="{y+j*12}">{value:.3f}</text>']
    parts.append('</svg>')
    path.write_text('\n'.join(parts), encoding='utf-8')


def charts(output, comparisons, ablations):
    final = [r for r in comparisons if r['split'] == 'final' and r['group_dimension'] == 'all' and r['k'] == 5]
    svg_bars(output / 'final-reference-metrics.svg', 'Final 60: rule-based hard compatibility; no human relevance labels',
             [r['variant_id'] for r in final], [('Precision@5', [r['precision_at_k'] for r in final]),
              ('NDCG@5 (binary; all matches tied)', [r['ndcg_at_k'] for r in final]),
              ('Recall@5 (full 500-product reference)', [r['recall_at_k'] for r in final])])
    svg_bars(output / 'final-coverage.svg', 'Final 60: query and catalog coverage (catalog denominator = 500)',
             [r['variant_id'] for r in final], [('Query coverage', [r['query_coverage'] for r in final]),
              ('Catalog coverage', [r['catalog_coverage_all'] for r in final])])
    categories = [r for r in comparisons if r['split'] == 'final' and r['group_dimension'] == 'category_id'
                  and r['variant_id'] == FULL and r['k'] == 5]
    names = {'1': 'Nhan / rings', '2': 'Day chuyen / necklaces', '3': 'Bong tai / earrings', '4': 'Vong tay / bracelets'}
    svg_bars(output / 'final-jewelry-types.svg', 'Full hybrid: four jewelry types, final 15 scenarios per type',
             [names[r['group']] for r in categories], [('Reference Precision@5', [r['precision_at_k'] for r in categories]),
              ('Reference Recall@5', [r['recall_at_k'] for r in categories]),
              ('Query coverage', [r['query_coverage'] for r in categories])])
    names = sorted({r['ablation'] for r in ablations})
    final_a = [r for r in ablations if r['split'] == 'final']
    svg_bars(output / 'final-ablation-ranking-changes.svg', 'Final paired ablation: change in ranking is not evidence of relevance gain',
             names, [('Ordered top5 changed / 60', [mean(r['ordered_ranking_changed'] for r in final_a if r['ablation'] == n) for n in names]),
                     ('Membership changed / 60', [mean(r['top5_membership_changed'] for r in final_a if r['ablation'] == n) for n in names])])


def run(output, measure_timing=True):
    started = time.perf_counter()
    before = protected_hashes()
    manifest, capture_manifest, audit_manifest = verified_inputs()
    output.mkdir(parents=True, exist_ok=False)
    archive = output / 'evaluator-source'
    archive.mkdir()
    for source in sorted(Path(__file__).parent.glob('*.py')):
        (archive / source.name).write_bytes(source.read_bytes())
    scenarios, catalog, protocol = [load(BUNDLE / name) for name in ('scenarios.json', 'catalog.json', 'protocol.json')]
    variants = protocol['variants']
    # Save the separate analysis policy before generating labels or inspecting scores.
    policy = {'version': VERSION, 'original_human_protocol_unchanged': True,
              'label_inputs': ['catalog facts', 'normalized intent constraints', 'reviews-enabled flag'],
              'forbidden_label_inputs': ['ranking scores', 'rank', 'capture paths', 'history affinity', 'pool membership'],
              'reference_target': 'binary hard compatibility, not human or subjective relevance',
              'gain': '1 known_match; 0 mismatch; null insufficient_evidence',
              'metric_gate': 'all 500 hard labels decidable and at least one known match',
              'subjective_axis': 'unjudged for all products; never a negative fact',
              'calibration': {'queries': 40, 'weights_tuned': False,
                              'reason': 'reference only expresses hard filtering; no within-eligible relevance discrimination'},
              'final': {'queries': 60, 'selection_or_tuning': False},
              'primary_human_metric': None, 'rule_based_reference_metrics_only': True,
              'human_judgments': 0, 'serving_weights_changed': False,
              'timing': {'warmups_per_scenario_variant': 2, 'measured_repeats': 5, 'seed': 3201,
                         'scope': 'offline filter+score+fusion; excludes DB/network/model/index'}}
    save(output / 'reference-policy.json', policy)
    labels, references = {}, []
    label_rows = []
    for s in scenarios:
        sid = s['scenario_id']
        labels[sid] = {p['id']: judge(p, s['intent'], manifest['reviews_enabled']) for p in catalog}
        references.append({'scenario_id': sid, 'split': s['split'], 'category_id': s['category_id'],
                           'subjective_requested_fields': next(iter(labels[sid].values()))['subjective_requested_fields'],
                           **query_reference(labels[sid])})
        label_rows.extend({'scenario_id': sid, 'split': s['split'], 'product_id': pid, **label} for pid, label in labels[sid].items())
    jsonl(output / 'reference-labels.jsonl', label_rows)
    table(output / 'reference-labels.csv', label_rows)
    save(output / 'query-reference.json', references)
    table(output / 'query-reference.csv', references)
    captures = load(CAPTURE / 'captures.json')
    signals = {r['scenario_id']: replay_signal(r) for r in captures}
    source_rows = [{'scenario_id': r['scenario_id'], 'split': r['split'],
                    'cold_start': r['cold_start'], 'has_observed_history': r['has_observed_history'],
                    'evidence_origin': r['evidence_origin'], 'eligible_candidates': len(r['candidate_ids']),
                    'semantic_status': r['status']['semantic'], 'kg_status': r['status']['kg'],
                    'semantic_scored_candidates': len(r['semantic']), 'kg_scored_candidates': len(r['kg']),
                    'kg_valid_zero_candidates': sum(v['score'] == 0 for v in r['kg'].values()),
                    'errors': r['errors'], 'timing_scope': 'historical C2 capture process, not serving request',
                    'source_timings_seconds': r['timings']} for r in captures]
    table(output / 'frozen-source-evidence.csv', source_rows)
    predictions = read_jsonl(REPLAY / 'replay-predictions.jsonl')
    validate_predictions(predictions, scenarios, variants, catalog)
    by_key = {(r['scenario_id'], r['variant_id']): r for r in predictions}
    # Confirm current pure functions reproduce every archived ID, score, allocation.
    for s in scenarios:
        for v in variants:
            p = replay(s, catalog, v, signals[s['scenario_id']])
            old = by_key[s['scenario_id'], v['variant_id']]
            if any(p[f] != old[f] for f in ('product_ids', 'scores', 'component_status', 'status', 'eligible_count')) or digest(p['allocation']) != old['allocation_sha256']:
                raise ValueError('Frozen replay not reproducible with current pure code')
    print('verified 1500 frozen predictions and 50000 ranking-blind references', flush=True)
    by_s = {s['scenario_id']: s for s in scenarios}
    rows = [metric_row(p, by_s[p['scenario_id']], labels[p['scenario_id']], k) for p in predictions for k in protocol['k']]
    jsonl(output / 'per-query-metrics.jsonl', rows)
    table(output / 'per-query-metrics.csv', rows)
    comparisons = compare(rows, scenarios, labels, catalog, variants)
    save(output / 'comparison.json', comparisons)
    table(output / 'comparison.csv', comparisons)
    allocations = allocation_audit(scenarios, catalog)
    jsonl(output / 'allocation-diagnostics.jsonl', allocations)
    table(output / 'allocation-diagnostics.csv', allocations)
    ablations = paired_ablation(predictions, scenarios, labels)
    table(output / 'paired-ablation.csv', ablations)
    faults = fault_study(scenarios, catalog, signals, variants[-1], labels, protocol['fault_matrix'])
    jsonl(output / 'simulated-fallback.jsonl', faults)
    table(output / 'simulated-fallback.csv', faults)
    personalization = personalization_study(scenarios, catalog, signals, variants[-1], predictions)
    table(output / 'personalization-diagnostic.csv', personalization)
    latency = timing_study(output, scenarios, catalog, signals, variants) if measure_timing else []
    charts(output, comparisons, ablations)
    main5 = [r for r in comparisons if r['group_dimension'] == 'all' and r['k'] == 5]
    summary = {'reference_version': VERSION, 'dataset_id': manifest['dataset_id'],
               'scenarios': len(scenarios), 'catalog_products': len(catalog), 'reference_labels': len(label_rows),
               'label_state_counts': dict(Counter(r['hard_state'] for r in label_rows)),
               'query_reference_counts': dict(Counter(r['reference_state'] for r in references)),
               'split_counts': dict(Counter(s['split'] for s in scenarios)),
               'variants': len(variants), 'predictions_reproduced': len(predictions),
               'rule_based_reference_metrics': True, 'human_relevance_evaluated': False,
               'human_judgments': 0, 'weights_tuned': False, 'serving_weights_changed': False,
               'calibration_decision': policy['calibration'],
               'main_comparison_at_5': main5,
               'frozen_source_status_counts': {c: dict(Counter(r[c + '_status'] for r in source_rows)) for c in ('semantic', 'kg')},
               'fallback': {'simulated': True, 'queries': len(faults),
                            'known_violations': sum(r['known_violations'] for r in faults),
                            'unverified_violations': sum(r['unverified_violations'] for r in faults),
                            'scoring_errors': sum(r['scoring_error'] for r in faults)},
               'allocation': {'candidate_rows': len(allocations), 'overlap': sum(r['overlap'] for r in allocations),
                              'candidate_token_uses_restored': sum(r['restored_tokens'] for r in allocations),
                              'behavior_null_after_kg_with_nonnull_before': sum(r['behavior_after_kg'] is None and r['behavior_without_kg'] is not None for r in allocations)},
               'personalization': {'paired_scenarios': len(personalization),
                                   'ordered_ranking_changed': sum(r['ordered_ranking_changed'] for r in personalization),
                                   'membership_changed': sum(r['top5_membership_changed'] for r in personalization),
                                   'quality_or_lift': None},
               'latency_measured_repeats': 5 if measure_timing else 0,
               'latency_scope': policy['timing']['scope'], 'serving_latency': None,
               'limits': ['4 observed evidence profiles, not independent population samples',
                          '100 simulated intents; 0 human labels',
                          'missing verified style/audience/structure/stone-free attributes',
                          'C1 did not freeze index identity; C2 identity cannot prove C1-time index equality',
                          'index payload includes old/encoding-damaged text; similarity does not prove facts',
                          'binary reference cannot discriminate order among known matches',
                          'no catalog human Recall or subjective NDCG; no population significance or purchase lift'],
               'preserved_pool_rows': 1308, 'elapsed_offline_study_seconds': time.perf_counter() - started}
    save(output / 'summary.json', summary)
    after = protected_hashes()
    if before != after:
        raise ValueError('Protected evaluation inputs or ranking source changed')
    save(output / 'preservation.json', {'unchanged': True, 'before': before, 'after': after})
    save(output / 'run-manifest.json', {'dataset_id': manifest['dataset_id'], 'python': platform.python_version(),
         'platform': platform.platform(), 'benchmark_manifest_sha256': sha(BUNDLE / 'manifest.json'),
         'capture_manifest_sha256': sha(CAPTURE / 'capture-manifest.json'),
         'replay_audit_manifest_sha256': sha(REPLAY / 'audit-manifest.json'),
         'reference_policy_sha256': sha(output / 'reference-policy.json'),
         'code_sha256': {p.relative_to(ROOT).as_posix(): sha(p) for p in sorted(Path(__file__).parent.glob('*.py'))},
         'files': {p.relative_to(output).as_posix(): sha(p) for p in sorted(output.rglob('*')) if p.is_file()}})
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    summary = run(args.output)
    print(json.dumps({k: summary[k] for k in ('scenarios', 'reference_labels', 'predictions_reproduced', 'query_reference_counts', 'allocation')}))


if __name__ == '__main__':
    main()
