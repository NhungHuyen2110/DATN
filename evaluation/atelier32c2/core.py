"""Pure capture validation, namespace conversion and independent numeric replay."""
import copy
import math
from evaluation.atelier32c1.dataset import digest, eligibility
from shared.atelier_ranking import deduplicate_evidence, kg_score

ACCEPTED = {'available', 'partial_evidence'}


def compare_snapshot(frozen, live):
    fields = ('catalog','profiles','reviews_enabled','alembic_revision')
    return {'matches':all(frozen[k]==live[k] for k in fields),
            'fields':{k:{'matches':frozen[k]==live[k], 'snapshot_sha256':digest(frozen[k]),
                         'live_sha256':digest(live[k])} for k in fields}}


def scope(scenario, catalog):
    candidates = [{k:p[k] for k in ('id','attributes','reviews')} for p in catalog if eligibility(p,scenario)=='eligible']
    suppressed = [d for d in ('category','material','gemstone') if d in scenario['intent']['form']]
    if scenario['intent']['stone_policy']=='without_stones' and 'gemstone' not in suppressed:
        suppressed.append('gemstone')
    return {'candidates':candidates, 'query':scenario['query_text'], 'suppressed_dimensions':suppressed}


def request_for(scenario, catalog, binding):
    result = scope(scenario, catalog)
    by_id = {p['id']:p for p in catalog}
    anchors = []
    for e in sorted(deduplicate_evidence(scenario['evidence']),key=lambda e:(e['source']!='delivered_paid',e['key'])):
        if 'product_id' not in e:
            continue
        if not binding or e['key'] not in binding['keys']:
            raise ValueError('Missing exact evidence-key binding')
        p = by_id[e['product_id']]
        anchors.append({'id':p['id'], 'attributes':p['attributes'], 'reviews':p['reviews'],
                        'evidence_key':binding['keys'][e['key']], 'source':e['source']})
        if len(anchors)==20:
            break
    return {**result, 'anchors':anchors, 'graph_key':binding['graph_key'] if binding else None,
            'profile_fingerprint':binding['fingerprint'] if binding else None, 'components':['semantic','kg']}


def remap(value, reverse):
    if isinstance(value,str):
        if value in reverse:
            return reverse[value]
        key, sep, dimension = value.partition(':')
        return reverse[key]+sep+dimension if sep and key in reverse else value
    if isinstance(value,list):
        return [remap(v,reverse) for v in value]
    if isinstance(value,dict):
        return {k:remap(v,reverse) for k,v in value.items()}
    return value


def graph_snapshot_check(catalog, rows):
    expected = {p['id']:p for p in catalog}
    seen, mismatched, duplicate, missing_facts = set(), [], [], []
    for row in rows:
        pid = row['id']
        if pid in seen:
            duplicate.append(pid)
        seen.add(pid)
        if pid not in expected:
            continue
        values = row['attributes']
        wanted = expected[pid]['attributes']
        if any(d in values and values[d] != [v] for d,v in wanted.items()):
            mismatched.append(pid)
        if any(d not in values for d in wanted):
            missing_facts.append(pid)
    return {'mismatched_product_ids':sorted(set(mismatched)), 'duplicate_product_ids':sorted(set(duplicate)),
            'missing_product_ids':sorted(set(expected)-seen), 'missing_taxonomy_product_ids':sorted(set(missing_facts)),
            'extra_product_ids':sorted(seen-set(expected)),
            'compatible':not(mismatched or duplicate or seen-set(expected))}


def cosine(a,b):
    if len(a)!=len(b) or not a or not all(math.isfinite(x) for x in [*a,*b]):
        raise ValueError('Invalid finite vector dimensions')
    norm = math.sqrt(sum(x*x for x in a)*sum(x*x for x in b))
    if not norm:
        raise ValueError('Zero vector')
    return sum(x*y for x,y in zip(a,b))/norm


def validate_capture(row, scenario, catalog):
    if any(row[k]!=scenario[k] for k in ('scenario_id','dataset_id','context_sha256','split')):
        raise ValueError('Capture context/dataset/split mismatch')
    expected = scope(scenario,catalog)
    if row['scope_sha256']!=digest(expected):
        raise ValueError('Candidate/query scope mismatch')
    allowed = {str(p['id']) for p in expected['candidates']}
    if set(row['semantic'])-allowed or set(row['kg'])-allowed:
        raise ValueError('Captured signals escaped candidate scope')
    for component in ('semantic','kg'):
        values = row[component]
        if row['status'][component] not in ACCEPTED and values:
            raise ValueError('Unavailable component contains scores')
        if row['status'][component]=='available' and set(values)!=allowed:
            raise ValueError('Available requires complete candidate coverage')
        if row['status'][component]=='partial_evidence' and not 0<len(values)<len(allowed):
            raise ValueError('Partial evidence coverage is inconsistent')
    valid_tokens = {e['key']+':'+d for e in scenario['evidence'] if 'product_id' in e
                    for p in catalog if p['id']==e['product_id'] for d in p['attributes']
                    if d not in expected['suppressed_dimensions']}
    anchors = deduplicate_evidence(scenario['evidence'])
    history = [e for e in anchors if 'product_id' in e][:20]
    for value in row['semantic'].values():
        if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=1:
            raise ValueError('Invalid semantic score')
    by_id={p['id']:p for p in catalog}
    evidence_by_key={e['key']:e for e in history}
    for pid,value in row['kg'].items():
        paths = value['full_paths']
        tokens = set(value['consumed_tokens'])
        if tokens-valid_tokens or tokens!={p['token'] for p in paths}:
            raise ValueError('Invalid KG consumption/path tokens')
        score = kg_score(paths,len(history))
        if not math.isclose(score,value['score'],rel_tol=0,abs_tol=1e-12):
            raise ValueError('KG full-path replay score differs')
        if not value['provenance_verified'] or value['capture_sha256']!=digest({'paths':paths,'score':value['score'],'tokens':sorted(tokens)}):
            raise ValueError('KG provenance fingerprint differs')
        if any(not p['provenance']['left'] or not p['provenance']['right'] for p in paths):
            raise ValueError('Missing path provenance')
        for path in paths:
            evidence=evidence_by_key.get(path['evidence_key'])
            d=path['dimension']
            if not evidence or path['candidate_product_id']!=int(pid) or path['source_product_id']!=evidence['product_id'] or path['source']!=evidence['source']:
                raise ValueError('Path anchor/candidate/source differs from snapshot')
            if d in expected['suppressed_dimensions'] or path['token']!=evidence['key']+':'+d:
                raise ValueError('Path violates current-intent suppression')
            if d in by_id[int(pid)]['attributes'] and (by_id[int(pid)]['attributes'][d]!=path['value'] or by_id[evidence['product_id']]['attributes'][d]!=path['value']):
                raise ValueError('Path taxonomy differs from snapshot')
            if type(path['degree']) is not int or path['degree']<1:
                raise ValueError('Invalid path degree')
    if row['capture_sha256']!=digest({k:v for k,v in row.items() if k!='capture_sha256'}):
        raise ValueError('Capture fingerprint differs')
    return True


def replay_signal(row):
    """C1 runner takes 'available' to mean usable; retain actual partial state alongside."""
    result = copy.deepcopy(row)
    result['origin_capture_sha256']=result.pop('capture_sha256')
    result['capture_status'] = dict(row['status'])
    result['status'] = {k:('available' if v in ACCEPTED else v) for k,v in row['status'].items()}
    result['compatibility_sha256']=digest(result)
    return result
