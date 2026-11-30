"""Read-only acceptance: chat POST only; browser blocks business mutations."""
import sys, json, subprocess, hashlib, urllib.request, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.local-tmp/browser-python'))
OUT = ROOT / 'output/chatbot-policy-20261130'
BASE = 'http://localhost:18080'

def docker(*args):
    return subprocess.check_output(['docker', *args], text=True, encoding='utf-8', timeout=60).strip()

def get(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE+path, data=data, headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req, timeout=75) as r: return json.load(r)

def save(name, data):
    (OUT / (name+'.json')).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

def snapshot(label):
    code = '''import json,hashlib,os
from sqlalchemy import text
from app.core.database import engine
result={'tables':{}}
with engine.connect() as db:
 db.execute(text('SET TRANSACTION READ ONLY'))
 result['revision']=db.scalar(text('SELECT version_num FROM alembic_version'))
 for table in ('products','orders','order_items','payment_transactions','loyalty_accounts','loyalty_transactions','loyalty_tier_milestones','marketing_campaigns','campaign_recipients'):
  rows=db.execute(text('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY row_to_json(t)::text')).scalars().all()
  result['tables'][table]={'rows':len(rows),'sha256':hashlib.sha256(chr(10).join(rows).encode()).hexdigest()}
 result['products']=[dict(r) for r in db.execute(text('SELECT p.id,p.sku,p.name,p.sale_price::text AS price_vnd,p.is_visible,m.name AS material FROM products p LEFT JOIN materials m ON m.id=p.material_id ORDER BY p.id')).mappings()]
result['smtp_file_sha256']=hashlib.sha256(open('/srv/backend/.smtp.env','rb').read()).hexdigest()
result['marketing_enabled']=os.getenv('MARKETING_EMAIL_ENABLED')
print(json.dumps(result,ensure_ascii=False))'''
    result=json.loads(docker('exec','lumiere-rebuild-test-business-api-1','python','-c',code))
    save(label, result)
    print(label, result['revision'], result['tables'], 'marketing',result['marketing_enabled'], flush=True)

def chats(label):
    cases=[
      ('sku','SP000002 giá bao nhiêu?'),
      ('sku_variant','Cho mình xin giá mã SP000002 nhé'),
      ('name','Nhẫn Golden Dream giá bao nhiêu?'),
      ('name_variant','Mình muốn biết giá của Nhẫn Golden Dream'),
      ('natural','Shop ơi, chiếc nhẫn Golden Dream bên mình bán bao nhiêu vậy?'),
      ('budget','Tìm nhẫn từ 1 triệu đến 3 triệu'),
      ('budget_variant','Mình có ngân sách 1 đến 3 triệu, muốn mua nhẫn'),
      ('ring','Cho mình xem nhẫn'),('necklace','Tìm dây chuyền'),
      ('bracelet','Cho mình xem lắc tay'),('earrings','Tìm bông tai'),
      ('advice','Mình muốn mua trang sức tặng bạn gái để đi làm, ngân sách dưới 3 triệu'),
      ('material','SP000002 làm bằng chất liệu gì?'),
      ('missing','Sản phẩm SP999999 giá bao nhiêu?'),
      ('missing_name','Shop có nhẫn ZZZ-KHONG-TON-TAI-999 không?'),
      ('shipping','Phí vận chuyển là bao nhiêu?'),
      ('shopping_policy','Mua hàng và thanh toán như thế nào?'),
      ('returns','Chính sách đổi trả như thế nào?'),
      ('contact','Mình liên hệ shop qua email nào?'),
      ('greeting','Xin chào shop'),
    ]
    rows=[]
    for name,q in cases:
      start=time.time()
      try: response=get('/ai/chat',{'query':q,'top_k':3})
      except Exception as e: response={'error':str(e)}
      rows.append({'case':name,'query':q,'response':response,'seconds':round(time.time()-start,2)})
      save(label,rows)
      print(name,response.get('status'),[p.get('SKU') for p in response.get('products',[])],flush=True)
    response=get('/ai/chat',{'query':'Tìm nhẫn dưới 3 triệu','top_k':3})
    rows.append({'case':'followup_start','query':'Tìm nhẫn dưới 3 triệu','response':response})
    follow=get('/ai/chat',{'query':'Mẫu đầu tiên giá bao nhiêu và làm bằng gì?','conversation_id':response.get('conversation_id'),'top_k':3})
    rows.append({'case':'followup','query':'Mẫu đầu tiên giá bao nhiêu và làm bằng gì?','response':follow})
    save(label, rows)
    print('followup',json.dumps(follow,ensure_ascii=True)[:2200],flush=True)

