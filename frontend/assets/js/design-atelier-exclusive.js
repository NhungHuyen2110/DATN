import { mountInformationTabs, loadingWorkspace } from "./design-atelier-presentation.js";
import { briefFrom, CATEGORIES, escape, letteringMarkup } from "./design-demo.js?v=20261201p26";
import { mountImageWorkflow } from "./design-atelier-images.js?v=20261205p27autoflow";

// Transient, authenticated generation. No demo fallback or design persistence.
export function mountExclusive(mount, {form, customerId, edit, getReference}) {
  const panel = mount.querySelector("#atelier-panel-exclusive");
  const body = panel.querySelector("[data-exclusive-body]"), status = panel.querySelector("[data-exclusive-status]");
  const create = panel.querySelector("[data-exclusive-create]"), save = panel.querySelector("[data-exclusive-save]");
  const savedLink = panel.querySelector("[data-exclusive-saved]");
  const epoch = localStorage.getItem("lumiere_checkout_epoch");
  let model = null, fingerprint = "", ticket = 0, controller = null, expiry = null, variation = 0, generationReady = null, persistent = null;
  save.disabled = true; save.textContent = "Lưu thiết kế · Chưa hỗ trợ"; savedLink.hidden = true;
  function idle(message = "Chưa tạo phương án AI cho brief này.") {
    panel.dataset.state = "idle"; panel.setAttribute("aria-busy", "false");
    create.disabled = generationReady !== true; create.textContent = generationReady === false ? "Chưa có model phù hợp" : "Tạo phương án AI";
    body.innerHTML = `<div class="design-empty"><span class="eyebrow">TỪ MỘT Ý TƯỞNG RIÊNG</span><h3>Thiết kế đang chờ bạn</h3><p>Tạo đề xuất từ brief hiện tại và bằng chứng tham khảo đã kiểm tra.</p><p>Chưa có ảnh AI cho brief này.</p></div>`;
    status.textContent = generationReady === false ? "Model local chưa đạt kiểm tra grounding trong hạn mức. Chưa thể tạo thiết kế AI; brief được giữ nguyên và không dùng kết quả giả." : message;
  }
  function invalidate(message) { if(form.atelierHydrating)return; ticket++; controller?.abort(); clearTimeout(expiry);
    if (persistent?.active()) { persistent.reset(message, true); return; } idle(message); }
  async function account() {
    if (localStorage.getItem("lumiere_checkout_epoch") !== epoch) throw Error("Phiên tài khoản đã thay đổi.");
    const user = await window.LUMIERE_API.me();
    if (user.id !== customerId || user.role !== "customer") throw Error("Phiên tài khoản đã thay đổi.");
  }
  function markup(data) {
    const rows = data.persistence === 'postgresql' ? Object.entries(data.specifications.customer_form).flatMap(([name,value]) => {
      if (!value) return [];
      if (name === 'category') return [['Loại trang sức',CATEGORIES[value]]];
      const field = form.querySelector(`[name="${CSS.escape(name)}"]`);
      const label = field?.closest('.field')?.querySelector('label')?.textContent;
      if (!label) return [[name, value]];
      const text = field.tagName === 'SELECT' ? [...field.options].find(o => o.value === value)?.textContent || value : value;
      return [[label,text]];
    }) : (model?.rows || []);
    const specs = rows.map(([label, value]) => `<div><dt>${escape(label)}</dt><dd>${escape(value)}</dd></div>`).join("");
    const refs = data.reference_products.map(r => `#${r.product_id}`).join(", ") || "Chưa có mẫu tham khảo đủ evidence";
    const tab = (key, label, active = false) => `<button type="button" role="tab" id="atelier-info-${key}" data-atelier-info-tab="${key}" aria-controls="atelier-info-panel-${key}" aria-selected="${active}" tabindex="${active ? 0 : -1}">${label}</button>`;
    return `<div class="design-concept"><div><div class="design-visual"><div class="design-empty" data-ai-placeholder><span class="eyebrow">THIẾT KẾ ĐỘC QUYỀN</span><h3>Chưa có ảnh AI</h3><p>Ảnh AI của thiết kế sẽ xuất hiện tại đây sau khi tạo thành công.</p></div></div>${letteringMarkup(data.specifications.customer_form)}</div>
      <div class="design-information"><div class="eyebrow">ĐỀ XUẤT SÁNG TẠO · CHƯA XÁC NHẬN CHẾ TÁC</div><h3>${escape(data.design_name)}</h3><p class="design-description">${escape(data.description)}</p>
      <div data-atelier-live-state></div>
      <div class="design-price" data-atelier-price><span>Giá chế tác</span><strong>Chưa xác định</strong><small>Chưa đánh giá khả năng sản xuất; chưa có báo giá.</small></div>
      <div class="atelier-information-tabs" role="tablist" aria-label="Thông tin thiết kế">${tab('specifications', 'Thông số', true)}${tab('suggestions', 'Đề xuất AI')}${tab('evidence', 'Bằng chứng')}${tab('quote', 'Báo giá')}</div>
      <section id="atelier-info-panel-specifications" role="tabpanel" aria-labelledby="atelier-info-specifications" tabindex="0"><h4>Thông số và yêu cầu từ brief</h4><dl class="design-specs">${specs}</dl></section>
      <section id="atelier-info-panel-suggestions" role="tabpanel" aria-labelledby="atelier-info-suggestions" tabindex="0" hidden><h4>Đề xuất AI</h4><dl class="design-specs"><div><dt>Chất liệu đề xuất</dt><dd>${escape(data.material.name || "Chưa xác định")}</dd></div><div><dt>Đá quý đề xuất</dt><dd>${escape(data.gemstone.stone_free_requested ? "Theo yêu cầu không đá" : data.gemstone.name || "Chưa xác định")}</dd></div></dl><p>${escape(data.visual_style.text)}</p><p>Lý do sáng tạo do AI đề xuất, chưa phải sở thích đã xác thực: ${escape(data.personalization.reason)}</p><p>Mẫu tham khảo: ${escape(refs)}.</p></section>
      <section id="atelier-info-panel-evidence" role="tabpanel" aria-labelledby="atelier-info-evidence" tabindex="0" hidden><h4>Bằng chứng và phần chưa xác minh</h4><p>Có ${data.evidence_citations.length} dẫn chứng liên kết với brief và mẫu tham khảo.</p><pre class="atelier-evidence">${escape(JSON.stringify(data.evidence_citations, null, 2))}</pre><p>Kích thước thực, chi tiết cá nhân hóa và khả năng chế tác cần được xem xét thêm. Đề xuất không phải thông số sản phẩm đã xác thực.</p>${data.private_requirements.length ? "<p>Chữ cá nhân hóa và nội dung riêng được giữ nguyên trong brief, không gửi tới model; AI chưa diễn giải, cần xem xét khi hoàn thiện phương án.</p>" : ""}</section>
      <section id="atelier-info-panel-quote" role="tabpanel" aria-labelledby="atelier-info-quote" tabindex="0" hidden><h4>Báo giá</h4><p>Ngân sách mong muốn: ${escape(form.elements.namedItem('budget').value || 'Chưa cung cấp')}${form.elements.namedItem('budget').value ? ' VNĐ' : ''}</p><div data-atelier-quote></div></section>
      </div></div>`;
  }
  const restoreInformationTab = mountInformationTabs(panel);
  idle();
  persistent = mountImageWorkflow(panel, {form, customerId, render: data => { const html = markup(data); queueMicrotask(restoreInformationTab); return html; }, account});
  persistent.ready.then(() => { if (!persistent.active()) return window.LUMIERE_API.request('/atelier/generation-schema').then(data => {
    generationReady = data.provider?.generation_enabled === true;
    invalidate();
  }); }).catch(() => { generationReady = false; invalidate(); });
  panel.querySelector("[data-exclusive-edit]").addEventListener("click", edit);
  create.addEventListener("click", async () => {
    if (persistent.active()) return;
    if (!model || generationReady !== true || panel.dataset.state === "loading") return;
    if (!form.checkValidity() || !form.atelierIntent) { edit(); status.textContent = "Vui lòng hoàn tất brief trước khi tạo."; return; }
    const generation = ++ticket; controller?.abort(); clearTimeout(expiry);
    controller = new AbortController(); const request = controller;
    const timeout = setTimeout(() => request.abort(), 100000);
    panel.dataset.state = "loading"; panel.setAttribute("aria-busy", "true"); create.disabled = true;
    status.textContent = "Đang truy xuất bằng chứng và tạo đề xuất bằng model local…";
    body.innerHTML = loadingWorkspace();
    try {
      await account(); await form.atelierIntent.save();
      const intent = form.atelierIntent.state();
      const data = await window.LUMIERE_API.request("/atelier/design-proposals", {
        method: "POST", signal: request.signal,
        body: JSON.stringify({...intent, strategy: "hybrid", variation: variation++ % 5})
      });
      if (generation !== ticket) return;
      await account();
      if (!(await form.atelierIntent.isCurrent(data.brief_revision, data.session_binding)) || generation !== ticket) throw Error("Brief đã thay đổi; hãy tạo lại.");
      if (data.schema_version !== "atelier-design-proposal-3.3B-v1" || data.generation?.llm_generated !== true ||
          data.image?.generated !== false || data.manufacturing_price?.amount_vnd !== null ||
          Date.parse(data.expires_at_utc) <= Date.now()) throw Error("Phương án không hợp lệ hoặc context đã hết hạn.");
      body.innerHTML = markup(data); restoreInformationTab(); panel.dataset.state = "success";
      status.textContent = "Đã tạo phương án nội dung. Chưa sinh được ảnh AI, vui lòng thử lại sau.";
      create.textContent = "Tạo lại";
      expiry = setTimeout(() => invalidate("Context đã hết hạn. Vui lòng tạo lại trước khi sử dụng phương án."), Math.max(0, Date.parse(data.expires_at_utc) - Date.now()));
    } catch (error) {
      if (generation !== ticket) return;
      panel.dataset.state = "error";
      body.innerHTML = `<div class="design-empty"><h3>Chưa tạo được phương án</h3><p>Brief được giữ nguyên. Không có mẫu AI thay thế hoặc kết quả giả.</p></div>`;
      status.textContent = error.message || "Generation chưa khả dụng. Vui lòng thử lại sau."; create.textContent = "Thử tạo lại";
    } finally {
      clearTimeout(timeout);
      if (generation === ticket) { create.disabled = false; panel.setAttribute("aria-busy", "false"); }
    }
  });
  for (const name of ["input", "change", "reset", "atelier-reference-change"]) form.addEventListener(name, () => invalidate());
  window.addEventListener("storage", event => {
    if (event.key === "lumiere_checkout_epoch" && event.newValue !== epoch) invalidate("Phiên tài khoản đã thay đổi; vui lòng đăng nhập lại.");
  });
  return {
    ready: persistent.ready,
    generate() { return persistent.generate(); },
    reset() {
      if(persistent?.active())return persistent.reset();
      ticket++;controller?.abort();clearTimeout(expiry);idle();return true;
    },
    update(rows) {
      const next = JSON.stringify({brief: briefFrom(form), reference: getReference()});
      model = {rows};
      if (next !== fingerprint) { fingerprint = next; invalidate(); }
    },
    reference() { return null; }
  };
}
