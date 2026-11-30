"""Local browser acceptance; absent email only, reset submission intercepted."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.local-tmp/browser-python'))
from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--candidate', action='store_true')
    candidate = parser.parse_args().candidate
    out = ROOT / '.local-tmp/password-reset-local'
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='msedge', headless=True)
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        if candidate:
            for name in ('site.js', 'forgot-password-flow.js'):
                source = (ROOT / 'frontend/assets/js' / name).read_text(encoding='utf-8')
                page.route('**/assets/js/' + name, lambda route, request, body=source: route.fulfill(content_type='application/javascript', body=body))
        page.goto('http://localhost:18080/pages/forgot-password.html')
        page.locator('#forgot-demo[data-reset-ready="true"]').wait_for()
        note = page.locator('.demo-note').inner_text()
        assert '15 phút' in note
        assert 'chưa được kích hoạt' not in note
        page.locator('#email').fill('reset-probe-never-registered@example.com')
        with page.expect_response('**/api/auth/forgot-password') as response:
            page.locator('#forgot-demo').click()
        page.wait_for_function("document.querySelector('#forgot-password-result').textContent.length > 0")
        assert response.value.status == 200
        feedback = page.locator('#forgot-password-result').inner_text()
        assert feedback == response.value.json()['message']
        assert 'liên hệ' not in feedback.lower()
        if not candidate:
            assert 'thư rác' in feedback
        assert page.evaluate('window.LUMIERE_API.base') == 'http://localhost:18080/api'
        page.screenshot(path=str(out / ('candidate.png' if candidate else 'after.png')), full_page=True)
        # Network error cannot appear as a successful request.
        page.route('**/api/auth/forgot-password', lambda route: route.fulfill(status=503, content_type='application/json', body='{}'))
        page.locator('#forgot-demo').click()
        page.wait_for_function("document.querySelector('#forgot-password-result').textContent.includes('Không thể')")
        page.locator('#forgot-demo:not([disabled])').wait_for()
        # Verify real reset page at the trusted origin with an intercepted request.
        page.route('**/api/auth/reset-password', lambda route: route.fulfill(status=200, content_type='application/json', body='{"success":true}'))
        page.goto('http://localhost:18080/pages/reset-password.html?token=' + 't' * 43)
        page.locator('#new-password').fill('Fixture-only-password-123!')
        page.locator('#confirm-password').fill('Fixture-only-password-123!')
        with page.expect_request('**/api/auth/reset-password') as reset_request:
            page.locator('#reset-form button').click()
        assert reset_request.value.post_data_json['token'] == 't' * 43
        page.wait_for_function("document.querySelector('#feedback').textContent.includes('thành công')")
        assert '?' not in page.url
        assert not errors, errors
        result = {'candidate': candidate, 'forgot_api_status': 200, 'note': note,
            'feedback_matches_backend': True, 'feedback': feedback,
            'api_error_handled': True, 'reset_page_mock_submission': True,
            'page_errors': errors, 'live_password_resets': 0}
        (out / ('candidate-browser.json' if candidate else 'after-browser.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(result))
        browser.close()


if __name__ == '__main__':
    main()