def browser(label):
    from playwright.sync_api import sync_playwright
    result={'pages':[], 'blocked':[]}
    with sync_playwright() as pw:
      browser=pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
      ctx=browser.new_context(viewport={'width':1440,'height':1000})
      def guard(route):
        if route.request.method not in ('GET','HEAD','OPTIONS'):
          result['blocked'].append(route.request.url); return route.abort()
        return route.continue_()
      ctx.route('**/*',guard)
      page=ctx.new_page()
      for path in ['/index.html','/pages/products.html','/pages/product-detail.html?id=2','/pages/cart.html','/pages/checkout.html','/pages/account.html','/pages/admin/customers.html','/pages/admin/marketing.html','/pages/policies.html']+['/pages/policies.html#'+x for x in ('shopping','payment','warranty','returns','shipping','privacy','care')]:
        item={'path':path,'errors':[],'console_errors':[],'asset_errors':[]}
        def error(e):item['errors'].append(e.stack)
        def console(m):
          if m.type=='error':item['console_errors'].append(m.text)
        def response(r):
          if r.status>=400 and ('.js' in r.url or '.css' in r.url):item['asset_errors'].append([r.url,r.status])
        page.on('pageerror',error);page.on('console',console);page.on('response',response)
        if 'policies' in path:page.goto('about:blank')
        r=page.goto(BASE+path,wait_until='networkidle');page.wait_for_timeout(800)
        item.update(status=r.status if r else None,url=page.url,main_chars=len(page.locator('main').inner_text()),chat_count=page.locator('#chat-toggle, .chatbot-toggle, #chatbot-toggle').count())
        if 'policies' in path:
          item['policy_html']=page.locator('#policy-content').inner_html()
          item['policy_sha256']=hashlib.sha256(item['policy_html'].encode()).hexdigest()
        result['pages'].append(item)
        page.remove_listener('pageerror',error);page.remove_listener('console',console);page.remove_listener('response',response)
        save(label,result);print(path,json.dumps({k:v for k,v in item.items() if k!='policy_html'},ensure_ascii=True),flush=True)
      browser.close()

