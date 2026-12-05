"""Deterministic unlabeled scenarios and exhaustive, ranking-blind review sheets."""
import argparse
from collections import Counter
import csv
from decimal import Decimal
import hashlib
import itertools
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = ('content', 'semantic', 'kg', 'behavior')
CATEGORIES = {1: 'nhẫn', 2: 'dây chuyền', 4: 'vòng tay', 3: 'bông tai'}
FAMILIES = (
    'cold_category', 'cold_material', 'cold_gemstone', 'warm_open', 'warm_specific',
    'conflict_material', 'budget_median', 'budget_below_min', 'missing_style', 'subjective_nature',
    'cold_exact', 'free_choice_love', 'warm_category', 'warm_material', 'warm_gemstone',
    'warm_budget', 'conflict_category', 'conflict_gemstone', 'budget_exact_min', 'budget_zero',
    'budget_high', 'missing_structure', 'stone_free', 'missing_audience', 'conflict_explicit',
)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save(path, value):
    with Path(path).open('x', encoding='utf-8', newline='\n') as handle:
        handle.write(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n')


def write_csv(path, fields, rows):
    with Path(path).open('x', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k: canonical(v) if isinstance(v, (dict, list)) else v for k, v in row.items()})


def protocol():
    variants = []
    for n in range(1, 5):
        for subset in itertools.combinations(COMPONENTS, n):
            variants.append({'variant_id': '+'.join(subset), 'components': list(subset),
                             'weights': dict(zip(COMPONENTS, (.4, .25, .2, .15))),
                             'ablation_of_full': n == 3})
    return {'version': 'atelier32c1-v1', 'k': [1, 3, 5], 'binary_relevance_threshold': 2,
            'split_counts': {'calibration': 40, 'final': 60}, 'seed': 3201,
            'variants': variants, 'quality_gate': 'exhaustive human-approved judgments only',
            'fault_matrix': ['none', 'semantic_timeout', 'kg_timeout', 'both_unavailable',
                             'kg_stale', 'partial_semantic_coverage'],
            'weight_grid_calibration_only': [dict(zip(COMPONENTS, w)) for w in
                ((.4, .25, .2, .15), (.55, .2, .15, .1), (.25, .25, .25, .25))],
            'primary_metric': 'macro NDCG@5 on human-answerable scenarios',
            'ranking_threshold': 'grade >= 2; graded gain 2**grade-1 for NDCG',
            'latency': {'repeats': 5, 'warmups_per_variant': 2, 'order_seed': 3201,
                        'quantile': 'nearest rank', 'cold_model_report_separately': True},
            'real_source_execution': 'not implemented in this phase; offline evidence-bound signals only'}


