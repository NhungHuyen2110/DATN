"""Offline replay only. Missing semantic/KG stays missing, never synthetic scores.

Optional signals must be captured independently against THIS snapshot and scenario.
Old Phase 3.2B probe scores cannot be replayed against new queries/profiles.
"""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import time

from shared.atelier_ranking import behavioral_score, content_scores, fuse, weights
from .dataset import COMPONENTS, digest, eligibility, load, verify_bundle


def replay(scenario, catalog, variant, signals=None, fault='none'):
    start = time.perf_counter()
    enabled = variant['components']
    eligible = [p for p in catalog if eligibility(p, scenario) == 'eligible']
    signal = signals or {}
    if signal and (signal.get('dataset_id') != scenario['dataset_id'] or
                   signal.get('context_sha256') != scenario['context_sha256'] or
                   signal.get('scenario_id') != scenario['scenario_id']):
        raise ValueError('Signals are not bound to this dataset/scenario/context')
    semantic, graph = signal.get('semantic', {}), signal.get('kg', {})
    allowed = {str(p['id']) for p in eligible}
    if set(semantic) - allowed or set(graph) - allowed:
        raise ValueError('Signal identity escaped eligible snapshot')
    status = {k: signal.get('status', {}).get(k, 'not_captured') if k in enabled else 'disabled'
              for k in ('semantic', 'kg')}
    if 'kg' in enabled and not any(e['source'] in ('wishlist','delivered_paid') for e in scenario['evidence']):
        status['kg'] = 'no_evidence'
    if fault in ('semantic_timeout', 'both_unavailable') and 'semantic' in enabled:
        status['semantic'] = 'injected_timeout'
    if fault in ('kg_timeout', 'kg_stale', 'both_unavailable') and 'kg' in enabled:
        status['kg'] = 'injected_stale' if fault == 'kg_stale' else 'injected_timeout'
    if status['semantic'] != 'available':
        semantic = {}
    if status['kg'] != 'available':
        graph = {}
    if fault == 'partial_semantic_coverage':
        semantic = {pid: value for pid, value in semantic.items() if int(pid) % 2 == 0}
    suppressed = [d for d in ('category', 'material', 'gemstone') if d in scenario['intent']['form']]
    if scenario['intent']['stone_policy'] == 'without_stones' and 'gemstone' not in suppressed:
        suppressed.append('gemstone')
    content = content_scores(eligible, scenario['query_text']) if 'content' in enabled else {}
    ranked, allocation = [], []
    for p in eligible:
        kg = graph.get(str(p['id'])) if 'kg' in enabled else None
        consumed = kg['consumed_tokens'] if kg is not None else []
        by_id = {row['id']: row for row in catalog}
        valid_tokens = {e['key'] + ':' + d for e in scenario['evidence'] if e['source'] in ('wishlist','delivered_paid')
                        for d in by_id[e['product_id']]['attributes'] if d not in suppressed}
        if len(set(consumed)) != len(consumed) or set(consumed) - valid_tokens:
            raise ValueError('Unknown, suppressed or duplicate KG evidence tokens')
        # A token's path/provenance must be independently captured, not reconstructed from ranking.
        if kg is not None and (not kg.get('provenance_verified') or not kg.get('capture_sha256')):
            raise ValueError('KG capture provenance required')
        behavior, usage = behavioral_score(p, scenario['evidence'], suppressed, consumed)
        before, before_usage = behavioral_score(p, scenario['evidence'], suppressed, ())
        scores = {'content': content.get(p['id']), 'semantic': semantic.get(str(p['id'])),
                  'kg': kg['score'] if kg is not None else None, 'behavior': behavior}
        breakdown = fuse(scores, variant['weights'], enabled)
        behavior_tokens = [e['token'] for e in usage] if 'behavior' in enabled else []
        if set(consumed) & set(behavior_tokens):
            raise ValueError('KG / Behavior evidence double counting')
        allocation.append({'product_id': p['id'], 'kg_consumed_tokens': consumed,
                           'behavior_used_tokens': behavior_tokens,
                           'behavior_available_tokens_without_kg': [e['token'] for e in before_usage],
                           'behavior_score_without_kg': before, 'behavior_score_after_kg': behavior if 'behavior' in enabled else None,
                           'component_scores': {k: v['score'] for k, v in breakdown['components'].items()},
                           'effective_weights': breakdown['effective_weights']})
        if breakdown['score'] is not None:
            ranked.append((p['id'], breakdown['score']))
    ranked.sort(key=lambda row: (-row[1], row[0]))
    status.update({'content': 'available' if content else ('no_candidates' if not eligible else 'no_query'),
                   'behavior': 'available' if any(a['component_scores']['behavior'] is not None for a in allocation) else 'no_evidence'})
    for component in COMPONENTS:
        if component not in enabled:
            status[component] = 'disabled'
    remote_failures = any(status[k] not in ('available', 'disabled', 'no_evidence') for k in ('semantic', 'kg'))
    result_status = ('ok' if ranked else 'scoring_unavailable') if eligible else 'no_eligible_candidates'
    return {'scenario_id': scenario['scenario_id'], 'dataset_id': scenario['dataset_id'],
            'context_sha256': scenario['context_sha256'], 'split': scenario['split'],
            'variant_id': variant['variant_id'], 'components': enabled, 'configured_weights': variant['weights'],
            'fault': fault, 'fault_is_simulated': fault != 'none', 'run_kind': 'offline_replay',
            'product_ids': [p[0] for p in ranked[:5]], 'scores': [p[1] for p in ranked[:5]],
            'eligible_count': len(eligible), 'status': result_status, 'component_status': status,
            'degraded': bool(eligible) and remote_failures,
            'allocation': allocation, 'latency_seconds': time.perf_counter() - start,
            'latency_scope': 'offline filter+score+fusion; excludes DB/network/model/index',
            'signal_capture_sha256': digest(signal) if signal else None,
            'constraints_relaxed': False, 'quality_evaluated': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--split', choices=['calibration', 'final'], required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--variants', nargs='+', default=['content', 'behavior', 'content+semantic+kg+behavior'])
    parser.add_argument('--scenario-ids', nargs='+')
    parser.add_argument('--signals', type=Path, help='JSON list of context-bound, read-only captures')
    parser.add_argument('--weights', type=Path, help='Offline-only JSON object of four weights; never serving config')
    parser.add_argument('--fault', choices=['none','semantic_timeout','kg_timeout','both_unavailable','kg_stale','partial_semantic_coverage'], default='none')
    args = parser.parse_args()
    manifest = verify_bundle(args.bundle)
    config = load(args.bundle / 'protocol.json')
    scenarios = [s for s in load(args.bundle / 'scenarios.json') if s['split'] == args.split
                 and (not args.scenario_ids or s['scenario_id'] in args.scenario_ids)]
    if not scenarios or args.scenario_ids and set(args.scenario_ids) != {s['scenario_id'] for s in scenarios}:
        parser.error('Unknown scenario IDs or mixed splits')
    variants = [v for v in config['variants'] if v['variant_id'] in args.variants]
    if len(variants) != len(set(args.variants)):
        parser.error('Unknown variants')
    if args.weights:
        configured = weights(load(args.weights))
        variants = [{**v, 'weights': configured} for v in variants]
    signal_rows = load(args.signals) if args.signals else []
    signals = {s['scenario_id']: s for s in signal_rows}
    if len(signals) != len(signal_rows):
        parser.error('Duplicate signal scenario')
    source_files = [Path(__file__), Path(__file__).with_name('dataset.py'),
                    Path(__file__).parents[2] / 'shared/atelier_ranking.py']
    metadata = {'dataset_id': manifest['dataset_id'], 'python': platform.python_version(), 'platform': platform.platform(),
                'code_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source_files}}
    with args.output.open('x', encoding='utf-8', newline='\n') as handle:
        for s in scenarios:
            for variant in variants:
                row = replay(s, load(args.bundle / 'catalog.json'), variant, signals.get(s['scenario_id']), args.fault)
                row['environment'] = metadata
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n')
    print(json.dumps({'predictions': len(scenarios) * len(variants), 'quality_evaluated': False,
                      'remote_signals_supplied': len(signals), 'latency_scope': 'offline_only'}))


if __name__ == '__main__':
    main()
