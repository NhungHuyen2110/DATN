"""Evaluate the approved workbook and prepare a price-only, offline dry-run.

Standard library only. Never connects to, or writes to, any live service.
Requires read-only snapshots from capture_price_audit.py.
"""
import ast
from collections import Counter
import csv
from decimal import Decimal as D, ROUND_HALF_UP, ROUND_FLOOR
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import statistics
import sys
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / '.local-tmp/price-update-20261130'
EXCEL = ROOT / 'LUMIERE_de_xuat_gia_500_san_pham.xlsx'
NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
FIELDS = {'SalePrice': 'sale_price', 'WholesalePrice': 'wholesale_price', 'CostPrice': 'cost_price'}

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding='utf-8')

class Workbook:
    """Strict evaluator for the actual formula subset; no Python eval/cached fallback."""
    def __init__(self, path):
        self.cells, self.memo, self.active = {}, {}, set()
        with zipfile.ZipFile(path) as z:
            strings = [''.join(e.itertext()) for e in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('s:si', NS)] if 'xl/sharedStrings.xml' in z.namelist() else []
            rels = {r.get('Id'): r.get('Target') for r in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
            for sheet in ET.fromstring(z.read('xl/workbook.xml')).findall('s:sheets/s:sheet', NS):
                target = rels[sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
                file = target.lstrip('/') if target.startswith('/') else 'xl/' + target
                cells = self.cells[sheet.get('name')] = {}
                for c in ET.fromstring(z.read(file)).findall('.//s:sheetData/s:row/s:c', NS):
                    f, v = c.find('s:f', NS), c.find('s:v', NS)
                    typ = c.get('t')
                    if typ == 'e': raise ValueError('Excel error cell: ' + c.get('r'))
                    raw = v.text if v is not None else None
                    if typ == 's': value = strings[int(raw)]
                    elif typ == 'inlineStr': value = ''.join(c.find('s:is', NS).itertext())
                    elif raw is None: value = None
                    elif typ in ('str', 'b'): value = raw
                    else: value = D(raw)
                    if f is not None and (not f.text or f.attrib): raise ValueError('Unsupported formula attributes')
                    cells[c.get('r')] = {'formula': f.text if f is not None else None, 'cache': value}

    def cell(self, sheet, address):
        address = address.replace('$', '')
        key = sheet, address
        if key in self.memo: return self.memo[key]
        if key in self.active: raise ValueError('Circular formula')
        self.active.add(key)
        c = self.cells[sheet].get(address, {'formula': None, 'cache': None})
        value = self.formula(sheet, c['formula']) if c['formula'] else c['cache']
        self.active.remove(key)
        self.memo[key] = value
        return value

    def formula(self, sheet, formula):
        # Tokenize references/strings/numbers before AST parsing. All unsupported syntax fails closed.
        tokens = re.compile(r"'([^']+)'!(\$?[A-Z]+\$?\d+(?::\$?[A-Z]+\$?\d+)?)|\b([A-Z]+\d+(?::[A-Z]+\d+)?)\b|\"([^\"]*)\"|(?<![A-Za-z_])(\d+(?:\.\d+)?)")
        values = {}
        def replace(m):
            name = 'v' + str(len(values))
            if m.group(1) or m.group(3):
                tab, ref = (m.group(1), m.group(2)) if m.group(1) else (sheet, m.group(3))
                ref = ref.replace('$', '')
                if ':' in ref:
                    a, b = ref.split(':'); ac, ar = re.fullmatch(r'([A-Z]+)(\d+)', a).groups(); bc, br = re.fullmatch(r'([A-Z]+)(\d+)', b).groups()
                    if ac != bc: raise ValueError('Unsupported multicolumn range')
                    value = [self.cell(tab, ac + str(r)) for r in range(int(ar), int(br)+1)]
                else: value = self.cell(tab, ref)
            elif m.group(4) is not None: value = m.group(4)
            else: value = D(m.group(5))
            values[name] = value
            return name
        expression = tokens.sub(replace, formula)
        def run(n):
            if isinstance(n, ast.Name): return values[n.id]
            if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
                return run(n.operand) * (-1 if isinstance(n.op, ast.USub) else 1)
            if isinstance(n, ast.BinOp):
                a, b = run(n.left), run(n.right)
                if isinstance(n.op, ast.Add): return a+b
                if isinstance(n.op, ast.Sub): return a-b
                if isinstance(n.op, ast.Mult): return a*b
                if isinstance(n.op, ast.Div): return a/b
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords:
                args = [run(a) for a in n.args]; fun = n.func.id
                flat = [x for a in args for x in (a if isinstance(a, list) else [a])]
                if fun == 'ROUND': return args[0].quantize(D(1).scaleb(-int(args[1])), rounding=ROUND_HALF_UP)
                if fun == 'MIN': return min(flat)
                if fun == 'MAX': return max(flat)
                if fun == 'SUM': return sum(flat, D(0))
                if fun == 'COUNT': return D(sum(isinstance(x,D) for x in flat))
                if fun == 'AVERAGE': return sum(flat,D(0))/len(flat)
                if fun == 'MEDIAN': return statistics.median(flat)
                if fun == 'COUNTIF':
                    match = re.fullmatch(r'(>=|<=|>|<|=)([0-9.]+)', args[1])
                    if not match: raise ValueError('Unsupported COUNTIF')
                    op, target = match.group(1), D(match.group(2))
                    return D(sum({'<': x<target, '>=':x>=target, '>':x>target, '<=':x<=target, '=':x==target}[op] for x in args[0]))
            raise ValueError('Unsupported formula syntax: ' + ast.dump(n))
        return run(ast.parse(expression, mode='eval').body)

def main():
    WORK.mkdir(parents=True, exist_ok=True)
    db = json.loads((WORK/'postgres-before.json').read_text(encoding='utf-8'))
    indexes = json.loads((WORK/'indexes-before.json').read_text(encoding='utf-8'))
    workbook = Workbook(EXCEL)
    checked, cache_issues = 0, []
    for sheet, cells in workbook.cells.items():
        for address, cell in cells.items():
            if cell['formula']:
                actual = workbook.cell(sheet, address); cached = cell['cache']; checked += 1
                if not isinstance(cached,D) or abs(actual-cached)>max(D('0.000000001'),abs(actual)*D('0.000000000001')):
                    cache_issues.append({'sheet':sheet,'cell':address,'calculated':str(actual),'cache':str(cached)})
    tab = '500 sản phẩm'
    row_numbers = sorted({int(re.search(r'\d+',a)[0]) for a,c in workbook.cells[tab].items() if a.startswith('A') and c['cache'] is not None} - {1})
    if len(row_numbers) != 500: raise ValueError('Exactly 500 required')
    rows = []
    for n in row_numbers:
        get = lambda col: workbook.cell(tab,col+str(n))
        rows.append({'id':int(get('A')),'sku':get('B'),'name':get('C'),'category':get('D'),'material':get('E'),'gemstone':get('F'),'weight':get('G'),
                     'old':dict(sale_price=get('H'),cost_price=get('I'),wholesale_price=get('J')),
                     'new':dict(sale_price=get('K'),cost_price=get('L'),wholesale_price=get('M'))})
    if len({r['id'] for r in rows})!=500 or len({r['sku'] for r in rows})!=500: raise ValueError('Duplicate Excel identity')
    if any(re.search(r'(^QA|\bQA\b)',r['sku']+' '+r['name'],re.I) for r in rows): raise ValueError('QA in approved list')
    ids = {r['id'] for r in rows}
    live = {r['id']:r for r in db['tables']['products']}
    issues=[]
    def issue(source, pid, field, actual, expected):
        issues.append(dict(source=source,id=pid,field=field,actual=str(actual),expected=str(expected)))
    for field in ('id','sku'):
        for key,count in Counter(r[field] for r in db['tables']['products']).items():
            if count>1: issue('postgres',key,'duplicate_'+field,count,1)
    lookups={t:{r['id']:r['name'] for r in db['tables'][t]} for t in ('categories','materials','gemstones')}
    for r in rows:
        p=live.get(r['id'])
        if not p: issue('postgres',r['id'],'missing',None,r['sku']); continue
        expected={'sku':r['sku'],'name':r['name'],'weight':r['weight']}
        expected.update(r['old'])
        for field,value in expected.items():
            actual=D(str(p[field])) if isinstance(value,D) else p[field]
            if actual!=value: issue('postgres',r['id'],field,actual,value)
        for field,table in [('category','categories'),('material','materials'),('gemstone','gemstones')]:
            actual=lookups[table].get(p[field+'_id'])
            if actual!=r[field]: issue('postgres',r['id'],field,actual,r[field])
        if not D(0)<=r['new']['cost_price']<=r['new']['wholesale_price']<=r['new']['sale_price']:
            issue('excel',r['id'],'price_order',r['new'],'0 <= cost <= wholesale <= sale')
    files={}; backup=WORK/'backup'; staged=WORK/'staged'
    backup.mkdir(exist_ok=True); staged.mkdir(exist_ok=True)
    for filename in ('products.csv','products.json','products_ai.csv'):
        path=ROOT/'output'/filename; files['output/'+filename]=sha(path)
        dest=backup/filename
        if dest.exists() and sha(dest)!=sha(path): raise ValueError('Original file drifted since backup')
        if not dest.exists(): shutil.copy2(path,dest)
        raw=path.read_text(encoding='utf-8-sig')
        records=json.loads(raw) if path.suffix=='.json' else list(csv.DictReader(io.StringIO(raw)))
        for key,count in Counter(str(r['ProductID']) for r in records).items():
            if count>1:issue(filename,key,'duplicate_ProductID',count,1)
        for key,count in Counter(r['SKU'] for r in records).items():
            if count>1:issue(filename,key,'duplicate_SKU',count,1)
        byid={int(r['ProductID']):r for r in records}
        for r in rows:
            src=byid.get(r['id'])
            if src is None: issue(filename,r['id'],'missing',None,r['sku']);continue
            for field,value in [('SKU',r['sku']),('ProductName',r['name']),('Weight',r['weight']),*[(f,r['old'][sql]) for f,sql in FIELDS.items()]]:
                actual=D(str(src[field])) if isinstance(value,D) else src[field]
                if actual!=value:issue(filename,r['id'],field,actual,value)
            p=live.get(r['id'])
            for field,sql in [('Barcode','barcode'),('CategoryID','category_id'),('BrandID','brand_id'),('MaterialID','material_id'),('GemstoneID','gemstone_id'),('CollectionID','collection_id')]:
                if p and str(src[field])!=str(p[sql]):issue(filename,r['id'],field,src[field],p[sql])
            for field,sql in FIELDS.items(): src[field]=int(r['new'][sql]) if path.suffix=='.json' else str(r['new'][sql])
        # Each parsed non-price value and row order must remain identical.
        original=json.loads(raw) if path.suffix=='.json' else list(csv.DictReader(io.StringIO(raw)))
        strip=lambda rr:[{k:v for k,v in row.items() if k not in FIELDS} for row in rr]
        assert strip(original)==strip(records)
        assert all(a==b for a,b in zip(original,records) if int(a['ProductID']) not in ids)
        if path.suffix=='.json': write(staged/filename,records)
        else:
            with (staged/filename).open('w',encoding='utf-8',newline='') as f:
                writer=csv.DictWriter(f,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
    graph={}; graph_issues=[]
    for node in indexes['graph']:
        pid=node.get('product_id');graph.setdefault(pid,[]).append(node)
    for r in rows:
        nodes=graph.get(r['id'],[]);p=live.get(r['id'])
        if len(nodes)!=1:graph_issues.append({'id':r['id'],'field':'node_count','actual':len(nodes)});continue
        node=nodes[0]
        for field,sql in [('sku','sku'),('sale_price','sale_price'),('stock','stock'),('name','name'),('barcode','barcode')]:
            a,b=node.get(field),p[sql]
            same=D(str(a))==D(str(b)) if field in ('sale_price','stock') else a==b
            if not same: graph_issues.append({'id':r['id'],'field':field,'actual':str(a),'expected':str(b)})
    vector_report={}
    for name,col in indexes['qdrant'].items():
        points={p['id']:p for p in col['points']};missing=sorted(ids-set(points))
        vector_report[name]={'count':len(col['points']),'missing':missing,'extra':sorted(set(points)-ids),
            'duplicate_count':len(col['points'])-len(points),
            'price_payload_fields':sorted({k for p in col['points'] for k in p['payload'] if 'price' in k.lower()}),
            'sku_mismatches':[r['id'] for r in rows if r['id'] in points and points[r['id']]['payload'].get('SKU')!=r['sku']],
            'document_hash_present':sum('embedding_document_sha256' in p['payload'] for p in col['points'])}
    margins=[]
    for r in rows:
        sale,cost=r['new']['sale_price'],r['new']['cost_price'];m={'id':r['id'],'sku':r['sku']}
        for code,pct in [('VIP05',D('.05')),('PRO10',D('.10'))]:
            coupon=(sale*pct).quantize(D(1),rounding=ROUND_HALF_UP);net=sale-coupon
            points=int((net*D('.2')/100).to_integral_value(rounding=ROUND_FLOOR));revenue=net-points*100;profit=revenue-cost
            m.update({code+'_points':points,code+'_revenue':revenue,code+'_profit':profit,code+'_margin_percent':profit/revenue*100})
        margins.append(m)
    with (WORK/'margins.csv').open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(margins[0]));writer.writeheader();writer.writerows(margins)
    plan={'workbook_sha256':sha(EXCEL),'target':db['target'],'files_before':files,'rows':rows,
          'live_before':{str(r['id']):live[r['id']] for r in rows if r['id'] in live},
          'conflict_ids':sorted({r['id'] for r in issues}),
          'graph_before':{str(r['id']):graph[r['id']][0] for r in rows if len(graph.get(r['id'],[]))==1}}
    write(WORK/'plan.json',plan)
    summary={'mode':'OFFLINE_DRY_RUN_NO_LIVE_WRITES','products':len(rows),'formulas_evaluated':checked,'cache_issues':cache_issues,
        'sale_increased':sum(r['new']['sale_price']>r['old']['sale_price'] for r in rows),
        'sale_decreased':sum(r['new']['sale_price']<r['old']['sale_price'] for r in rows),
        'sale_unchanged':sum(r['new']['sale_price']==r['old']['sale_price'] for r in rows),
        'sale_changes_vs_live':{label:sum(op(r['new']['sale_price'],D(live[r['id']]['sale_price'])) for r in rows) for label,op in [('increased',lambda a,b:a>b),('decreased',lambda a,b:a<b),('unchanged',lambda a,b:a==b)]},
        'per_price_changes':{field:{label:sum(op(r['new'][field],r['old'][field]) for r in rows) for label,op in [('increased',lambda a,b:a>b),('decreased',lambda a,b:a<b),('unchanged',lambda a,b:a==b)]} for field in FIELDS.values()},
        'conflict_products':len({r['id'] for r in issues}),'conflicts':issues,
        'excluded_products':[{'id':p['id'],'sku':p['sku']} for p in live.values() if p['id'] not in ids],
        'graph_drift':graph_issues,'vectors':vector_report,'coupons_live':db.get('coupons'),
        'margin_scenarios':{code:{'profit_min':min(m[code+'_profit'] for m in margins),'profit_max':max(m[code+'_profit'] for m in margins),
            'margin_percent_min':min(m[code+'_margin_percent'] for m in margins),'margin_percent_max':max(m[code+'_margin_percent'] for m in margins),
            'loss_products':sum(m[code+'_profit']<0 for m in margins)} for code in ('VIP05','PRO10')},
        'price_range':{'min':min(r['new']['sale_price'] for r in rows),'max':max(r['new']['sale_price'] for r in rows)},
        'price_order_violations':sum(not D(0)<=r['new']['cost_price']<=r['new']['wholesale_price']<=r['new']['sale_price'] for r in rows),
        'target':db['target'],'migration':db['tables'].get('alembic_version'),'outbox':dict(Counter(j['status'] for j in db['tables']['product_index_jobs'])),
        'ready_for_apply':not issues and not cache_issues}
    write(WORK/'dry-run.json',summary)
    write(WORK/'manifest.json',{'plan_sha256':sha(WORK/'plan.json'),'snapshots':{p.name:sha(p) for p in WORK.glob('*-before.json')},'staged':{p.name:sha(p) for p in staged.iterdir()},'backup':{p.name:sha(p) for p in backup.iterdir()}})
    print(json.dumps({k:v for k,v in summary.items() if k not in ('conflicts','graph_drift')},default=str,ensure_ascii=False,indent=2))

if __name__=='__main__': main()