def scenarios(snapshot):
    profiles = sorted(snapshot['profiles'], key=lambda p: p['profile_id'])
    if len(profiles) < 2:
        raise ValueError('Need separate evidence owners for calibration and final')
    cut = max(1, len(profiles) // 2)
    owners = {'calibration': profiles[:cut], 'final': profiles[cut:]}
    result = []
    for category, name in CATEGORIES.items():
        products = sorted((p for p in snapshot['catalog'] if p['attributes']['category'] == category
                           and p['stock'] > 0 and p['is_visible']), key=lambda p: (Decimal(p['price_vnd']), p['id']))
        if len(products) < 3:
            raise ValueError('Insufficient category coverage')
        for index, family in enumerate(FAMILIES):
            split = 'calibration' if index < 10 else 'final'
            selected = products[(index * 7 + category) % len(products)]
            profile = owners[split][(index + category) % len(owners[split])]
            warm = family.startswith(('warm_', 'conflict_')) and family != 'conflict_explicit'
            form = {'category': str(category)}
            tags = ['warm_start' if warm else 'cold_start']
            evidence = profile['evidence'] if warm else []
            for field in ('material', 'gemstone'):
                if family in ('cold_' + field, 'warm_' + field, 'cold_exact', 'warm_specific'):
                    form[field] = str(selected['attributes'][field])
            if family in ('conflict_material', 'conflict_gemstone'):
                dimension = family.removeprefix('conflict_')
                old = next(e['preferences'][dimension] for e in evidence if dimension in e['preferences'])
                form[dimension] = str(next(p['attributes'][dimension] for p in products if p['attributes'][dimension] != old))
                tags += ['conflicting_preferences', 'current_intent_precedence']
            if family == 'conflict_category':
                # Pick an actual owner with at least one different historical category.
                profile = next(p for p in owners[split] if any(e['preferences'].get('category') != category
                                                               for e in p['evidence']))
                evidence = profile['evidence']
                tags += ['conflicting_preferences', 'current_intent_precedence']
            minimum = Decimal(products[0]['price_vnd'])
            budgets = {'budget_median': Decimal(products[len(products)//2]['price_vnd']),
                       'budget_below_min': minimum - 1, 'warm_budget': Decimal(selected['price_vnd']),
                       'budget_exact_min': minimum, 'budget_zero': Decimal(0),
                       'budget_high': max(Decimal(p['price_vnd']) for p in products)}
            if family in budgets:
                form['budget'] = str(int(budgets[family]))
                tags.append('budget')
            if family == 'missing_style':
                form['style'] = 'minimalist'
            if family == 'missing_audience':
                form['audience'] = 'female'
            if family == 'missing_structure':
                field, value = {1: ('ring-size-1', '14'), 2: ('necklace-length', '45'),
                                4: ('wrist-size', '16'), 3: ('earring-lock', 'Chốt đẩy')}[category]
                form[field] = value
            if family == 'stone_free':
                # Normalized benchmark constraint, not a call to persist the design form.
                tags.append('stone_free')
            if family in ('subjective_nature', 'free_choice_love'):
                form['theme'] = 'nature' if family == 'subjective_nature' else 'love'
                tags += ['free_choice', 'subjective_request']
            if family.startswith('missing_') or family == 'stone_free':
                tags.append('insufficient_evidence')
            if family == 'conflict_explicit':
                old = next(p['attributes']['material'] for p in products
                           if p['attributes']['material'] != selected['attributes']['material'])
                form['material'] = str(selected['attributes']['material'])
                evidence = [{'key': digest(['simulated_explicit', category, old]), 'source': 'brief',
                             'preferences': {'material': old}}]
                tags = ['cold_history', 'simulated_explicit_preferences', 'conflicting_preferences']
            if len(form) > 1 and family not in ('subjective_nature', 'free_choice_love'):
                tags.append('specific_request')
            intent = {'form': form, 'budget_vnd': form.get('budget'),
                      'stone_policy': 'without_stones' if family == 'stone_free' else 'unspecified_or_requested'}
            labels = [next(p['labels'][d] for p in snapshot['catalog'] if p['attributes'][d] == int(form[d]))
                      for d in ('category', 'material', 'gemstone') if d in form]
            labels += [form[k] for k in ('style', 'audience', 'theme') if k in form]
            sid = f'AT32C1-{category}-{index+1:02}'
            origin = 'existing_customer_evidence' if warm else ('simulated_explicit_preferences' if evidence else 'simulated_empty_profile')
            context = {'intent': intent, 'evidence': evidence}
            result.append({'scenario_id': sid, 'split': split, 'family_id': family,
                           'leakage_group': family, 'category_id': category, 'category_name': name,
                           'tags': sorted(tags), 'scenario_origin': 'simulated_design_request',
                           'evidence_origin': origin, 'profile_id': profile['profile_id'] if warm else None,
                           'evidence': evidence, 'intent': intent, 'query_text': ' '.join(labels),
                           'request_vi': f'Tình huống mô phỏng chọn {name}; yêu cầu chuẩn hóa: {canonical(intent)}; nhóm: {family}.',
                           'context_sha256': digest(context), 'ground_truth_status': 'awaiting_human_review'})
    return result


def eligibility(product, scenario):
    """Independent factual audit; output is NOT human relevance or answerability."""
    form = scenario['intent']['form']
    if not product['is_visible'] or product['stock'] <= 0:
        return 'known_mismatch'
    if any(product['attributes'][d] != int(form[d]) for d in ('category', 'material', 'gemstone') if d in form):
        return 'known_mismatch'
    budget = scenario['intent']['budget_vnd']
    if budget is not None and Decimal(product['price_vnd']) > Decimal(budget):
        return 'known_mismatch'
    if scenario['intent']['stone_policy'] == 'without_stones' or scenario['family_id'] == 'missing_structure':
        return 'unverified_constraint'
    for field, label in [('style', 'Style'), ('audience', 'Audience')]:
        if field in form and label + ':' + form[field] not in product['reviews']:
            return 'unverified_constraint'
    return 'eligible'


def build(source, destination):
    snapshot = load(source)
    if len(snapshot['catalog']) != 500 or len({p['id'] for p in snapshot['catalog']}) != 500:
        raise ValueError('500 unique products required')
    records = scenarios(snapshot)
    validate_splits(records)
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    snapshot_id = digest(snapshot)
    config = protocol()
    dataset_id = digest({'source_snapshot_id': snapshot_id, 'scenarios': records, 'protocol': config})
    for row in records:
        row['dataset_id'] = dataset_id
    save(destination / 'catalog.json', snapshot['catalog'])
    save(destination / 'evidence.json', snapshot['profiles'])
    save(destination / 'scenarios.json', records)
    save(destination / 'protocol.json', config)
    write_csv(destination / 'execution_plan.csv', ['scenario_id','split','variant_id','components','weight_config_id','fault','repeats','seed'],
              ({'scenario_id':s['scenario_id'],'split':s['split'],'variant_id':v['variant_id'],
                'components':v['components'],'weight_config_id':'default-40-25-20-15','fault':'none',
                'repeats':5,'seed':3201} for s in records for v in config['variants']))
    write_csv(destination / 'catalog.csv', ['id', 'name', 'description', 'price_vnd', 'stock', 'is_visible', 'attributes', 'labels', 'reviews'],
              ({k: p[k] for k in ('id','name','description','price_vnd','stock','is_visible','attributes','labels','reviews')} for p in snapshot['catalog']))
    write_csv(destination / 'scenarios.csv', list(records[0]), records)
    query_fields = ['scenario_id', 'split', 'dataset_id', 'answerability', 'status', 'reviewer_id', 'reviewed_at_utc',
                    'adjudicator_id', 'adjudicated_at_utc', 'rationale', 'evidence_refs']
    write_csv(destination / 'query_review.csv', query_fields,
              ({**{f: '' for f in query_fields}, 'scenario_id': s['scenario_id'], 'split': s['split'],
                'dataset_id': dataset_id, 'status': 'awaiting_human_review'} for s in records))
    relevance_fields = ['scenario_id', 'product_id', 'dataset_id', 'relevance', 'status', 'reviewer_id',
                        'reviewed_at_utc', 'adjudicator_id', 'adjudicated_at_utc', 'rationale', 'evidence_refs']
    write_csv(destination / 'relevance.csv', relevance_fields,
              ({**{f: '' for f in relevance_fields}, 'scenario_id': s['scenario_id'], 'product_id': p['id'],
                'dataset_id': dataset_id, 'status': 'awaiting_human_review'}
               for s in records for p in sorted(snapshot['catalog'], key=lambda p: digest([s['scenario_id'], p['id'], 3201]))))
    # Facts and counts support triage only; no rank/score-based judging pool.
    audits = [{'scenario_id': s['scenario_id'], 'counts': dict(Counter(eligibility(p, s) for p in snapshot['catalog']))}
              for s in records]
    save(destination / 'eligibility_audit.NOT_GROUND_TRUTH.json', audits)
    manifest = {'version': 'atelier32c1-v1', 'dataset_id': dataset_id, 'source_snapshot_id': snapshot_id,
                'source_file_sha256': hashlib.sha256(Path(source).read_bytes()).hexdigest(),
                'captured_at_utc': snapshot['captured_at_utc'], 'transaction': snapshot['transaction'],
                'source_revision': snapshot['alembic_revision'], 'reviews_enabled': snapshot['reviews_enabled'],
                'products': 500, 'catalog_category_counts': dict(Counter(p['attributes']['category'] for p in snapshot['catalog'])),
                'scenarios': 100, 'scenario_category_counts': dict(Counter(s['category_id'] for s in records)),
                'split_counts': dict(Counter(s['split'] for s in records)), 'tag_counts': dict(Counter(t for s in records for t in s['tags'])),
                'evidence_profiles': len(snapshot['profiles']), 'evidence_source_counts': dict(Counter(e['source'] for p in snapshot['profiles'] for e in p['evidence'])),
                'scenario_evidence_origin_counts': dict(Counter(s['evidence_origin'] for s in records)),
                'human_approved_judgments': 0, 'judgment_rows': 50000, 'quality_evaluated': False,
                'files': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(destination.iterdir())}}
    save(destination / 'manifest.json', manifest)
    return manifest


def validate_splits(records):
    seen = {name: {} for name in ('profile_id', 'leakage_group', 'context_sha256')}
    ids = set()
    for s in records:
        if s['scenario_id'] in ids or s['split'] not in ('calibration', 'final'):
            raise ValueError('Duplicate scenario or invalid split')
        ids.add(s['scenario_id'])
        for field, owners in seen.items():
            key = s[field]
            if key is not None and key in owners and owners[key] != s['split']:
                raise ValueError('Split leakage: ' + field)
            owners[key] = s['split']


def verify_bundle(path):
    path = Path(path)
    manifest = load(path / 'manifest.json')
    for name, expected in manifest['files'].items():
        if Path(name).name != name or hashlib.sha256((path / name).read_bytes()).hexdigest() != expected:
            raise ValueError('Bundle file fingerprint mismatch: ' + name)
    records = load(path / 'scenarios.json')
    validate_splits(records)
    if len(records) != 100 or len(load(path/'catalog.json')) != 500:
        raise ValueError('Expected frozen 100-scenario / 500-product bundle')
    if any(s['dataset_id'] != manifest['dataset_id'] for s in records):
        raise ValueError('Scenario dataset mismatch')
    identity = digest({'source_snapshot_id': manifest['source_snapshot_id'],
                       'scenarios': [{k:v for k,v in s.items() if k != 'dataset_id'} for s in records],
                       'protocol': load(path/'protocol.json')})
    if identity != manifest['dataset_id']:
        raise ValueError('Dataset identity mismatch')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['build', 'verify'])
    parser.add_argument('--source', type=Path)
    parser.add_argument('--bundle', type=Path, required=True)
    args = parser.parse_args()
    result = build(args.source, args.bundle) if args.command == 'build' else verify_bundle(args.bundle)
    print(json.dumps({k: result[k] for k in ('dataset_id', 'products', 'scenarios', 'split_counts', 'human_approved_judgments')}))


if __name__ == '__main__':
    main()
