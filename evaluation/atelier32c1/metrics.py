"""Strict human-approval gate and independent quality/operational metrics.

No serving modules imported. Labels are never inferred from ranking, behavior,
catalog eligibility hints, missing judgments, or an AI-generated relevance score.
"""
import argparse
from collections import Counter
import csv
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path

from .dataset import COMPONENTS, digest, eligibility, load, save, verify_bundle


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.utcoffset() is None:
            raise ValueError()
    except (TypeError, ValueError):
        raise ValueError('Timezone-aware human approval timestamp required') from None


def ranking_metrics(ids, grades, k):
    if type(k) is not int or k < 1 or len(ids) != len(set(ids)):
        raise ValueError('Positive K and unique predictions required')
    if any(type(v) is not int or not 0 <= v <= 3 for v in grades.values()) or set(ids) - set(grades):
        raise ValueError('Exhaustive integer relevance 0..3 required')
    relevant = {pid for pid, grade in grades.items() if grade >= 2}
    if not relevant:
        return {'precision_at_k': None, 'recall_at_k': None, 'ndcg_at_k': None}
    selected = ids[:k]
    hits = len(set(selected) & relevant)
    dcg = sum((2 ** grades[pid] - 1) / math.log2(i + 2) for i, pid in enumerate(selected))
    ideal = sorted(grades.values(), reverse=True)[:k]
    idcg = sum((2 ** grade - 1) / math.log2(i + 2) for i, grade in enumerate(ideal))
    return {'precision_at_k': hits / k, 'recall_at_k': hits / len(relevant), 'ndcg_at_k': dcg / idcg}


def approved_labels(bundle, queries_path, relevance_path, signoff_path, split):
    manifest = verify_bundle(bundle)
    signoff = load(signoff_path)
    if signoff.get('origin') != 'human_review' or signoff.get('dataset_id') != manifest['dataset_id'] or signoff.get('split') != split:
        raise ValueError('Human signoff for this dataset/split required')
    reviewers = set(signoff.get('reviewers', []))
    if not reviewers or signoff.get('approved_by') not in reviewers:
        raise ValueError('Human reviewer registry/signoff required')
    timestamp(signoff.get('approved_at_utc', ''))
    if signoff.get('query_review_sha256') != file_hash(queries_path) or signoff.get('relevance_sha256') != file_hash(relevance_path):
        raise ValueError('Human signoff hashes differ from annotation files')
    scenarios = {s['scenario_id']: s for s in load(Path(bundle) / 'scenarios.json') if s['split'] == split}
    catalog = {p['id']: p for p in load(Path(bundle) / 'catalog.json')}

    def check(row):
        if row['dataset_id'] != manifest['dataset_id'] or row['status'] != 'human_approved':
            raise ValueError('Human-approved exhaustive judgments required; drafts cannot be scored')
        for role, date in [('reviewer_id', 'reviewed_at_utc'), ('adjudicator_id', 'adjudicated_at_utc')]:
            if row[role] not in reviewers:
                raise ValueError('Unknown human reviewer/adjudicator')
            timestamp(row[date])
        if row['reviewer_id'] == row['adjudicator_id'] or not row['rationale'].strip() or not row['evidence_refs'].strip():
            raise ValueError('Independent second human approval, rationale and evidence required')

    query_rows, judgments = {}, {sid: {} for sid in scenarios}
    all_sids = {s['scenario_id'] for s in load(Path(bundle) / 'scenarios.json')}
    seen_queries, seen_judgments = set(), set()
    with Path(queries_path).open(encoding='utf-8', newline='') as handle:
        for row in csv.DictReader(handle):
            sid = row['scenario_id']
            if sid not in all_sids or sid in seen_queries:
                raise ValueError('Unknown/duplicate query annotation')
            seen_queries.add(sid)
            if sid not in scenarios:
                continue
            check(row)
            if row['split'] != split or row['answerability'] not in ('answerable', 'no_catalog_match', 'insufficient_evidence'):
                raise ValueError('Human answerability and fixed split required')
            query_rows[sid] = row
    with Path(relevance_path).open(encoding='utf-8', newline='') as handle:
        for row in csv.DictReader(handle):
            sid, pid = row['scenario_id'], int(row['product_id'])
            if sid not in all_sids or pid not in catalog or (sid, pid) in seen_judgments:
                raise ValueError('Unknown/duplicate judgment identity')
            seen_judgments.add((sid, pid))
            if sid not in scenarios:
                continue
            check(row)
            if row['relevance'] not in ('0', '1', '2', '3'):
                raise ValueError('Human integer relevance 0..3 required')
            grade = int(row['relevance'])
            if grade > 0 and eligibility(catalog[pid], scenarios[sid]) == 'known_mismatch':
                raise ValueError('Positive gain contradicts a known hard constraint')
            if grade >= 2 and eligibility(catalog[pid], scenarios[sid]) != 'eligible':
                raise ValueError('Positive judgment contradicts frozen verified constraints; review snapshot/version')
            judgments[sid][pid] = grade
    if set(query_rows) != set(scenarios) or any(set(g) != set(catalog) for g in judgments.values()):
        raise ValueError('Exhaustive catalog review and complete split required; missing is not irrelevant')
    for sid, grades in judgments.items():
        positive = any(g >= 2 for g in grades.values())
        if positive != (query_rows[sid]['answerability'] == 'answerable'):
            raise ValueError('Human answerability contradicts approved relevance')
    return scenarios, catalog, query_rows, judgments


