const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const api = () => window.LUMIERE_API;
const tiers = '<option value="all">Tất cả khách hàng</option><option value="member">MEMBER</option><option value="vip">VIP</option><option value="pro">PRO</option>';
const dates = value => new Date(value).toLocaleString('vi-VN');
const deliveryLabels = {sent: 'Đã gửi', pending: 'Chờ gửi', sending: 'Đang gửi', failed: 'Thất bại', unknown: 'Chưa rõ', skipped: 'Bỏ qua'};
const error = (target, problem) => { target.textContent = problem.message; target.setAttribute('role', 'alert'); };

function styles() {
  if (document.querySelector('[data-loyalty-style]')) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = new URL('../css/loyalty.css', import.meta.url); link.dataset.loyaltyStyle = '';
  document.head.append(link);
}

export async function history(target, path = '/loyalty/transactions') {
  let page = 1;
  async function draw() {
    const result = await api().request(`${path}?page=${page}&page_size=10`);
    target.innerHTML = `<h3>Lịch sử điểm</h3><div class="table-wrap"><table class="data-table"><thead><tr><th>Đơn hàng</th><th>Điểm</th><th>Sự kiện</th><th>Thời gian</th></tr></thead><tbody>${result.items.map(r => `<tr><td>#${r.order_id}</td><td>${r.points_delta}</td><td>${r.event_type === 'earn' ? 'Tích điểm' : 'Thu hồi'}</td><td>${dates(r.created_at)}</td></tr>`).join('') || '<tr><td colspan="4">Chưa có giao dịch điểm.</td></tr>'}</tbody></table></div><div class="loyalty-actions"><button data-prev ${page <= 1 ? 'disabled' : ''}>Trước</button><span>Trang ${page} · ${result.total} giao dịch</span><button data-next ${page * 10 >= result.total ? 'disabled' : ''}>Sau</button></div>`;
    target.querySelector('[data-prev]').onclick = () => { page--; draw().catch(e => error(target, e)); };
    target.querySelector('[data-next]').onclick = () => { page++; draw().catch(e => error(target, e)); };
  }
  await draw();
}

// Customer components are isolated from the completed Marketing UI.
export async function account(target) {
  const customer = await import('./customer-loyalty.js?v=20261130p2');
  return customer.account(target);
}
export async function order(target, id) {
  const customer = await import('./customer-loyalty.js?v=20261130p2');
  return customer.order(target,id);
}