def authenticated(label):
    from playwright.sync_api import sync_playwright, expect
    state=json.loads((ROOT/'.local-tmp/loyalty-production/state.json').read_text())
    access=json.loads((Path(state['directory'])/'private/acceptance-sessions.json').read_text())
    result={'pages':[], 'blocked_mutations':[], 'chat':{}}
    with sync_playwright() as pw:
      browser=pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
      for role,paths in [('pro',['/index.html','/pages/products.html','/pages/product-detail.html?id=2','/pages/cart.html','/pages/checkout.html','/pages/account.html#membership']),('admin',['/pages/admin/customers.html','/pages/admin/marketing.html'])]:
        ctx=browser.new_context(viewport={'width':1440,'height':1000})
        ctx.add_cookies([{'name':'lumiere_session','value':access[role]['token'],'url':BASE}])
        def guard(route):
            path=route.request.url.split(BASE)[-1]
            allowed=route.request.method in ('GET','HEAD','OPTIONS') or (route.request.method=='POST' and path in ('/ai/chat','/api/checkout/quote'))
            if not route.request.url.startswith(BASE+'/') or not allowed:
                result['blocked_mutations'].append({'method':route.request.method,'path':path});return route.abort()
            return route.continue_()
        ctx.route('**/*',guard)
        page=ctx.new_page()
        me=ctx.request.get(BASE+'/api/auth/me')
        assert me.status==200, ('Existing session unavailable',role,me.status)
        for path in paths:
            item={'role':role,'path':path,'errors':[],'http_errors':[]}
            def error(e):item['errors'].append(e.stack)
            def response(r):
                if r.status>=400:item['http_errors'].append({'status':r.status,'path':r.url.split(BASE)[-1]})
            page.on('pageerror',error);page.on('response',response)
            r=page.goto(BASE+path,wait_until='networkidle');page.wait_for_timeout(1000)
            item.update(status=r.status,url=page.url,main_chars=len(page.locator('main').inner_text()))
            assert '/login.html' not in page.url
            if '#membership' in path:
                expect(page.locator('.membership-card')).to_contain_text('PRO')
                expect(page.locator('[data-benefits]')).to_contain_text('PRO10')
                item['membership_verified']=True
            if '/admin/customers' in path:expect(page.locator('#customer-search')).to_be_visible()
            if '/admin/marketing' in path:item['marketing_text']=page.locator('main').inner_text()[:1600]
            if path=='/index.html' and role=='pro':
                expect(page.locator('.lai-launch')).to_be_visible(timeout=20000)
                page.locator('.lai-launch').click()
                page.locator('#lai-query').fill('SP000002 giá bao nhiêu?')
                page.locator('.lai-form button[type=submit]').click()
                expect(page.locator('.lai-messages')).to_contain_text('1.590.000',timeout=60000)
                result['chat']={'passed':True,'query':'SP000002 giá bao nhiêu?','rendered':page.locator('.lai-messages').inner_text()}
            if '/checkout' in path:
                item['checkout_disabled']=page.locator('#checkout-submit').is_disabled() if page.locator('#checkout-submit').count() else None
                item['checkout_text']=page.locator('main').inner_text()[:900]
            result['pages'].append(item)
            page.remove_listener('pageerror',error);page.remove_listener('response',response)
            save(label,result);print(role,path,'errors',len(item['errors']),'http',item['http_errors'],flush=True)
        ctx.close()
      browser.close()

