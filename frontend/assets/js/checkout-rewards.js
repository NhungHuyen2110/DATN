import {icon, number, money, styles, phase2} from './customer-loyalty.js?v=20261130p2';

export async function checkoutRewards({host, state, busy, phase1Summary, customer}) {
  styles();
  const form = document.getElementById('checkout-form');
  const submit = document.getElementById('checkout-submit');
  const $ = selector => host.querySelector(selector);
  host.innerHTML = `<div class="checkout-reward-heading"><h3>${icon('gift')} Sử dụng điểm thưởng</h3><span data-balance>—</span></div><p>Điểm có thể sử dụng cho đơn hàng này</p><div class="checkout-reward-action"><div><strong data-maximum>—</strong><span data-value>—</span></div><button class="button button-outline" data-apply type="button" disabled>Áp dụng</button></div><p class="loyalty-muted">1 điểm = 100 đ. Giảm tối đa 20% tiền hàng sau mã giảm giá.</p><p data-status role="status" aria-live="polite">Đang kiểm tra điểm thưởng…</p><button class="button button-outline" data-retry type="button" hidden>Thử lại</button>`;
  const status = $('[data-status]'), apply = $('[data-apply]');
  let supported = null, quote = null, redeemed = 0, sequence = 0, pending = false, failure = null, notice = '';
  const snapshot = () => JSON.stringify(state());
  const totals = q => JSON.stringify(['subtotal_vnd','coupon_discount_vnd','points_discount_vnd','shipping_vnd','total_vnd','redeemed_points','earned_points','available_points','max_usable_points'].map(k => String(q[k])));
  const message = text => { status.textContent = text; };
  const payload = points => ({...(state().buy_now ? {buy_now:state().buy_now}:{cart_item_ids:state().cart_item_ids}),...(state().coupon_code ? {coupon_code:state().coupon_code}:{}),redeemed_points:points});
  function controls() {
    submit.disabled = busy() || pending || failure != null || supported === null;
    apply.disabled = busy() || pending || supported !== true || failure != null || !quote || (!redeemed && quote.max_usable_points < 1);
    apply.textContent = redeemed ? 'Hủy':'Áp dụng';
    $('[data-retry]').hidden = !failure;
    host.setAttribute('aria-busy',String(pending));
  }
  function clearTotals() {
    for (const id of ['checkout-total','checkout-loyalty-points']) document.getElementById(id).textContent = '—';
    document.getElementById('checkout-points-row').hidden = true;
  }
  function draw(q) {
    const ids = {'checkout-subtotal':'subtotal_vnd','checkout-discount':'coupon_discount_vnd','checkout-shipping':'shipping_vnd','checkout-total':'total_vnd','checkout-points-discount':'points_discount_vnd'};
    for (const [id,key] of Object.entries(ids)) document.getElementById(id).textContent = (id.includes('discount') ? '−':'') + money(q[key]);
    document.getElementById('checkout-shipping').textContent = Number(q.shipping_vnd) === 0 ? 'Miễn phí' : money(q.shipping_vnd);
    document.getElementById('checkout-loyalty-points').textContent = number(q.earned_points);
    document.getElementById('checkout-points-row').hidden = !(q.redeemed_points > 0);
    document.getElementById('checkout-points-count').textContent = number(q.redeemed_points);
    $('[data-balance]').textContent = number(q.available_points) + ' điểm';
    $('[data-maximum]').textContent = number(q.max_usable_points) + ' điểm';
    $('[data-value]').textContent = '−' + money(q.max_usable_points * 100);
  }
  async function fetchQuote(points, version, stamp) {
    const q = await window.LUMIERE_API.request('/checkout/quote',{method:'POST',body:JSON.stringify(payload(points)),signal:AbortSignal.timeout(15000)});
    if (version !== sequence || stamp !== snapshot() || !host.isConnected) return null;
    for (const key of ['subtotal_vnd','coupon_discount_vnd','points_discount_vnd','shipping_vnd','total_vnd','redeemed_points','earned_points','available_points','max_usable_points']) {
      if (q[key] == null || !Number.isFinite(Number(q[key])) || Number(q[key]) < 0) throw Error('Báo giá điểm thưởng không hợp lệ.');
    }
    if (q.redeemed_points !== points) throw Error('Số điểm báo giá không khớp. Vui lòng áp dụng lại.');
    return q;
  }
  async function refresh({keep = false, preparing = false} = {}) {
    if (supported === false) { phase1Summary(); controls(); return {}; }
    if (supported !== true) throw Error('Chưa xác minh được điểm thưởng. Vui lòng thử lại.');
    const version = ++sequence, stamp = snapshot(), previous = quote;
    const removed = !keep && redeemed > 0;
    if (removed) notice = 'Thông tin đơn hàng đã thay đổi. Đã bỏ điểm thưởng; vui lòng áp dụng lại.';
    if (!keep) redeemed = 0;
    const points = redeemed;
    pending = true; failure = null; quote = null; clearTotals(); controls();
    message('Đang xác minh báo giá…');
    try {
      const q = await fetchQuote(points,version,stamp);
      if (!q) throw Error('Thông tin đơn hàng đã thay đổi. Vui lòng kiểm tra báo giá mới.');
      if (preparing && previous && totals(previous) !== totals(q)) {
        redeemed = 0;
        throw Error('Báo giá hoặc số dư điểm đã thay đổi. Vui lòng thử lại báo giá và xác nhận lại trước khi đặt hàng.');
      }
      quote = q; draw(q);
      status.classList.toggle('loyalty-positive',points > 0);
      message(points ? `Đã áp dụng ${number(points)} điểm thưởng` : notice || (q.available_points < 1 ? 'Bạn chưa có điểm thưởng khả dụng.' : q.max_usable_points < 1 ? 'Đơn hàng chưa đủ điều kiện sử dụng điểm.' : 'Bạn có thể áp dụng điểm thưởng cho đơn hàng này.'));
      return {redeemed_points:points};
    } catch(e) {
      if (version === sequence) { failure = e; quote = null; clearTotals(); message('Chưa xác minh được báo giá. ' + e.message); }
      throw e;
    } finally { if (version === sequence) { pending = false; controls(); } }
  }
  async function initialize() {
    pending = true; failure = null; controls();
    if (!customer) {
      supported = false; pending = false; message('Đăng nhập bằng tài khoản khách hàng để sử dụng điểm thưởng.'); controls(); return;
    }
    try {
      supported = await phase2(); pending = false;
      if (!host.isConnected) return;
      if (!supported) { message('Đổi điểm thưởng hiện chưa khả dụng. Bạn vẫn có thể đặt hàng bình thường.'); phase1Summary(); controls(); return; }
      await refresh();
    } catch(e) { pending = false; failure = e; message(e.message); controls(); }
  }
  apply.onclick = async () => {
    if (pending || busy() || !quote) return;
    if (redeemed) { notice = 'Đã hủy áp dụng điểm thưởng.'; redeemed = 0; await refresh().catch(() => {}); return; }
    notice = '';
    redeemed = quote.max_usable_points;
    await refresh({keep:true}).catch(() => { redeemed = 0; });
  };
  $('[data-retry]').onclick = () => supported === true ? refresh().catch(() => {}) : initialize();
  let editTimer;
  function changed() {
    if (supported !== true) return;
    const removed = redeemed > 0;
    if (removed) notice = 'Thông tin đơn hàng đã thay đổi. Đã bỏ điểm thưởng; vui lòng áp dụng lại.';
    ++sequence; quote = null; redeemed = 0; pending = true; failure = null; clearTotals(); controls();
    message(removed ? 'Thông tin đơn hàng đã thay đổi. Đã bỏ điểm thưởng; vui lòng áp dụng lại.' : 'Đang cập nhật báo giá…');
    clearTimeout(editTimer);
    editTimer = setTimeout(() => { if (host.isConnected) refresh().catch(() => {}); },300);
  }
  for (const input of form.querySelectorAll('input:not([type="radio"])')) input.addEventListener('input',changed);
  form.addEventListener('change',event => { if (event.target.name === 'payment-method') changed(); });
  // Any result from an older render is discarded by host.isConnected and sequence.
  await initialize();
  return {
    refresh: () => supported === true ? refresh().catch(() => {}) : Promise.resolve(),
    sync: () => { if (supported === true) { if (quote) draw(quote); else clearTotals(); } controls(); },
    prepare: async () => {
      if (pending || failure || supported === null) throw Error('Báo giá chưa sẵn sàng. Vui lòng kiểm tra và thử lại.');
      return refresh({keep:true,preparing:true});
    }
  };
}