export async function campaigns(target) {
  styles();
  let page = 1;
  const section = document.createElement('section'); section.className = 'panel loyalty-panel'; target.append(section);
  async function draw() {
    const result = await api().request(`/admin/marketing/campaigns?page=${page}&page_size=10`);
    section.innerHTML = `

  <div class="marketing-heading">

    <div>
      <span class="marketing-eyebrow">LUMIÈRE CLIENT CARE</span>
      <h2>Chiến dịch khuyến mãi</h2>
      <p>Quản lý chiến dịch và chăm sóc khách hàng qua email.</p>
    </div>

    <button type="button" data-create
      class="button button-dark marketing-create">

      <svg viewBox="0 0 24 24" fill="none">
        <path d="M12 5v14M5 12h14"/>
      </svg>

      Tạo chiến dịch

    </button>

  </div>

  <div class="marketing-kpis">

    <article class="marketing-kpi">
      <span>Tổng chiến dịch</span>
      <strong>${Number(result.total).toLocaleString("vi-VN")}</strong>
      <small>Toàn bộ chiến dịch</small>
    </article>

    <article class="marketing-kpi">
      <span>Đã gửi</span>
      <strong>${result.items.reduce(
        (sum, c) => sum + Number(c.delivery_counts?.sent || 0),
        0,
      )}</strong>
      <small>Trên trang hiện tại</small>
    </article>

    <article class="marketing-kpi">
      <span>Đang chờ</span>
      <strong>${result.items.reduce(
        (sum, c) => sum + Number(c.delivery_counts?.pending || 0),
        0,
      )}</strong>
      <small>Trên trang hiện tại</small>
    </article>

    <article class="marketing-kpi">
      <span>Thất bại</span>
      <strong>${result.items.reduce(
        (sum, c) => sum + Number(c.delivery_counts?.failed || 0),
        0,
      )}</strong>
      <small>Trên trang hiện tại</small>
    </article>

  </div>

  <div class="marketing-sender">
    <span>Email người gửi</span>
    <strong>lumiere.clientcare@gmail.com</strong>
  </div>

  <p data-error role="alert"></p>

  <div class="marketing-list-heading">
    <h3>Danh sách chiến dịch</h3>
    <button type="button" data-refresh
      class="button-sm">Làm mới</button>
  </div>

  <div class="table-wrap marketing-table-wrap">

    <table class="data-table marketing-table">

      <thead>
        <tr>
          <th>Chiến dịch</th>
          <th>Đối tượng</th>
          <th>Trạng thái</th>
          <th>Kết quả gửi</th>
          <th>Thao tác</th>
        </tr>
      </thead>

      <tbody>

        ${
          result.items
            .map(
              (c) => `

          <tr>

            <td>
              <strong>${esc(c.campaign_name)}</strong>
              <small class="marketing-secondary">
                #${esc(c.id)}
              </small>
            </td>

            <td>
              <span class="marketing-tier">
                ${
                  c.target_tier === "all"
                    ? "Tất cả"
                    : esc(c.target_tier.toUpperCase())
                }
              </span>
            </td>

            <td>
              <span class="marketing-status status-${esc(c.status)}">
                ${esc(
                  {
                    draft: "Bản nháp",
                    queued: "Đã xếp hàng",
                    completed: "Đã xử lý",
                  }[c.status] || c.status,
                )}
              </span>
            </td>

            <td>
              <div class="marketing-results">

                ${Object.entries({
                  sent: "Đã gửi",
                  pending: "Chờ gửi",
                  sending: "Đang gửi",
                  failed: "Thất bại",
                  unknown: "Chưa rõ",
                  skipped: "Bỏ qua",
                })
                  .map(
                    ([key, label]) => `
                  <span>
                    ${label}:
                    <strong>${Number(c.delivery_counts?.[key] || 0)}</strong>
                  </span>
                `,
                  )
                  .join("")}

              </div>
            </td>

            <td>
              <button type="button"
                class="button-sm marketing-open"
                data-open="${esc(c.id)}">

                ${c.status === "draft" ? "Chỉnh sửa" : "Xem kết quả"}

              </button>
            </td>

          </tr>

        `,
            )
            .join("") ||
          `
          <tr>
            <td colspan="5" class="marketing-empty">
              Chưa có chiến dịch khuyến mãi.
            </td>
          </tr>
        `
        }

      </tbody>

    </table>

  </div>

  <div class="loyalty-actions marketing-pagination">

    <span>Trang ${page} / ${Math.max(1, Math.ceil(result.total / 10))}</span>

    <div class="marketing-page-buttons">

      <button type="button" data-prev
        ${page <= 1 ? "disabled" : ""}>
        ← Trước
      </button>

      <button type="button" data-next
        ${page * 10 >= result.total ? "disabled" : ""}>
        Sau →
      </button>

    </div>

  </div>
`;
    const run = promise => promise.catch(e => error(section.querySelector('[data-error]'), e));
    section.querySelector('[data-create]').onclick = () => run(editor());
    section.querySelectorAll('[data-open]').forEach(b => b.onclick = () => run(editor(result.items.find(c => c.id === Number(b.dataset.open)))));
    section.querySelector('[data-prev]').onclick = () => { page--; run(draw()); };
    section.querySelector('[data-next]').onclick = () => { page++; run(draw()); };
    section.querySelector('[data-refresh]').onclick = () => run(draw());
  }
  async function editor(c = null) {
    const dialog = document.createElement('dialog'); dialog.className = 'loyalty-dialog marketing-dialog';
    dialog.setAttribute('aria-labelledby', 'marketing-dialog-title');
    dialog.innerHTML = `<header class="marketing-dialog-header"><h2 id="marketing-dialog-title">${c ? esc(c.campaign_name) : 'Tạo chiến dịch'}</h2><button type="button" data-close aria-label="Đóng"><svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg></button></header><div class="marketing-dialog-body"><div data-body><p role="status">Đang tải…</p></div><p data-error role="alert"></p></div>`;
    document.body.append(dialog);
    let revision = 0;
    dialog.querySelector('[data-close]').onclick = () => dialog.close();
    dialog.onclose = () => { revision++; dialog.remove(); };
    dialog.showModal();
    const body = dialog.querySelector('[data-body]');
    const alert = dialog.querySelector('[data-error]');
    const active = token => dialog.open && token === revision;
    try {
      if (c && c.status !== 'draft') {
        let recipientPage = 1;
        const show = async () => {
          const token = ++revision;
          alert.textContent = '';
          body.querySelectorAll('[data-prev], [data-next]').forEach(button => { button.disabled = true; });
          try {
            const [current, rows] = await Promise.all([
              api().request(`/admin/marketing/campaigns/${c.id}`),
              api().request(`/admin/marketing/campaigns/${c.id}/recipients?page=${recipientPage}&page_size=20`)
            ]);
            if (!active(token)) return;
            body.innerHTML = `<div class="marketing-delivery-kpis">${Object.entries(deliveryLabels).map(([key, label]) => `<article><span>${label}</span><strong>${Number(current.delivery_counts?.[key] || 0).toLocaleString('vi-VN')}</strong></article>`).join('')}</div><div class="table-wrap marketing-recipients"><table class="data-table"><thead><tr><th>Khách hàng</th><th>Kết quả</th><th>Chi tiết lỗi</th></tr></thead><tbody>${rows.items.map(r => `<tr><td>#${esc(r.user_id)}</td><td>${esc(deliveryLabels[r.delivery_status] || 'Chưa rõ')}</td><td>${esc(({smtp_rejected: 'Máy chủ email từ chối gửi.', delivery_requires_reconciliation: 'Cần đối soát kết quả gửi.'})[r.last_error] || r.last_error || '—')}</td></tr>`).join('') || '<tr><td colspan="3" class="marketing-empty">Chưa có người nhận trong chiến dịch này.</td></tr>'}</tbody></table></div><div class="marketing-pagination loyalty-actions"><span>Trang ${recipientPage} / ${Math.max(1, Math.ceil(rows.total / 20))} · ${Number(rows.total).toLocaleString('vi-VN')} người nhận</span><div class="marketing-page-buttons"><button type="button" data-prev ${recipientPage <= 1 ? 'disabled' : ''}>← Trước</button><button type="button" data-next ${recipientPage * 20 >= rows.total ? 'disabled' : ''}>Sau →</button></div></div>`;
            body.querySelector('[data-prev]').onclick = () => { recipientPage--; show(); };
            body.querySelector('[data-next]').onclick = () => { recipientPage++; show(); };
          } catch (e) {
            if (!active(token)) return;
            error(alert, e);
            body.innerHTML = '<button type="button" class="button-sm" data-retry>Thử tải lại kết quả</button>';
            body.querySelector('[data-retry]').onclick = show;
          }
        };
        await show(); return;
      }
      let coupons = [], couponPage = 1, response;
      do { response = await api().adminCoupons(couponPage++, 100, {is_active:true}); coupons.push(...response.items); } while(dialog.open && coupons.length < response.total);
      if (!dialog.open) return;
      body.innerHTML = `<form class="loyalty-form marketing-form"><label class="marketing-field-wide">Tên chiến dịch<input name="campaign_name" required maxlength="150"></label><label>Đối tượng nhận<select name="target_tier">${tiers}</select></label><label>Mã giảm giá<select name="coupon_id" required></select></label><label class="marketing-field-wide">Tiêu đề email<input name="subject" required maxlength="200"></label><label class="marketing-field-wide">Nội dung email<textarea name="content" required maxlength="20000" rows="8"></textarea></label><p class="marketing-form-note marketing-field-wide">Chỉ gửi cho khách hàng đang hoạt động, đúng hạng và đã đồng ý nhận email. Email có liên kết hủy đăng ký.</p><div class="marketing-dialog-actions marketing-field-wide"><button type="submit" class="button button-dark">Lưu bản nháp và xem trước</button></div></form><p data-preview-status role="status"></p><section data-preview hidden aria-label="Xem trước email"></section>`;
      const form = body.querySelector('form');
      const previewArea = body.querySelector('[data-preview]');
      const previewStatus = body.querySelector('[data-preview-status]');
      const submit = form.querySelector('[type="submit"]');
      let previewRevision = null;
      let saving = false;
      if (c) for (const key of ['campaign_name','target_tier','subject','content']) form.elements[key].value = c[key];
      const syncCoupons = () => {
        const selected = form.elements.coupon_id.value || String(c?.coupon_id || '');
        form.elements.coupon_id.innerHTML = '<option value="">Chọn mã giảm giá</option>' + coupons.filter(row => (row.target_tier === 'all' || row.target_tier === form.elements.target_tier.value) && new Date(row.starts_at) <= new Date() && new Date(row.ends_at) > new Date() && (row.usage_limit == null || row.used_count < row.usage_limit)).map(row => `<option value="${row.id}">${esc(row.code)} · ${esc(row.target_tier)}</option>`).join('');
        form.elements.coupon_id.value = selected;
      };
      const invalidate = () => {
        revision++;
        previewRevision = null;
        previewArea.hidden = true;
        previewArea.replaceChildren();
        previewStatus.textContent = 'Nội dung đã thay đổi. Hãy lưu bản nháp và xem trước lại trước khi gửi.';
        alert.textContent = '';
      };
      syncCoupons();
      form.elements.target_tier.onchange = syncCoupons;
      form.addEventListener('input', invalidate);
      form.addEventListener('change', invalidate);
      form.onsubmit = async event => {
        event.preventDefault();
        if (saving) return;
        saving = true;
        invalidate();
        const token = revision;
        submit.disabled = true;
        previewStatus.textContent = 'Đang lưu bản nháp và tải bản xem trước…';
        try {
          const payload = Object.fromEntries(new FormData(form)); payload.coupon_id = Number(payload.coupon_id);
          c = await api().request('/admin/marketing/campaigns' + (c ? `/${c.id}` : ''), {method: c ? 'PUT' : 'POST', body: JSON.stringify(payload)});
          // Retain the saved draft ID even if the form changed while saving.
          if (!active(token)) { if (dialog.open) await draw(); return; }
          const preview = await api().request(`/admin/marketing/campaigns/${c.id}/preview`);
          if (!active(token)) return;
          const count = Number(preview.eligible_recipients);
          const canSend = Number.isFinite(count) && count > 0;
          // Style only text supplied by preview; never append coupon or unsubscribe copy.
          const content = String(preview.content ?? '').split(/(\r?\n)/).map(line => /^Mã ưu đãi: /u.test(line) ? `<span class="marketing-preview-coupon">${esc(line)}</span>` : esc(line)).join('');
          previewArea.innerHTML = `<h3 class="marketing-preview-heading"><svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 6 9 7 9-7"/></svg>Xem trước email</h3><p class="marketing-preview-sender">Người gửi dự kiến: <strong>lumiere.clientcare@gmail.com</strong></p><article class="marketing-email"><span class="marketing-email-label">Tiêu đề email</span><h4>${esc(preview.subject)}</h4><div class="marketing-email-content">${content}</div></article><div class="marketing-eligible"><span>Số người đủ điều kiện nhận email</span><strong>${Number.isFinite(count) ? count.toLocaleString('vi-VN') : '—'}</strong></div><p class="marketing-zero" role="status" ${canSend ? 'hidden' : ''}>${count === 0 ? 'Không có người nhận đủ điều kiện. Vui lòng quay lại chỉnh sửa đối tượng hoặc mã giảm giá và xem trước lại.' : 'Chưa xác định được số người nhận. Vui lòng xem trước lại.'}</p><div class="marketing-dialog-actions"><button type="button" data-edit class="button-sm">Quay lại chỉnh sửa</button><button type="button" data-send class="button button-dark" ${canSend ? '' : 'disabled'}>Xác nhận gửi</button></div>`;
          previewRevision = token;
          previewStatus.textContent = '';
          form.hidden = true;
          previewArea.hidden = false;
          previewArea.querySelector('[data-edit]').onclick = () => {
            form.hidden = false;
            invalidate();
            form.elements.campaign_name.focus();
          };
          previewArea.querySelector('[data-send]').onclick = async event => {
            if (!active(previewRevision) || !canSend || saving) return;
            if (!confirm('Xác nhận đưa chiến dịch vào hàng đợi gửi email?')) return;
            if (!active(previewRevision)) return;
            const button = event.currentTarget;
            button.disabled = true;
            previewArea.querySelector('[data-edit]').disabled = true;
            try {
              await api().request(`/admin/marketing/campaigns/${c.id}/send`, {method:'POST',body:JSON.stringify({confirm:true})});
              if (dialog.open) dialog.close();
              await draw();
            } catch (e) {
              if (active(token)) {
                error(alert, e);
                button.disabled = false;
                previewArea.querySelector('[data-edit]').disabled = false;
              }
            }
          };
          previewArea.querySelector('[data-edit]').focus();
          await draw();
        } catch (e) {
          if (active(token)) { previewStatus.textContent = ''; error(alert, e); }
        } finally { saving = false; submit.disabled = false; }
      };
    } catch (e) { if (dialog.open) error(alert, e); }
  }
  await draw();
}