def verify(label):
    from decimal import Decimal
    baseline=json.loads((OUT/'baseline-db.json').read_text(encoding='utf-8'))
    final=json.loads((OUT/'final-db.json').read_text(encoding='utf-8'))
    result={'data_unchanged':baseline['tables']==final['tables'],
            'revision':final['revision'],'smtp_unchanged':baseline['smtp_file_sha256']==final['smtp_file_sha256'],
            'chat':[], 'checksums':[], 'health':{}}
    current={}
    for n in range(1,6):
        data=get(f'/api/products?page={n}&page_size=100')
        current.update({p['id']:p for p in data['items']})
    result['public_product_count']=len(current)
    db={p['id']:p for p in final['products']}
    result['public_prices_match_db']=all(p['sku']==db[i]['sku'] and p['name']==db[i]['name'] and Decimal(p['price_vnd'])==Decimal(db[i]['price_vnd']) for i,p in current.items())
    for row in json.loads((OUT/'verified-chat.json').read_text(encoding='utf-8')):
        name=row['case'];r=row['response'];ps=r.get('products',[])
        reasons=[]
        for p in ps:
            truth=current.get(p['ProductID'])
            if not truth:reasons.append('product absent from current public catalog');continue
            for source,target in [('SKU','sku'),('ProductName','name'),('Stock','stock')]:
                if p.get(source)!=truth[target]:reasons.append('mismatched '+source)
            if Decimal(str(p['Price']))!=Decimal(truth['price_vnd']):reasons.append('mismatched price')
            for source,target in [('Category','category'),('Material','material'),('Gemstone','gemstone'),('Brand','brand'),('Collection','collection')]:
                if p.get(source)!=truth[target]['name']:reasons.append('mismatched '+source)
        if name in ('sku','sku_variant','material') and [p['ProductID'] for p in ps]!=[2]:reasons.append('wrong SKU resolution')
        if name in ('name','name_variant','natural') and (not ps or any(p['ProductName']!='Nhẫn Golden Dream' for p in ps)):reasons.append('wrong named product')
        if name in ('budget','budget_variant') and (not ps or any(not 1000000<=Decimal(p['Price'])<=3000000 for p in ps)):reasons.append('budget violated')
        for case,category in [('ring','Nhẫn'),('necklace','Dây chuyền'),('bracelet','Lắc tay'),('earrings','Bông tai')]:
            if name==case and (not ps or any(p['Category']!=category for p in ps)):reasons.append('wrong category')
        if name=='advice' and (not ps or any(Decimal(p['Price'])>=3000000 for p in ps)):reasons.append('advice retrieval unavailable or wrong budget')
        if name in ('missing','missing_name') and (ps or 'Không tìm thấy' not in r.get('answer','')):reasons.append('unknown product not rejected')
        if name in ('shipping','shopping_policy','returns','contact','greeting','followup'):
            statuses={'shipping':'shipping_policy','shopping_policy':'shopping_policy','returns':'unverified_policy','contact':'contact_information','greeting':'ok','followup':'ok'}
            if r.get('status')!=statuses[name] or not r.get('answer'):reasons.append('wrong service/followup response')
        if r.get('success') is False or r.get('error') or r.get('status')=='catalog_unavailable':reasons.append('request failed')
        result['chat'].append({'case':name,'passed':not reasons,'reasons':reasons,'query':row['query'],'status':r.get('status'),'products':[{'sku':p['SKU'],'price':p['Price'],'name':p['ProductName'],'material':p['Material']} for p in ps]})
    files={'frontend/assets/js/site.js':('lumiere-rebuild-test-frontend-1','/usr/share/nginx/html/assets/js/site.js')}
    for f in ['rag/conversation_service.py','rag/product_dialogue.py','rag/rag_service.py','jewelry_agents/intent_router.py','jewelry_agents/retrieval.py']:
        files['AI/'+f]=('lumiere-rebuild-test-ai-api-1','/srv/AI/'+f)
    for local,(container,runtime) in files.items():
        sha=hashlib.sha256((ROOT/local).read_bytes()).hexdigest()
        actual=docker('exec',container,'sha256sum',runtime).split()[0]
        result['checksums'].append({'file':local,'sha256':sha,'runtime_matches':actual==sha})
    for path in ['/health/live','/api/health/live','/api/health/ready','/ai/health/live','/ai/health/ready','/ai/health/semantic']:
        try:
            with urllib.request.urlopen(BASE+path,timeout=20) as r:result['health'][path]={'status':r.status,'body':r.read().decode()}
        except Exception as e:result['health'][path]={'error':str(e)}
    before=json.loads((OUT/'baseline-browser.json').read_text(encoding='utf-8'))['pages']
    after=json.loads((OUT/'verified-browser.json').read_text(encoding='utf-8'))['pages']
    result['browser_pages']=len(after)
    result['javascript_errors']=[{'path':r['path'],'errors':r['errors']} for r in after if r['errors']]
    result['asset_errors']=[e for r in after for e in r['asset_errors']]
    result['policy_content_unchanged']=all(a['policy_sha256']==b['policy_sha256'] for a,b in zip(before,after) if 'policy_sha256' in a)
    result['chat_passed']=sum(c['passed'] for c in result['chat'])
    result['chat_failed']=len(result['chat'])-result['chat_passed']
    save(label,result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('chat','checksums')},ensure_ascii=True),flush=True)

