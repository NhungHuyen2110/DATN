"""Real browser, synthetic API, no database writes or external requests."""
from copy import deepcopy
import difflib
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".local-tmp/browser-python"))
from playwright.sync_api import sync_playwright


def main():
    legacy_site = '--legacy-site' in sys.argv
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(ROOT / "frontend")))
    Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    initial = [dict(id=11, product=dict(id=1, sku="R1", name="Test Ring", stock=8),
                    quantity=1, unit_price_vnd="100000", line_total_vnd="100000", in_stock=True),
               dict(id=22, product=dict(id=2, sku="R2", name="Test Necklace", stock=8),
                    quantity=1, unit_price_vnd="200000", line_total_vnd="200000", in_stock=True)]
    state = dict(items=deepcopy(initial), orders=[], deleted=[], user=1, fail=False)

    def cart():
        return dict(id=state["user"], items=state["items"], total_quantity=sum(i["quantity"] for i in state["items"]),
                    subtotal_vnd=str(sum(int(i["line_total_vnd"]) for i in state["items"])))

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe", headless=True)
        page = browser.new_page(viewport=dict(width=1440, height=1000))
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def route(r):
            url, method = r.request.url, r.request.method
            if legacy_site and url.endswith('/assets/js/site.js'):
                old = ROOT / '.local-tmp/product-visibility-deploy/20261129-cbe0a65853/runtime-before/frontend/assets/js/site.js'
                return r.fulfill(content_type='text/javascript', body=old.read_bytes())
            if url.endswith("/auth/me"):
                return r.fulfill(json=dict(id=state["user"], role="customer", full_name="Test Customer", email="test@example.com"))
            if "/products?" in url:
                return r.fulfill(json=dict(items=[dict(id=i["product"]["id"], name=i["product"]["name"],
                    sku=i["product"]["sku"], price_vnd=i["unit_price_vnd"], stock=8) for i in initial], total=2))
            if url.endswith("/cart"):
                return r.fulfill(json=cart())
            if "/cart/items/" in url:
                ident = int(url.rsplit("/", 1)[1])
                if method == "DELETE":
                    state["deleted"].append(ident)
                    state["items"] = [i for i in state["items"] if i["id"] != ident]
                else:
                    item = next(i for i in state["items"] if i["id"] == ident)
                    item["quantity"] = r.request.post_data_json["quantity"]
                    item["line_total_vnd"] = str(item["quantity"] * int(item["unit_price_vnd"]))
                return r.fulfill(json=cart())
            if url.endswith("/checkout/payment-methods"):
                return r.fulfill(json=dict(cod=dict(enabled=True), sepay=dict(enabled=True),
                    shipping=dict(flat_fee_vnd="30000", free_from_vnd="500000")))
            if url.endswith("/checkout/coupon/validate"):
                data = r.request.post_data_json
                assert data["cart_item_ids"] == [11]
                return r.fulfill(json=dict(valid=True, coupon_code="SAVE10", subtotal_vnd="100000",
                    discount_vnd="10000", total_vnd="120000"))
            if url.endswith("/orders") and method == "POST":
                data = r.request.post_data_json
                state["orders"].append(data)
                if state["fail"]:
                    return r.fulfill(status=409, json=dict(detail="Synthetic stock conflict"))
                ids = data.get("cart_item_ids", [i["id"] for i in state["items"]])
                state["items"] = [i for i in state["items"] if i["id"] not in ids]
                return r.fulfill(status=201, json=dict(id=7, code="LMTEST", status="pending", payment_status="unpaid"))
            if url.startswith(base):
                return r.continue_()
            return r.abort()

        page.route("**/*", route)

        def visit_cart():
            page.goto(base + "/pages/cart.html")
            page.locator("#cart-select-all").wait_for()

        def amount(selector, expected):
            page.wait_for_function("([s,n]) => document.querySelector(s).textContent.replace(/[^0-9]/g,'') === n", arg=[selector, str(expected)])

        def fill_order():
            page.locator("#recipient").fill("Test Customer")
            page.locator("#phone").fill("0912345678")
            page.locator("#address").fill("123 Test Street")
            page.locator("#province").fill("Test City")

        visit_cart()
        shell, footer = page.locator("#site-shell").inner_html(), page.locator("#site-footer").inner_html()
        assert page.locator("[data-select-item]:checked").count() == 2
        amount("#cart-total", 330000)
        page.locator('[data-select-item="22"]').uncheck()
        amount("#cart-subtotal", 100000)
        assert page.locator("#cart-select-all").evaluate("e=>e.indeterminate")
        page.locator('[data-inc="11"]').click()
        amount("#cart-subtotal", 200000)
        assert page.locator('[data-select-item="22"]').is_checked() is False
        assert page.locator("#cart-checkout").is_enabled()
        page.locator('[data-inc="22"]').click()
        page.wait_for_function("document.querySelector('[data-inc=\"22\"]').previousElementSibling.textContent === '2'")
        amount("#cart-subtotal", 200000)
        page.locator('[data-select-item="11"]').uncheck()
        amount("#cart-total", 0)
        amount("#cart-shipping", 0)
        assert page.locator("#cart-checkout").is_disabled()
        assert "Vui lòng chọn sản phẩm" in page.locator("#page-content").inner_text()
        page.locator('[data-select-item="22"]').check()
        amount("#cart-subtotal", 400000)
        page.locator("#cart-select-all").check()
        amount("#cart-total", 600000)
        page.locator("#cart-select-all").uncheck()
        assert page.locator("#cart-delete-selected").is_disabled()
        page.reload()
        page.locator("#cart-select-all").wait_for()
        assert page.locator("[data-select-item]:checked").count() == 0
        page.locator('[data-select-item="11"]').check()
        artifacts = ROOT / ".local-tmp/cart-selection-qa"
        artifacts.mkdir(exist_ok=True)
        for width in (1440, 820, 390, 320):
            page.set_viewport_size(dict(width=width, height=1000))
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            if width == 1440:
                assert page.locator(".summary-card").bounding_box()["x"] > page.locator(".cart-items-panel").bounding_box()["x"]
            page.screenshot(path=str(artifacts / f"cart-{width}.png"), full_page=True)
        actual_shell = page.locator("#site-shell").inner_html().replace(' style=""', '')
        assert actual_shell == shell.replace(' style=""', ''), "\n".join(difflib.unified_diff(shell.splitlines(), actual_shell.splitlines()))
        assert page.locator("#site-footer").inner_html() == footer
        page.set_viewport_size(dict(width=1440, height=1000))
        page.locator("#cart-checkout").click()
        page.locator("#checkout-form").wait_for()
        assert page.locator(".checkout-item").count() == 1
        assert "Test Ring" in page.locator(".checkout-item").inner_text()
        amount("#checkout-subtotal", 200000)
        page.goto(base + "/pages/cart.html")
        page.locator("#cart-select-all").wait_for()
        assert page.locator(".list-row").count() == 2
        # Single delete and both cancel/accept paths of bulk confirmation.
        page.locator('[data-remove="22"]').click()
        page.wait_for_function("document.querySelectorAll('.list-row').length === 1")
        page.once("dialog", lambda d: d.dismiss())
        page.locator("#cart-delete-selected").click()
        assert len(state["items"]) == 1
        page.once("dialog", lambda d: d.accept())
        page.locator("#cart-delete-selected").click()
        page.wait_for_function("document.querySelectorAll('.list-row').length === 0")
        assert state["deleted"] == [22, 11]
        state["items"] = deepcopy(initial)
        page.evaluate("sessionStorage.clear()")
        visit_cart()
        page.once("dialog", lambda d: d.accept())
        page.locator("#cart-delete-selected").click()
        page.wait_for_function("document.querySelectorAll('.list-row').length === 0")
        assert state["deleted"][-2:] == [11, 22]
        state["items"] = deepcopy(initial)
        page.evaluate("sessionStorage.clear()")
        visit_cart()
        page.locator('[data-select-item="22"]').uncheck()
        # Different account must get its own default selection.
        state["user"] = 2
        visit_cart()
        assert page.locator("[data-select-item]:checked").count() == 2
        state["user"] = 1
        visit_cart()
        assert page.locator("[data-select-item]:checked").count() == 1
        page.locator("#cart-checkout").click()
        page.locator("#checkout-form").wait_for()
        fill_order()
        # Stale quantities must be rejected before the create-order request.
        state["items"][0]["quantity"] = 2
        page.once("dialog", lambda d: d.accept())
        page.locator('#checkout-form button[type="submit"]').click()
        page.wait_for_function("!document.querySelector('#checkout-form button[type=submit]').disabled")
        assert state["orders"] == []
        state["items"] = deepcopy(initial)
        state["fail"] = True
        page.once("dialog", lambda d: d.accept())
        page.locator('#checkout-form button[type="submit"]').click()
        page.wait_for_function("!document.querySelector('#checkout-form button[type=submit]').disabled")
        assert len(state["items"]) == 2
        state["fail"] = False
        page.locator("#coupon-code").fill("SAVE10")
        page.locator("#coupon-validate").click()
        amount("#checkout-total", 120000)
        page.locator('#checkout-form button[type="submit"]').click()
        page.locator(".order-success").wait_for()
        assert state["orders"][-1]["cart_item_ids"] == [11]
        assert state["orders"][-1]["coupon_code"] == "SAVE10"
        assert [i["id"] for i in state["items"]] == [22]
        visit_cart()
        assert page.locator(".list-row").count() == 1
        # Second-row selective VietQR and double-submit protection.
        state["items"] = deepcopy(initial)
        page.evaluate("sessionStorage.clear()")
        visit_cart()
        page.locator('[data-select-item="11"]').uncheck()
        page.locator("#cart-checkout").click()
        page.locator("#checkout-form").wait_for()
        fill_order()
        page.locator("#payment-method").select_option("sepay")
        previous = len(state["orders"])
        page.evaluate("() => { const f=document.querySelector('#checkout-form'); f.dispatchEvent(new Event('submit',{cancelable:true})); f.dispatchEvent(new Event('submit',{cancelable:true})); }")
        page.wait_for_url("**/payment.html?id=7")
        assert len(state["orders"]) == previous + 1
        assert state["orders"][-1]["cart_item_ids"] == [22]
        assert [i["id"] for i in state["items"]] == [11]
        # Missing selected row cannot fall back to the remaining cart.
        page.goto(base + "/pages/checkout.html?selection=cart")
        page.locator(".empty-panel").wait_for()
        assert page.locator("#checkout-form").count() == 0
        # The existing direct checkout / Buy Now contract remains whole-cart.
        page.goto(base + "/pages/checkout.html")
        page.locator("#checkout-form").wait_for()
        assert page.locator(".checkout-item").count() == 1
        # Hidden rows remain removable while other selected rows can still checkout.
        state['items'] = deepcopy(initial)
        state['items'][0]['product']['is_visible'] = False
        state['items'][0]['in_stock'] = False
        page.evaluate('sessionStorage.clear()')
        visit_cart()
        assert page.locator('[data-select-item="11"]').is_disabled()
        if legacy_site:
            assert page.locator('[data-inc="11"]').is_enabled()
            assert page.get_by_text('Sản phẩm không còn khả dụng.', exact=True).count() == 0
            print('CONFIRMED legacy limitation: hidden selection disabled, increase enabled, generic stock message', flush=True)
        else:
            assert page.locator('[data-inc="11"]').is_disabled()
            assert page.get_by_text('Sản phẩm không còn khả dụng.', exact=True).is_visible()
        assert page.locator('[data-select-item="22"]').is_checked()
        amount('#cart-subtotal', 200000)
        page.locator('[data-remove="11"]').click()
        page.wait_for_function("!document.querySelector('[data-select-item=\"11\"]')")
        assert [item['id'] for item in state['items']] == [22]
        assert not errors, errors
        browser.close()
    server.shutdown()
    print(f"PASS ({'legacy site.js' if legacy_site else 'new site.js'}): selection, quantities, deletion, account isolation, summaries, COD, VietQR, stale/failure/duplicate guards, 1440/820/390/320 layouts")


if __name__ == "__main__":
    main()