def quantile(values, q):
    return sorted(values)[math.ceil(q * len(values)) - 1] if values else None


def evaluate(bundle, queries_path, relevance_path, signoff_path, predictions_path, split, k=5, lock_path=None):
    if k not in (1, 3, 5):
        raise ValueError('Protocol K must be 1, 3 or 5')
    scenarios, catalog, truth, grades = approved_labels(bundle, queries_path, relevance_path, signoff_path, split)
    manifest = load(Path(bundle) / 'manifest.json')
    expected_weights = None
    if split == 'final':
        if lock_path is None:
            raise ValueError('Final evaluation requires a calibration configuration lock')
        lock = load(lock_path)
        if lock.get('dataset_id') != manifest['dataset_id'] or lock.get('selection_split') != 'calibration' or lock.get('protocol_sha256') != file_hash(Path(bundle)/'protocol.json'):
            raise ValueError('Invalid final configuration lock')
        timestamp(lock.get('locked_at_utc', ''))
        if file_hash(lock['calibration_report_path']) != lock['calibration_report_sha256']:
            raise ValueError('Locked calibration report changed')
        expected_weights = lock['weights']
    predictions, latency_scopes, weights = {}, set(), {}
    with Path(predictions_path).open(encoding='utf-8') as handle:
        for line in handle:
            row = json.loads(line)
            sid, variant = row['scenario_id'], row['variant_id']
            if sid not in scenarios or row['split'] != split or row['dataset_id'] != manifest['dataset_id'] or row.get('context_sha256') != scenarios[sid]['context_sha256']:
                raise ValueError('Prediction dataset/context/split mismatch')
            key = (variant, sid)
            if key in predictions:
                raise ValueError('Duplicate prediction; separate repeats/faults into separate reports')
            ids = row['product_ids']
            if len(ids) > 5 or len(ids) != len(set(ids)) or any(type(pid) is not int or pid not in catalog for pid in ids):
                raise ValueError('Invalid prediction identities or result limit')
            latency = row['latency_seconds']
            if type(latency) not in (int, float) or not math.isfinite(latency) or latency < 0:
                raise ValueError('Measured finite nonnegative latency required')
            if not row.get('latency_scope'):
                raise ValueError('Latency scope required')
            latency_scopes.add(row['latency_scope'])
            if variant in weights and weights[variant] != row['configured_weights']:
                raise ValueError('Weights changed within a variant')
            weights[variant] = row['configured_weights']
            if expected_weights is not None and row['configured_weights'] != expected_weights:
                raise ValueError('Final weights differ from calibration lock')
            configured_variants = {v['variant_id']: v for v in load(Path(bundle)/'protocol.json')['variants']}
            if variant not in configured_variants or row['components'] != configured_variants[variant]['components']:
                raise ValueError('Unregistered component variant')
            if row.get('fault', 'none') != 'none':
                raise ValueError('Fault-injected predictions require a separate operational analysis')
            if row.get('status') not in ('ok','no_eligible_candidates','scoring_unavailable','retrieval_error','timeout'):
                raise ValueError('Explicit retrieval status required')
            for audit in row.get('allocation', []):
                if set(audit['kg_consumed_tokens']) & set(audit['behavior_used_tokens']):
                    raise ValueError('KG / Behavior evidence double counting')
            if row['status'] in ('retrieval_error', 'timeout') and ids:
                raise ValueError('Failed request must record an empty result')
            if ids and row['status'] != 'ok' or not ids and row['status'] == 'ok':
                raise ValueError('Result/status contradiction')
            predictions[key] = row
    if not predictions or len(latency_scopes) != 1:
        raise ValueError('Predictions required with one comparable latency scope')
    reports = {}
    for variant in weights:
        if {sid for name, sid in predictions if name == variant} != set(scenarios):
            raise ValueError('Incomplete prediction coverage; keep failed/empty queries')
        rows, returned, eligible_union = [], set(), set()
        for sid, scenario in scenarios.items():
            prediction = predictions[(variant, sid)]
            ids = prediction['product_ids'][:k]
            returned.update(ids)
            eligible_union.update(p['id'] for p in catalog.values() if eligibility(p, scenario) == 'eligible')
            states = Counter(eligibility(catalog[pid], scenario) for pid in ids)
            answerable = truth[sid]['answerability'] == 'answerable'
            error = prediction['status'] in ('retrieval_error', 'timeout', 'scoring_unavailable')
            metrics = ranking_metrics(ids, grades[sid], k) if answerable else dict.fromkeys(('precision_at_k','recall_at_k','ndcg_at_k'))
            rows.append({'scenario_id': sid, 'category_id': scenario['category_id'], 'tags': scenario['tags'], **metrics,
                         'answerability': truth[sid]['answerability'], 'returned': len(ids),
                         'known_violations': states['known_mismatch'], 'unverified_violations': states['unverified_constraint'],
                         'latency_seconds': prediction['latency_seconds'], 'degraded': bool(prediction['degraded']),
                         'retrieval_error': error, 'answerable_empty_retrieval': answerable and not ids,
                         'correct_abstention': not answerable and not ids and not error,
                         'unexpected_result': not answerable and bool(ids)})

        def aggregate(group):
            positive = [r for r in group if r['answerability'] == 'answerable']
            noanswer = [r for r in group if r['answerability'] != 'answerable']
            item_count = sum(r['returned'] for r in group)
            return {'queries': len(group), 'answerable_queries': len(positive),
                    **{metric: sum(r[metric] for r in positive)/len(positive) if positive else None
                       for metric in ('precision_at_k','recall_at_k','ndcg_at_k')},
                    'query_coverage': sum(bool(r['returned']) for r in group)/len(group),
                    'answerable_query_coverage': sum(bool(r['returned']) for r in positive)/len(positive) if positive else None,
                    'answerable_empty_retrieval_rate': sum(r['answerable_empty_retrieval'] for r in positive)/len(positive) if positive else None,
                    'correct_abstention_rate': sum(r['correct_abstention'] for r in noanswer)/len(noanswer) if noanswer else None,
                    'unexpected_result_rate': sum(r['unexpected_result'] for r in noanswer)/len(noanswer) if noanswer else None,
                    'retrieval_error_rate': sum(r['retrieval_error'] for r in group)/len(group),
                    'degradation_rate': sum(r['degraded'] for r in group)/len(group),
                    'constraint_violation_rate': sum(r['known_violations']+r['unverified_violations'] for r in group)/item_count if item_count else None,
                    'constraint_violations': sum(r['known_violations']+r['unverified_violations'] for r in group),
                    'latency_p50_seconds': quantile([r['latency_seconds'] for r in group], .5),
                    'latency_p95_seconds': quantile([r['latency_seconds'] for r in group], .95)}
        reports[variant] = {'weights': weights[variant], 'metrics': aggregate(rows), 'per_query': rows,
                            'component_status_counts': {component: dict(Counter(predictions[(variant,sid)]['component_status'][component]
                                                              for sid in scenarios)) for component in COMPONENTS},
                            'catalog_coverage_all': len(returned)/len(catalog),
                            'catalog_coverage_sellable': len(returned & {p['id'] for p in catalog.values() if p['stock']>0 and p['is_visible']}) /
                                max(1, sum(p['stock']>0 and p['is_visible'] for p in catalog.values())),
                            'catalog_coverage_eligible_union': len(returned & eligible_union)/len(eligible_union) if eligible_union else None,
                            'by_category': {str(c): aggregate([r for r in rows if r['category_id']==c]) for c in sorted({r['category_id'] for r in rows})},
                            'by_answerability': {a: aggregate([r for r in rows if r['answerability']==a]) for a in sorted({r['answerability'] for r in rows})},
                            'by_tag': {t: aggregate([r for r in rows if t in r['tags']]) for t in sorted({t for r in rows for t in r['tags']})}}
    return {'dataset_id': manifest['dataset_id'], 'split': split, 'k': k, 'quality_evaluated': True,
            'human_signoff_sha256': file_hash(signoff_path), 'prediction_sha256': file_hash(predictions_path),
            'protocol_sha256': file_hash(Path(bundle)/'protocol.json'), 'latency_scope': next(iter(latency_scopes)),
            'variants': reports, 'limitation': 'Snapshot simulation; no purchase lift or serving latency claim'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--queries', type=Path, required=True)
    parser.add_argument('--relevance', type=Path, required=True)
    parser.add_argument('--signoff', type=Path, required=True)
    parser.add_argument('--predictions', type=Path, required=True)
    parser.add_argument('--split', choices=['calibration','final'], required=True)
    parser.add_argument('--lock', type=Path)
    parser.add_argument('--k', type=int, choices=[1,3,5], default=5)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = evaluate(args.bundle, args.queries, args.relevance, args.signoff, args.predictions, args.split, args.k, args.lock)
    save(args.output, report)
    print(json.dumps({'quality_evaluated': True, 'variants': len(report['variants']), 'split': args.split}))


if __name__ == '__main__':
    main()
