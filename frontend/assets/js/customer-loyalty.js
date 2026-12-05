const api = () => window.LUMIERE_API;
export const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export const number = value => value == null || !Number.isFinite(Number(value)) ? '—' : Number(value).toLocaleString('vi-VN');
export const money = value => value == null ? '—' : number(value) + ' đ';
const paths = {gift:'M3 8h18v4H3z M5 12v9h14v-9 M12 8v13 M12 8H8a3 3 0 1 1 3-3l1 3Zm0 0h4a3 3 0 1 0-3-3l-1 3Z',diamond:'m3 8 4-5h10l4 5-9 13L3 8Zm0 0h18M7 3l5 18L17 3',check:'m5 12 4 4L19 6',mail:'M3 5h18v14H3z m0 1 9 7 9-7',copy:'M9 8h12v13H9z M15 8V3H3v13h6',bank:'m3 8 9-5 9 5H3Zm2 3v7m7-7v7m7-7v7M3 21h18',cash:'M3 5h18v14H3z M8 12h.01M16 12h.01 M14 12a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z'};
export const icon = name => `<svg class="loyalty-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name] || paths.gift}"/></svg>`;
export function styles() {
  if (document.querySelector('[data-customer-loyalty-style]')) return;
  const link = document.createElement('link'); link.rel = 'stylesheet';
  link.href = new URL('../css/customer-loyalty.css?v=20261130ui2', import.meta.url); link.dataset.customerLoyaltyStyle = ''; document.head.append(link);
}
// Absence is established from the runtime's published contract, never from an arbitrary quote failure.
export async function phase2() {
  const schema = await api().request('/openapi.json', {signal: AbortSignal.timeout(15000)});
  if (!schema?.paths) throw Error('Chưa xác định được khả năng hỗ trợ điểm thưởng. Vui lòng thử lại.');
  return Boolean(schema.paths['/checkout/quote']?.post);
}
const request = (path, options = {}) => api().request(path, {...options, signal: AbortSignal.timeout(15000)});
const date = value => {
  if (!value) return '—';
  const d = new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z');
  return Number.isNaN(d.valueOf()) ? '—' : d.toLocaleString('vi-VN', {timeZone:'Asia/Ho_Chi_Minh'});
};
function retry(target, problem, run) {
  target.innerHTML = `<p role="alert">${esc(problem.message)}</p><button type="button" class="button button-outline">Thử lại</button>`;
  target.querySelector('button').onclick = run;
}
async function transactions(target) {
  let page = 1, revision = 0;
  async function draw() {
    const version = ++revision;
    target.setAttribute('aria-busy','true'); target.innerHTML = '<p role="status">Đang tải lịch sử điểm thưởng…</p>';
    try {
      const result = await request(`/loyalty/transactions?page=${page}&page_size=10`);
      if (version !== revision || !target.isConnected) return;
      const labels = {earn:'Tích điểm',redeem:'Sử dụng điểm',release:'Hoàn điểm',reversal:'Thu hồi điểm'};
      target.innerHTML = `<div class="loyalty-history-wrap"><table class="loyalty-history"><thead><tr><th>Giao dịch</th><th>Đơn hàng</th><th>Điểm</th><th>Thời gian</th></tr></thead><tbody>${result.items.map(r => `<tr><td data-label="Giao dịch">${icon(r.event_type === 'earn' ? 'diamond':'gift')}${esc(labels[r.event_type] || 'Điều chỉnh (' + r.event_type + ')')}</td><td data-label="Đơn hàng">${r.order_id == null ? '—' : `<a class="inline-link" href="order-detail.html?id=${encodeURIComponent(r.order_id)}">#${esc(r.order_id)}</a>`}</td><td data-label="Điểm"><strong class="${r.points_delta >= 0 ? 'loyalty-positive':'loyalty-negative'}">${r.points_delta > 0 ? '+':''}${esc(number(r.points_delta))}</strong>${r.qualifying_delta != null ? `<small>Khả dụng: ${esc(number(r.available_delta))}<br>Xét hạng: ${esc(number(r.qualifying_delta))}</small>` : '<small>Điểm tích lũy xét hạng</small>'}</td><td data-label="Thời gian">${esc(date(r.created_at))}</td></tr>`).join('') || '<tr><td colspan="4">Chưa có giao dịch điểm thưởng.</td></tr>'}</tbody></table></div><div class="loyalty-pagination"><button type="button" class="button button-outline" data-prev ${page <= 1 ? 'disabled':''}>Trước</button><span>Trang ${page} · ${esc(number(result.total))} giao dịch</span><button type="button" class="button button-outline" data-next ${page * 10 >= result.total ? 'disabled':''}>Sau</button></div>`;
      target.querySelector('[data-prev]').onclick = () => { page--; draw(); };
      target.querySelector('[data-next]').onclick = () => { page++; draw(); };
    } catch(e) { if (version === revision && target.isConnected) retry(target,e,draw); }
    finally { if (version === revision) target.setAttribute('aria-busy','false'); }
  }
  await draw();
}
const benefitRequests = new WeakMap();
async function benefits(target, tier) {
  const version = (benefitRequests.get(target) || 0) + 1;
  benefitRequests.set(target,version);
  const current = () => target.isConnected && benefitRequests.get(target) === version;
  target.innerHTML = '<p role="status">Đang kiểm tra đặc quyền hôm nay…</p>';
  try {
    if (!await phase2()) { if (current()) target.textContent = 'Đặc quyền mỗi ngày sẽ khả dụng khi hệ thống cập nhật. Bạn vẫn giữ nguyên quyền lợi thành viên hiện tại.'; return; }
    if (!current()) return;
    const result = await request('/loyalty/member-benefits');
    if (!current()) return;
    const item = result.items.find(i => i.required_tier === tier && i.eligible);
    if (!item || !item.provisioned) { target.textContent = 'Ưu đãi thành viên hiện chưa được kích hoạt.'; return; }
    const used = result.used_today === true || item.used_today === true;
    target.innerHTML = `<div class="loyalty-voucher"><strong class="loyalty-percent">${esc(number(item.discount_percent))}%</strong><div><h4>Đặc quyền ${esc(tier.toUpperCase())}</h4><p>Giảm giá tiền hàng · Một lượt mỗi ngày</p>${item.available && !used ? `<strong class="loyalty-code">${esc(item.code)}</strong>` : ''}<p>${used ? 'Bạn đã sử dụng ưu đãi hôm nay' : item.available ? 'Ưu đãi hôm nay chưa sử dụng' : 'Ưu đãi hiện chưa khả dụng'}</p><button class="button button-outline" type="button" data-copy ${used || !item.available ? 'disabled':''}>${icon('copy')} Sao chép</button><span data-copy-status role="status"></span></div></div><p class="loyalty-muted">Ngày ưu đãi: ${esc(result.day)} · ${esc(result.timezone)}. Lượt dùng chung giữa các hạng, được xác nhận khi đặt hàng.</p>`;
    target.querySelector('[data-copy]').onclick = async () => {
      const button = target.querySelector('[data-copy]'); button.disabled = true;
      try {
        const fresh = await request('/loyalty/member-benefits');
        if (!current() || !button.isConnected) return;
        const valid = fresh.items.find(i => i.code === item.code && i.required_tier === tier && i.eligible && i.available && i.provisioned);
        if (fresh.used_today || !valid || valid.used_today) { await benefits(target,tier); return; }
        await navigator.clipboard.writeText(item.code);
        if (!current() || !button.isConnected) return;
        target.querySelector('[data-copy-status]').textContent = 'Đã sao chép mã.';
      } catch(e) { if (current() && target.querySelector('[data-copy-status]')) target.querySelector('[data-copy-status]').textContent = 'Chưa sao chép được mã. ' + e.message; }
      finally { if (button.isConnected) button.disabled = false; }
    };
  } catch(e) { if (current()) retry(target,Error('Chưa kiểm tra được ưu đãi. ' + e.message),() => benefits(target,tier)); }
}
export async function account(target, loadMembership = () => request('/loyalty/me')) {
  styles();
  let disposeEffects = () => {};
  const section = document.createElement('section'); section.className = 'customer-loyalty'; target.append(section);
  async function load() {
    disposeEffects();
    section.innerHTML = '<p role="status">Đang tải thông tin thành viên…</p>';
    try {
      const me = await loadMembership();
      if (!section.isConnected) return;
      const tier = ['member','vip','pro'].includes(me.tier) ? me.tier : null;
      if (!tier) throw Error('Chưa xác định được hạng thành viên.');
      const qualifying = me.qualifying_points ?? me.total_points;
      const available = me.available_points;
      // Each half of the track ends at the corresponding visible milestone.
      const points = Number(qualifying);
      const progress = Math.min(100,Math.max(0,points <= 500 ? points / 500 * 50 : 50 + (points - 500) / 1000 * 50));
      const next = tier === 'member' ? 'VIP' : 'PRO';
      const remaining = Math.max(0,(tier === 'member' ? 500:1500) - Number(qualifying));
      const journey = tier === 'pro' ? 'Bạn đã đạt hạng thành viên cao nhất.' : `Còn ${number(remaining)} điểm để đạt ${next}.`;
      const badge = target.closest('.my-account-layout')?.querySelector('.my-account-member'); if (badge) { badge.textContent = tier.toUpperCase(); badge.dataset.tier = tier; }
      section.innerHTML = `<article class="membership-card membership-${tier}"><div class="membership-brand">LUMIÈRE MEMBERSHIP ${icon('diamond')}</div><h2>${tier.toUpperCase()}</h2><p>Trân trọng từng dấu ấn, dành riêng những đặc quyền.</p><div class="membership-balances"><div><span>Điểm xét hạng</span><strong>${esc(number(qualifying))}</strong></div><div><span>Điểm khả dụng</span><strong>${esc(number(available))}</strong></div></div><p class="membership-value">Giá trị điểm thưởng khả dụng: <strong>${available == null ? '—' : esc(money(Number(available) * 100))}</strong></p>${available == null ? '<small>Đổi điểm thưởng hiện chưa khả dụng.</small>':''}</article><article class="loyalty-block"><h3>Hành trình thành viên</h3><progress class="membership-progress-accessible" value="${progress}" max="100" aria-label="Tiến độ theo điểm xét hạng"></progress><div class="membership-track" style="--membership-progress:${progress / 100}"><div class="membership-milestones">${[['MEMBER',0],['VIP',500],['PRO',1500]].map(([label,point]) => `<div class="${Number(qualifying) >= point ? 'is-reached':''}"><span class="membership-node">${Number(qualifying) >= point ? icon('check'):''}</span><strong>${label}</strong><small>${number(point)} điểm</small></div>`).join('')}</div></div><p>${esc(journey)}</p></article><article class="loyalty-block"><h3>Đặc quyền thành viên</h3>${tier === 'member' ? `<div class="loyalty-unlock">${icon('gift')}<div><h4>Mở khóa thêm đặc quyền</h4><p>VIP giảm 5% và PRO giảm 10% tiền hàng với ưu đãi mỗi ngày khi được kích hoạt.</p><p>${esc(journey)}</p></div></div>` : '<div data-benefits></div>'}<div class="loyalty-comparison-wrap"><table class="loyalty-comparison"><thead><tr><th>Quyền lợi</th><th>MEMBER</th><th>VIP</th><th>PRO</th></tr></thead><tbody><tr><th>Tích điểm</th><td>${icon('check')}<span class="sr-only">Có</span></td><td>${icon('check')}</td><td>${icon('check')}</td></tr><tr><th>Sử dụng điểm</th><td>${icon('check')}</td><td>${icon('check')}</td><td>${icon('check')}</td></tr><tr><th>Ưu đãi mỗi ngày</th><td>—</td><td>5%</td><td>10%</td></tr><tr><th>Điểm đạt hạng</th><td>0</td><td>500</td><td>1.500</td></tr></tbody></table></div><p class="loyalty-muted">Đổi điểm và ưu đãi mỗi ngày phụ thuộc khả năng hỗ trợ và kích hoạt trên hệ thống.</p></article><article class="loyalty-block"><h3>Lịch sử điểm thưởng</h3><p class="loyalty-muted">Theo dõi các giao dịch điểm của bạn</p><div data-history></div></article><article class="loyalty-block loyalty-consent"><h3>${icon('mail')} Ưu đãi và thông báo</h3><p>Quản lý lựa chọn nhận email từ LUMIÈRE</p><label class="loyalty-consent-row"><span><strong>Nhận email khuyến mãi</strong><small>Ưu đãi, bộ sưu tập mới và đặc quyền nâng hạng.</small></span><input type="checkbox" role="switch" aria-label="Nhận email khuyến mãi" data-consent ${me.marketing_opt_in === true ? 'checked':''} ${typeof me.marketing_opt_in !== 'boolean' ? 'disabled':''}></label><p class="loyalty-muted">Bạn có thể thay đổi lựa chọn này bất cứ lúc nào. Việc tắt email khuyến mãi không ảnh hưởng đến quyền lợi thành viên.</p><p data-preference-status role="status"></p></article>`;
      const input = section.querySelector('[data-consent]');
      input.onchange = async () => {
        const previous = !input.checked, desired = input.checked; input.disabled = true;
        const output = section.querySelector('[data-preference-status]'); output.textContent = 'Đang lưu lựa chọn…';
        try {
          const result = await request('/loyalty/preferences',{method:'PATCH',body:JSON.stringify({marketing_opt_in:desired})});
          if (result.marketing_opt_in !== desired) throw Error('Hệ thống chưa xác nhận lựa chọn.');
          output.textContent = desired ? 'Đã bật nhận email khuyến mãi.' : 'Đã tắt nhận email khuyến mãi.';
        } catch(e) { input.checked = previous; output.textContent = e.message; }
        finally { input.disabled = false; }
      };
      transactions(section.querySelector('[data-history]'));
      const offer = section.querySelector('[data-benefits]');
      if (offer) {
        benefits(offer,tier);
        // Recheck the server's Vietnam day after tab return; no browser-local usage counters.
        const visible = () => {
          if (!offer.isConnected) { document.removeEventListener('visibilitychange',visible); return; }
          if (!document.hidden) benefits(offer,tier);
        };
        document.addEventListener('visibilitychange',visible);
        // Recheck after Vietnam midnight even when the account page stays open.
        const now = new Date();
        const vietnam = new Date(now.getTime() + 7 * 3600000);
        const nextDay = Date.UTC(vietnam.getUTCFullYear(),vietnam.getUTCMonth(),vietnam.getUTCDate()+1) - 7 * 3600000;
        function midnight() {
          if (!offer.isConnected) { document.removeEventListener('visibilitychange',visible); return; }
          benefits(offer,tier);
          dayTimer = setTimeout(midnight,86400000);
        }
        let dayTimer = setTimeout(midnight,Math.max(1000,nextDay - now.getTime() + 1000));
        disposeEffects = () => { document.removeEventListener('visibilitychange',visible); clearTimeout(dayTimer); };
      }
    } catch(e) { if (section.isConnected) retry(section,e,load); }
  }
  await load();
  return () => disposeEffects();
}
export async function order(target, id) {
  if (!target) return;
  styles(); const card = document.createElement('section'); card.className = 'customer-loyalty order-loyalty'; target.append(card);
  async function load() {
    card.innerHTML = '<p role="status">Đang tải điểm thưởng của đơn hàng…</p>';
    try {
      const r = await request(`/orders/${encodeURIComponent(id)}/loyalty`);
      if (!card.isConnected) return;
      const lines = [['Điểm đã sử dụng',r.redeemed_points],['Điểm đã tích lũy',r.earned_points],['Điểm đã hoàn lại',r.released_points],['Điểm đã thu hồi',r.reversed_points]];
      card.innerHTML = `<h3>${icon('gift')} Điểm thưởng của đơn hàng</h3>${lines.filter(([,v]) => Number(v) > 0).map(([label,value]) => `<p>${label}: <strong>${esc(number(value))}</strong></p>`).join('')}${r.status === 'pending' ? `<p>Điểm dự kiến nhận: <strong>${esc(number(r.expected_points))}</strong></p><p>Điểm sẽ được cộng khi đơn hàng đã giao và thanh toán thành công.</p>`:''}${r.status === 'earned' && r.earned_points > 0 ? '<p>Điểm đã được cộng vào tài khoản.</p>':''}${r.released_points > 0 ? '<p>Điểm đã sử dụng được hoàn lại vào tài khoản.</p>':''}${r.status === 'ineligible' ? '<p>Đơn hàng không đủ điều kiện tích điểm.</p>':''}`;
    } catch(e) { if (card.isConnected) retry(card,e,load); }
  }
  await load();
}
