"""One browser worker against real APIs and an isolated memory database only.

Uses the existing local Playwright package/system Chrome; downloads nothing.
Artifacts go to the OS temporary directory. No live service is contacted.
"""
import os
from pathlib import Path
import socket
import sys
import tempfile
from threading import Thread
import time
from unittest.mock import patch
import sqlalchemy as sa

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'backend/tests'))
sys.path.append(str(ROOT / '.local-tmp/browser-python'))


def main():
    os.environ.update(POSTGRES_DB='offline_test', POSTGRES_PASSWORD='unused', LUMIERE_LOAD_DOTENV='false')
    original = sa.engine.Engine.connect
    def memory_only(engine, *args, **kwargs):
        if engine.dialect.name != 'sqlite' or engine.url.database != ':memory:':
            raise AssertionError('Browser tests allow only isolated memory SQLite')
        return original(engine, *args, **kwargs)
    with patch.object(sa.engine.Engine, 'connect', memory_only), patch('dotenv.load_dotenv'):
        from test_loyalty_marketing import LoyaltyMarketingTests
        from playwright.sync_api import sync_playwright, expect
        import uvicorn
        case = LoyaltyMarketingTests()
        case.setUpClass(); case.setUp()
        server = None
        try:
            ident = case.prepare_order()
            case.set_order(ident, 'delivered', 'paid')
            case.add()
            sock = socket.socket(); sock.bind(('127.0.0.1', 0)); sock.listen()
            port = sock.getsockname()[1]
            base = f'http://127.0.0.1:{port}'
            server = uvicorn.Server(uvicorn.Config(case.app, log_level='error', lifespan='off'))
            thread = Thread(target=lambda: server.run(sockets=[sock]), daemon=True); thread.start()
            deadline = time.monotonic() + 10
            while not server.started:
                if time.monotonic() > deadline: raise RuntimeError('Test server startup timed out')
                time.sleep(.05)
            output = Path(tempfile.gettempdir()) / 'lumiere-loyalty-browser'
            output.mkdir(exist_ok=True)
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe',headless=True)
                context = browser.new_context()
                context.add_init_script(f'window.LUMIERE_API_BASE={base!r}; window.LUMIERE_AI_BASE={base!r};')
                context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base + '/') else route.abort())
                context.add_cookies([dict(name='lumiere_session',value='test-token',url=base)])
                page = context.new_page(); errors=[]; page.on('pageerror',lambda e: errors.append(str(e)))
                for width in (1440,390):
                    page.set_viewport_size(dict(width=width,height=1000))
                    page.goto(base+'/pages/account.html')
                    expect(page.locator('.loyalty-panel')).to_contain_text('450')
                    expect(page.locator('[data-history]')).to_contain_text('Tích điểm')
                    if page.locator('[data-consent]').is_checked():
                        page.locator('[data-consent]').uncheck()
                        expect(page.locator('[data-consent]')).to_be_enabled()
                    page.locator('[data-consent]').check()
                    expect(page.locator('[data-preference-status]')).to_contain_text('Đã lưu')
                    page.screenshot(path=str(output/f'account-{width}.png'),full_page=True)
                    page.goto(base+f'/pages/order-detail.html?id={ident}')
                    expect(page.locator('.customer-order-summary')).to_contain_text('Đã tích lũy 450 điểm')
                    page.goto(base+'/pages/checkout.html')
                    expect(page.locator('#checkout-loyalty-points')).to_have_text('500')
                    page.screenshot(path=str(output/f'checkout-{width}.png'),full_page=True)
                context.add_cookies([dict(name='lumiere_session',value='admin-token',url=base)])
                for width in (1440,390):
                    page.set_viewport_size(dict(width=width,height=1000))
                    page.goto(base+'/pages/admin/customers.html')
                    expect(page.locator('#customer-tier')).to_be_visible()
                    page.locator('#customer-tier').select_option('pro')
                    expect(page.locator('.customer-empty')).to_be_visible()
                    page.locator('#customer-tier').select_option('member')
                    expect(page.locator('.loyalty-panel')).to_contain_text('Chiến dịch khuyến mãi')
                    page.locator('[data-create]').click()
                    dialog=page.locator('.loyalty-dialog')
                    dialog.locator('[name=campaign_name]').fill(f'Browser {width}')
                    dialog.locator('[name=target_tier]').select_option('member')
                    dialog.locator('[name=coupon_id]').select_option('1')
                    dialog.locator('[name=subject]').fill('Ưu đãi')
                    dialog.locator('[name=content]').fill('Chào bạn')
                    dialog.locator('form button').click()
                    expect(dialog.locator('[data-preview]')).to_contain_text('Số người đủ điều kiện:')
                    page.screenshot(path=str(output/f'campaign-{width}.png'),full_page=True)
                    dialog.locator('[data-close]').click()
                page.goto(base+'/pages/admin/coupons.html')
                page.locator('#coupon-create').click()
                expect(page.locator('[name=target_tier]')).to_be_visible()
                page.locator('[name=target_tier]').select_option('vip')
                page.locator('.pe-close').click()
                from app.models import MarketingCampaign, CampaignRecipient
                with sa.orm.Session(case.engine) as db, db.begin():
                    for state in ('pending','sending','sent','failed','unknown'):
                        campaign=MarketingCampaign(campaign_name=f'Status {state}',target_tier='member',coupon_id=1,
                            subject='Status fixture',content='Never sent',status='queued',created_by=3)
                        db.add(campaign); db.flush()
                        db.add(CampaignRecipient(campaign_id=campaign.id,user_id=1,delivery_status=state,
                            attempt_count=0 if state=='pending' else 1))
                page.goto(base+'/pages/admin/customers.html')
                panel=page.locator('.loyalty-panel')
                for state in ('queued','pending','sending','sent','failed','unknown'):
                    expect(panel).to_contain_text(f'({state})')
                panel.locator('tr').filter(has_text='Status sending').locator('button').click()
                dialog=page.locator('.loyalty-dialog')
                expect(dialog).to_contain_text('Đang gửi: 1')
                expect(dialog).to_contain_text('Chưa rõ: 0')
                dialog.locator('[data-close]').click()
                assert not errors, errors
                browser.close()
            print(f'PASS: Customer/Admin desktop and mobile; artifacts: {output}')
        finally:
            if server: server.should_exit=True
            case.tearDown(); case.tearDownClass()


if __name__ == '__main__':
    main()