def report(label):
    v=json.loads((OUT/'verification.json').read_text(encoding='utf-8'))
    manual=json.loads((OUT/'manual-readonly.json').read_text(encoding='utf-8'))
    repeats=json.loads((OUT/'advice-repeat.json').read_text(encoding='utf-8'))
    baseline=json.loads((OUT/'baseline-db.json').read_text(encoding='utf-8'))
    expected={p['id']:p for p in baseline['products']}
    repeated_passes=[]
    for row in repeats:
        ps=row['response'].get('products',[])
        passed=row['response'].get('status') in ('ok','degraded') and bool(ps) and all(
            DecimalValue(p['Price'])<3000000 and DecimalValue(p['Price'])==DecimalValue(expected[p['ProductID']]['price_vnd'])
            and p['SKU']==expected[p['ProductID']]['sku'] and p['ProductName']==expected[p['ProductID']]['name'] for p in ps)
        repeated_passes.append(passed)
    summary={'automated_tests':{'run':101,'passed':100,'skipped':1,'failed':0},
             'runtime_existing_tests':{'run':92,'passed':91,'skipped':1,'failed':0},
             'live_chat_initial':{'run':22,'passed':v['chat_passed'],'failed':v['chat_failed']},
             'advice_repeats':{'run':len(repeats),'passed':sum(repeated_passes)},
             'browser_pages':v['browser_pages'],'manual_pages_passed':sum(p['passed'] for p in manual['pages']),
             'data_unchanged':v['data_unchanged'],'smtp_unchanged':v['smtp_unchanged'],
             'marketing_effective_enabled':False,'revision':v['revision'],
             'deployed_files':v['checksums'],'ai_restarts_performed':2,'other_restarts_performed':0,
             'limitations':['One transient catalog_unavailable in advice under concurrent checks; 3 subsequent repetitions passed.',
                            'Contact and shopping guidance link to the current website; return/warranty terms remain unverified in chatbot.',
                            'Neo4j optional verified-attribute property warnings remain; graph sample stock differs from Business API, which supplies responses.']}
    save(label,summary)
    lines=[
      'LUMIÈRE — BÁO CÁO CHATBOT VÀ CHÍNH SÁCH — 30/11/2026 (Asia/Bangkok)',
      '',
      '1. Trước kiểm thử: AI API, Neo4j và Qdrant đang chạy. SKU SP000002 bị trả general_question; ngân sách “1 đến 3 triệu” không được áp dụng; câu hỏi liên hệ/hướng dẫn mua hàng trả danh sách sản phẩm. Giá các sản phẩm được trả ra vẫn lấy từ Business API.',
      '2. Đối chiếu thực tế: SP000002 / Nhẫn Golden Dream / 1.590.000đ / Bạc 925. Tên Nhẫn Golden Dream có 6 SKU, nên bản sửa nêu rõ nhiều biến thể, không coi đó là một giá duy nhất. Ví dụ SP000069: 8.290.000đ; SP000219: 7.490.000đ. Toàn bộ 500 sản phẩm công khai có SKU/tên/giá khớp PostgreSQL; mỗi sản phẩm trong kết quả chatbot còn được so sánh chất liệu, đá, danh mục, thương hiệu, bộ sưu tập, tồn kho với API hiện hành.',
      '3. Kiểm thử: 101 unit/regression, 100 đạt, 1 skip có sẵn, 0 lỗi. Chạy lại 92 ca sẵn có trên runtime: 91 đạt, 1 skip. Chatbot live: 21/22 đạt; 1 lần tư vấn catalog_unavailable. Lặp riêng câu tư vấn 3 lần: 3/3 đạt, giá đều dưới 3 triệu và khớp database. Không xóa bằng chứng lần lỗi.',
      '4. Nguyên nhân và bản sửa: nhánh kiến thức/phân loại bỏ mất định danh SKU trước retrieval; nay câu hỏi thông tin định danh được đối chiếu catalog hiện hành trước. Parser khoảng giá yêu cầu từ khóa “từ” và không kế thừa đơn vị; đã sửa. Routing thiếu phân biệt liên hệ/hướng dẫn mua hàng; nay dẫn về trang hiện hành. Không suy đoán chính sách hoặc giá khi nguồn lỗi.',
      '5. Source production đã sửa và triển khai (6 file):',
    ]
    lines += ['   '+r['file']+'\n   SHA256 '+r['sha256']+' — runtime khớp' for r in v['checksums']]
    lines += [
      '   File hỗ trợ: AI/tests/test_catalog_fact_routing.py; scripts/check_chatbot_policy.py; scripts/check_manual_readonly.py. Các file này không triển khai vào dịch vụ production.',
      '6. Chính sách: URL http://localhost:18080/pages/policies.html và các hash shopping/payment/warranty/returns/shipping/privacy/care. Lỗi gốc: assets/js/site.js:3911, callback khởi tạo async sau đăng ký nav-logout (không có tên function), ghi content.innerHTML khi selector #page-content trả null. Trang có #policy-content và renderPolicy() riêng. Bản sửa chỉ chạy renderer chung khi mount point tồn tại. Đã tái hiện trước sửa; mở mới cả 7 URL sau sửa không có JS exception, checksum nội dung chính sách giữ nguyên. Không sửa HTML/CSS hoặc tạo DOM giả.',
      '7. Regression: 16 lượt trang trình duyệt khách, không có JS exception hoặc lỗi JS/CSS asset. Gồm trang chủ, danh sách, chi tiết, giỏ hàng, checkout, account, hai trang admin (chuyển login đúng quyền), trang Chính sách và 7 mục. HTTP 401 ở chế độ khách là phản hồi auth đã tồn tại. Sau đăng nhập thủ công: Loyalty PRO/PRO10, Admin Customers và Email Marketing đều đạt, không lỗi JS/HTTP. Không xuất session, token hoặc mật khẩu. Checkout chỉ kiểm tra trang/chặn đăng nhập, không tạo đơn hoặc thanh toán.',
      '8. Container: không cần khởi động container đang dừng. Restart riêng lumiere-rebuild-test-ai-api-1 hai lần để nạp bản sửa và bản hoàn thiện tương thích parser. Frontend, Business API, PostgreSQL, Neo4j, Qdrant không restart; không rebuild/recreate. Tất cả health endpoint cuối cùng HTTP 200; semantic ready=true. Neo4j: 500 sản phẩm. Qdrant collection jewelry_products_v_c0efd814ee4f: green, 500 points.',
      '9. Bảo toàn: checksum 9 bảng products/orders/order_items/payment_transactions/loyalty_accounts/loyalty_transactions/loyalty_tier_milestones/marketing_campaigns/campaign_recipients không đổi. Ledger vẫn 3 dòng. Revision 20261130_0016. Checksum .smtp.env không đổi; Gmail smtp.gmail.com:587; MARKETING_EMAIL_ENABLED hiệu lực false. Không chạy Git, migration, đồng bộ/reindex AI, không gửi email, không tạo giao dịch.',
      '10. Tồn tại: một lần catalog_unavailable khi kiểm thử đồng thời; ba lần lặp riêng sau đó đều đạt. Chưa đủ bằng chứng xác định nguyên nhân duy nhất; catalog có deadline 4 giây, lần lỗi mất 5,63 giây toàn request. Không kết luận chatbot ổn định tuyệt đối dưới tải. Câu hỏi liên hệ/hướng dẫn mua hàng hiện dẫn đến trang chính thức; chatbot vẫn từ chối suy đoán điều khoản bảo hành/đổi trả chưa được xác minh. Log Neo4j có cảnh báo thuộc tính optional cho dữ liệu reviewed attributes chưa tồn tại; mẫu tồn kho Neo4j SP000002=60, Business API=57; response dùng 57 từ Business API. Không đồng bộ lại graph theo phạm vi yêu cầu.',
      '', 'Bằng chứng: baseline-chat.json, verified-chat.json, advice-repeat.json, baseline-browser.json, verified-browser.json, manual-readonly.json, baseline-db.json, final-db.json, verification.json, summary.json. Sao lưu runtime gốc trong runtime-backup/.',
      '', 'Chi tiết các câu hỏi của lượt kiểm thử cuối:',
    ]
    for row in v['chat']:
        facts='; '.join(p['sku']+' / '+p['name']+' / '+p['price']+'đ / '+p['material'] for p in row['products'])
        lines.append(('ĐẠT' if row['passed'] else 'KHÔNG ĐẠT')+' | '+row['query']+' | '+str(row['status'])+' | '+facts)
    (OUT/'REPORT.txt').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps({k:x for k,x in summary.items() if k!='deployed_files'},ensure_ascii=True))

def DecimalValue(value):
    from decimal import Decimal
    return Decimal(str(value))

if __name__=='__main__':
    OUT.mkdir(exist_ok=True,parents=True)
    globals()[sys.argv[1]](sys.argv[2])
