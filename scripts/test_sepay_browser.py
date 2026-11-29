"""Headless Chrome checks of the actual payment page with synthetic API responses."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".local-tmp/browser-python"))
from playwright.sync_api import sync_playwright


def main():
    class QuietHandler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(ROOT / "frontend")))
    Thread(target=server.serve_forever, daemon=True).start()
    now = datetime.now(timezone.utc)
    fixture = dict(order_id=1, order_code="LMTEST", payment_status="unpaid", state="pending", can_retry=True,
        bank="VietinBank", account_number="1234567890", account_name="TEST ACCOUNT",
        transfer_content="SEVQR LM1X123456789ABC", server_time=now.isoformat(),
        transaction=dict(amount_vnd="150000", expires_at=(now + timedelta(minutes=15)).isoformat()),
        qr_url="https://vietqr.app/img?acc=1234567890&bank=VietinBank&amount=150000&des=SEVQR%20LM1X123456789ABC")
    state = {"fixture": fixture, "calls": 0, "actions": [], "orders": []}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe", headless=True)
        context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        def route(request):
            url = request.request.url
            if "/orders/1/payments/sepay" in url:
                state["calls"] += 1
                if request.request.method == "POST":
                    state["actions"].append(url.rsplit("/", 1)[-1])
                return request.fulfill(json=state["fixture"])
            if "/auth/me" in url:
                return request.fulfill(json={"id": 1, "role": "customer", "full_name": "Test Customer", "email": "test@example.com"})
            if "/products?" in url:
                return request.fulfill(json={"items": [{"id": 1, "name": "Test Ring", "sku": "TEST1", "price_vnd": "150000", "stock": 5}], "total": 1})
            if url.endswith("/cart"):
                return request.fulfill(json={"items": [{"id": 1, "product": {"id": 1}, "quantity": 1,
                    "unit_price_vnd": "150000", "line_total_vnd": "150000"}], "total_quantity": 1, "subtotal_vnd": "150000"})
            if url.endswith("/checkout/payment-methods"):
                return request.fulfill(json={"cod": {"enabled": True}, "sepay": {"enabled": True},
                    "shipping": {"flat_fee_vnd": "0", "free_from_vnd": "0"}})
            if url.endswith("/orders") and request.request.method == "POST":
                state["orders"].append(request.request.post_data_json)
                return request.fulfill(status=201, json={"id": 1, "code": "LMTEST", "status": "pending", "payment_status": "unpaid"})
            if url.startswith("http://127.0.0.1:" + str(server.server_port)):
                return request.continue_()
            return request.abort()  # No QR provider, bank, chatbot or other external network access.
        page.route("**/*", route)
        address = f"http://127.0.0.1:{server.server_port}/pages/payment.html?id=1"
        page.goto(address)
        page.locator("#payment-order").wait_for()
        page.wait_for_function("document.getElementById('payment-order').textContent === 'LMTEST'")
        assert page.locator("#site-shell").inner_text().strip()
        assert page.locator("#site-footer").inner_text().strip()
        assert page.locator("#payment-content").inner_text() == fixture["transfer_content"]
        page.locator('[data-copy="account_number"]').click()
        assert page.evaluate("navigator.clipboard.readText()") == "1234567890"
        artifacts = ROOT / ".local-tmp/sepay-qa"
        artifacts.mkdir(exist_ok=True)
        page.screenshot(path=str(artifacts / "payment-desktop.png"), full_page=True)
        state["fixture"] = dict(fixture, state="succeeded", payment_status="paid", qr_url=None)
        page.wait_for_function("document.getElementById('payment-state').textContent.includes('thành công')")
        count = state["calls"]
        page.wait_for_timeout(3400)
        assert state["calls"] == count, "Polling must stop after success"
        assert not page.locator("#payment-qr").is_visible()
        state["fixture"] = dict(fixture, state="expired", qr_url=None)
        page.reload()
        page.locator("#payment-retry").wait_for(state="visible")
        state["fixture"] = dict(fixture)
        page.locator("#payment-retry").click()
        page.locator("#payment-cancel").wait_for(state="visible")
        state["fixture"] = dict(fixture, state="cancelled", qr_url=None)
        page.locator("#payment-cancel").click()
        page.wait_for_function("document.getElementById('payment-state').textContent.includes('Đã hủy')")
        assert state["actions"] == ["retry", "cancel"]
        state["fixture"] = deepcopy(fixture)
        page.set_viewport_size({"width": 390, "height": 844})
        page.reload()
        page.locator("#payment-cancel").wait_for(state="visible")
        page.screenshot(path=str(artifacts / "payment-mobile.png"), full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Payment must fit mobile viewport"
        page.goto(f"http://127.0.0.1:{server.server_port}/pages/orders.html")
        count = state["calls"]
        page.wait_for_timeout(3400)
        assert state["calls"] == count, "Polling must stop on navigation"
        page.goto(f"http://127.0.0.1:{server.server_port}/pages/checkout.html")
        page.locator("#payment-method").wait_for()
        assert page.locator('#payment-method option[value="vnpay"]').count() == 0
        for field, value in {"recipient": "Test Customer", "phone": "0912345678", "address": "123 Test Street", "province": "Test City"}.items():
            page.locator("#" + field).fill(value)
        page.select_option("#payment-method", "sepay")
        page.locator('#checkout-form button[type="submit"]').click()
        page.wait_for_url("**/payment.html?id=1")
        assert state["orders"][-1]["payment_method"] == "sepay"
        assert "total_vnd" not in state["orders"][-1]
        # COD still uses the existing inline order confirmation.
        page.goto(f"http://127.0.0.1:{server.server_port}/pages/checkout.html")
        page.locator("#payment-method").wait_for()
        for field, value in {"recipient": "Test Customer", "phone": "0912345678", "address": "123 Test Street", "province": "Test City"}.items():
            page.locator("#" + field).fill(value)
        page.select_option("#payment-method", "cod")
        page.locator('#checkout-form button[type="submit"]').click()
        page.wait_for_function("document.getElementById('page-content').textContent.includes('LMTEST')")
        assert state["orders"][-1]["payment_method"] == "cod"
        assert "/checkout.html" in page.url
        assert not errors, errors
        browser.close()
    server.shutdown()
    print(json.dumps({"passed": True, "checks": ["shared shell", "copy account", "poll success", "stop polling", "restore on reload", "retry", "cancel", "mobile", "navigation cleanup", "checkout VietQR", "checkout COD"], "real_money": False}))


if __name__ == "__main__":
    main()
