import { readAtelierState, writeAtelierState, validReturnToken } from "./design-atelier-state.js?v=20261205p27autoflow";
import { mountExclusive } from "./design-atelier-exclusive.js?v=20261205p27autoflow";
// Backend-authenticated Atelier recommendations; temporary state preserves detail return only.
export function mountResults(mount, { renderProductCard, buyNow, customerId }) {
  const form = mount.querySelector("#atelier-form");
  const editor = mount.querySelector(".atelier-grid");
  const results = mount.querySelector("#atelier-results");
  const grid = mount.querySelector("#atelier-product-grid");
  const status = mount.querySelector("#atelier-results-status");
  const retry = mount.querySelector("#atelier-results-retry");
  const catalogTab = mount.querySelector("#atelier-tab-catalog");
  const explore = form.querySelector("#atelier-explore");
  const referenceInput = form.querySelector("#atelier-reference-product");
  const referenceField = form.querySelector("#atelier-reference");
  const referenceStatus = mount.querySelector("#atelier-reference-status");
  let reference = null, products = [], briefRows = [], generation = 0, controller = null, purchaseController = null, buying = false;
  const requestedToken = new URLSearchParams(location.search).get("atelier_return");
  let returnToken = validReturnToken(requestedToken) ? requestedToken : crypto.randomUUID();
  let restoring = false;
  let submitting = false;
  let catalogReady = false, preferredTab = 'catalog';
  const detailUrl = id => new URL(`product-detail.html?id=${id}&atelier_return=${returnToken}`, document.baseURI).href;
  const exclusive = mountExclusive(mount, {form, customerId, edit, getReference: () => reference});
  reference = exclusive.reference();
  updateReference();
  function remember() {
    if (restoring || results.hidden || !products.length) return true;
    const brief = {};
    for (const input of form.elements) {
      if (!input.name || input.disabled || input.readOnly || (input.type === "radio" && !input.checked)) continue;
      brief[input.name] = input.value;
    }
    const saved = writeAtelierState(returnToken, {brief, products, reference, engine: 'atelier-hybrid-3.2B',
      tab: mount.querySelector('#atelier-tab-exclusive').getAttribute("aria-selected") === "true" ? "exclusive" : "catalog",
      status: status.textContent, draftToken:new URLSearchParams(location.search).get('atelier_draft')}, customerId);
    if (saved) {
      const url = new URL(location.href); url.searchParams.set("atelier_return", returnToken);
      history.replaceState(null, "", url);
    }
    return saved;
  }
  function mapProduct(row) {
    if (!Number.isInteger(row.id) || row.id <= 0 || typeof row.name !== "string" || !row.name.trim() ||
        row.price_vnd == null || !Number.isFinite(Number(row.price_vnd)) || Number(row.price_vnd) < 0 ||
        !Number.isInteger(row.stock) || row.stock < 0) return null;
    return {
      id: row.id, name: row.name, categoryId: row.category?.id, category: row.category?.name || "",
      material: row.material?.name || "", gem: row.gemstone?.name || "", materialId: row.material?.id, gemstoneId: row.gemstone?.id, price: Number(row.price_vnd), stock: row.stock,
      is_visible: row.is_visible !== false, is_available: row.is_available !== false,
      requiresSelection: Boolean(row.requires_selection || row.requires_variant_selection || row.requires_attribute_selection || row.variants?.length),
      image: row.image_url?.startsWith("/products/") ? window.LUMIERE_API.base + row.image_url :
        window.LUMIERE_PRODUCT_IMAGE?.(row.sku, "") || "",
    };
  }
  const available = product => {
    if (!product || !product.is_visible || !product.is_available || product.stock <= 0) return false;
    for (const [field,key] of [['category','categoryId'],['material','materialId'],['gemstone','gemstoneId']]) {
      const value = form.elements.namedItem(field)?.value;
      if (value && product[key] !== Number(value)) return false;
    }
    const budget = form.elements.namedItem('budget').value.replaceAll('.', '').trim();
    return !budget || product.price <= Number(budget);
  };
  function catalogAvailability(ready) {
    catalogReady = ready;
    catalogTab.hidden = !ready; catalogTab.disabled = !ready;
    if (!ready) {
      const focused = document.activeElement === catalogTab;
      tab('exclusive', focused, false);
    }
  }
  catalogAvailability(false);
  function snapshot(capture = false) {
    if (capture) briefRows = [...mount.querySelector("#atelier-summary-values").children]
      .filter(row => row.querySelector("dt")?.textContent !== "Mẫu tham khảo")
      .map(row => row.cloneNode(true));
    const target = mount.querySelector("#atelier-results-summary");
    target.replaceChildren(...briefRows.map(row => row.cloneNode(true)));
    if (reference) {
      const row = document.createElement("div"), dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = "Mẫu tham khảo"; dd.textContent = reference.name; row.append(dt, dd); target.append(row);
    }
    const category = form.querySelector('input[name="category"]:checked + span').textContent;
    const material = form.elements.namedItem("material");
    const budgetHint = form.querySelector("#atelier-budget-hint").textContent;
    mount.querySelector("#atelier-brief-overview").textContent = [category,
      material.value ? material.selectedOptions[0].textContent : "Chất liệu chọn tùy ý",
      form.elements.namedItem("budget").value ? "Ngân sách " + budgetHint : "Ngân sách chọn tùy ý"].join(" · ");
    exclusive.update(briefRows.map(row => [row.querySelector("dt").textContent, row.querySelector("dd").textContent]));
  }
  function updateReference() {
    referenceInput.value = reference?.name || "";
    referenceField.hidden = !reference;
    referenceStatus.textContent = reference ? `Đã chọn “${reference.name}” làm mẫu tham khảo cho brief này.` : "";
    for (const button of grid.querySelectorAll("[data-reference]")) {
      const selected = Number(button.dataset.reference) === reference?.id;
      button.setAttribute("aria-pressed", String(selected));
      button.textContent = selected ? "Đã chọn làm mẫu tham khảo" : "Chọn làm mẫu tham khảo";
    }
  }
  function renderCards() {
    products = products.filter(available);
    grid.replaceChildren();
    for (const product of products) {
      const template = document.createElement("template");
      // Reuse the current shared product card, with actions specific to Atelier.
      template.innerHTML = renderProductCard(product);
      const card = template.content.firstElementChild;
      for (const link of card.querySelectorAll("a")) link.href = detailUrl(product.id);
      card.dataset.productId = product.id;
      card.querySelector(".catalog-wish")?.remove();
      if (!product.image) card.querySelector("img")?.removeAttribute("src");
      const meta = card.querySelector(".meta");
      const stock = document.createElement("p"), reason = document.createElement("p");
      stock.className = "atelier-product-stock"; stock.textContent = `Tồn kho: ${product.stock} sản phẩm`;
      reason.className = "atelier-product-reason";
      reason.textContent = product.recommendationReason || "Đang kiểm tra lại gợi ý theo brief của bạn.";
      const actions = document.createElement("div"); actions.className = "atelier-product-actions";
      const detail = document.createElement("a"); detail.className = "button button-outline"; detail.href = detailUrl(product.id); detail.textContent = "Xem chi tiết";
      const buy = document.createElement("button"); buy.type = "button"; buy.className = "button button-dark"; buy.dataset.buy = product.id; buy.textContent = "Mua ngay"; buy.disabled = !available(product);
      const choose = document.createElement("button"); choose.type = "button"; choose.className = "button button-outline"; choose.dataset.reference = product.id; choose.setAttribute("aria-pressed", "false");
      actions.append(detail, buy, choose); meta.append(stock, reason, actions); grid.append(card);
    }
    updateReference();
    catalogAvailability(products.length > 0);
    remember();
  }
  function tab(name, focus = false, save = true) {
    if (save) preferredTab = name;
    if (name === 'catalog' && !catalogReady) name = 'exclusive';
    for (const key of ["catalog", "exclusive"]) {
      const active = key === name, button = mount.querySelector("#atelier-tab-" + key);
      button.setAttribute("aria-selected", String(active)); button.tabIndex = active ? 0 : -1;
      mount.querySelector("#atelier-panel-" + key).hidden = !active;
      if (active && focus) button.focus();
    }
    if (save) remember();
    if (save) form.atelierIntent?.remember();
  }
  async function loadCatalog(ticket) {
    controller?.abort(); controller = new AbortController();
    const request = controller, signal = request.signal, timer = setTimeout(() => request.abort(), 12000);
    explore.disabled = true; retry.hidden = true; grid.replaceChildren(); products = [];
    catalogAvailability(false);
    status.textContent = "Đang tìm mẫu phù hợp với brief và bằng chứng sở thích của bạn…";
    try {
      if (!form.atelierIntent) throw Error('Brief not ready');
      const intent = form.atelierIntent.state();
      const data = await window.LUMIERE_API.request('/atelier/recommendations', {
        method: 'POST', signal, body: JSON.stringify(intent)
      });
      if (ticket !== generation) return;
      if (data.engine !== 'atelier-hybrid-3.2B' || !Array.isArray(data.items) || data.items.length > 5 ||
          data.business_revalidated !== true || data.constraints_relaxed !== false) throw Error('Invalid recommendations');
      // Presentation gate only: keep the existing ranking and eligibility engine.
      // Cold-start history is not a retrieval failure; source errors hide catalog.
      const usableSourceStates = new Set(['available','partial_evidence','no_fresh_graph_evidence','disabled','disabled_or_no_candidates','no_candidates']);
      if (['semantic','kg'].some(key => !usableSourceStates.has(data.component_status?.[key]))) throw Error('Retrieval unavailable');
      if (!(await form.atelierIntent.isCurrent(data.brief_revision, data.session_binding)) || ticket !== generation) {
        if (ticket === generation) status.textContent = 'Brief đã thay đổi. Vui lòng quay lại chỉnh sửa và tìm mẫu theo brief mới nhất.';
        return;
      }
      products = data.items.map(item => {
        if (!Array.isArray(item.unverified_attributes) || item.unverified_attributes.length) return null;
        const product = mapProduct(item.product);
        if (product) product.recommendationReason = (item.reasons || []).join(' ');
        return product;
      }).filter(available);
      renderCards();
      if (catalogReady) tab(preferredTab, false, false);
      status.textContent = products.length ? `${products.length} mẫu phù hợp với các ràng buộc đã xác thực. Giá và tồn kho đã được kiểm tra lại.${data.degraded ? ' Một số nguồn gợi ý tạm thiếu; kết quả dùng các nguồn còn khả dụng.' : ''}` :
        data.empty_reason === 'unverified_constraints' ? 'Chưa có đủ bằng chứng catalog để xác minh các ràng buộc của brief. Bạn có thể quay lại chỉnh sửa hoặc cần tư vấn thêm; hệ thống giữ nguyên yêu cầu của bạn.' :
        'Chưa có mẫu có sẵn đáp ứng đầy đủ yêu cầu hiện tại. Bạn có thể tiếp tục với Thiết kế độc quyền hoặc chỉnh sửa brief.';
      remember();
    } catch {
      if (ticket === generation) { products = []; grid.replaceChildren(); catalogAvailability(false); }
      try {
        const expected = form.atelierIntent?.state();
        if (expected) await form.atelierIntent.isCurrent(expected.expected_revision, expected.session_binding);
      } catch { /* The session guard hides stale results when the account changed. */ }
      if (ticket !== generation) return;
      status.textContent = "Chưa lấy được gợi ý. Brief của bạn vẫn được giữ nguyên. Vui lòng thử lại hoặc mở lại brief mới nhất.";
      retry.hidden = false;
    } finally {
      clearTimeout(timer);
      if (ticket === generation) explore.disabled = submitting;
    }
  }
  function edit() {
    generation++; controller?.abort(); purchaseController?.abort(); results.hidden = true; editor.hidden = false; explore.disabled = false;
    const url = new URL(location.href); url.searchParams.delete("atelier_return"); history.replaceState(null, "", url);
    // Refresh the existing summary only after the form is visible, preserving custom fields.
    form.dispatchEvent(new Event('atelier-summary-refresh'));
    form.atelierIntent?.remember();
    form.querySelector('input[name="category"]:checked')?.focus();
    editor.scrollIntoView({block: "start"});
  }
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (submitting) return;
    if (!form.reportValidity()) return;
    if (!form.atelierIntent) return;
    submitting = true;
    explore.disabled = true;
    form.inert = true;
    const ticket = ++generation;
    try {
      try { await form.atelierIntent.save(); }
      catch { return; }
      if (ticket !== generation) return;
      form.inert = false;
      snapshot(true); editor.hidden = true; results.hidden = false; preferredTab = 'exclusive'; catalogAvailability(false);
      form.atelierIntent.remember();
      results.focus(); results.scrollIntoView({block: "start"});
      loadCatalog(ticket);
      await exclusive.ready;
      if (ticket === generation) await exclusive.generate();
    } finally {
      submitting = false;
      if (form.dataset.saveState !== 'account-changed') { form.inert = false; explore.disabled = false; }
    }
  });
  mount.querySelector("#atelier-edit").addEventListener("click", edit);
  retry.addEventListener("click", () => loadCatalog(++generation));
  for (const key of ["catalog", "exclusive"]) mount.querySelector("#atelier-tab-" + key).addEventListener("click", () => tab(key));
  mount.querySelector(".atelier-result-tabs").addEventListener("keydown", event => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    if (!catalogReady) { tab('exclusive', true, false); return; }
    const current = mount.querySelector('#atelier-tab-catalog').getAttribute("aria-selected") === "true";
    tab(event.key === "Home" ? "catalog" : event.key === "End" ? "exclusive" : current ? "exclusive" : "catalog", true);
  });
  form.querySelector("#atelier-clear-reference").addEventListener("click", () => {
    reference = null; updateReference(); referenceInput.dispatchEvent(new Event("change", {bubbles: true}));
  });
  form.addEventListener("change", event => {
    if (event.target.name === "category" && reference && reference.categoryId !== Number(event.target.value)) {
      reference = null; updateReference(); referenceInput.dispatchEvent(new Event("change", {bubbles: true}));
    }
  });
  form.addEventListener("reset", () => setTimeout(() => {
    reference = null; updateReference(); referenceInput.dispatchEvent(new Event("change", {bubbles: true}));
  }, 0));
  grid.addEventListener("click", async event => {
    if (event.target.closest("a")) {
      if (!remember()) {
        event.preventDefault(); status.textContent = "Trình duyệt chưa lưu được trạng thái quay lại. Vui lòng cho phép sessionStorage trước khi xem chi tiết.";
      }
      return;
    }
    const button = event.target.closest("button");
    if (!button || buying) return;
    const product = products.find(item => item.id === Number(button.dataset.reference || button.dataset.buy));
    if (!product) return;
    if (button.dataset.reference) {
      reference = product; updateReference(); snapshot(); remember();
      form.dispatchEvent(new Event("atelier-reference-change")); return;
    }
    buying = true; button.disabled = true; button.textContent = "Đang kiểm tra…";
    const ticket = generation, request = new AbortController(), timer = setTimeout(() => request.abort(), 10000);
    purchaseController = request;
    try {
      const session = await window.LUMIERE_API.request("/auth/me", {signal: request.signal});
      if (ticket !== generation) return;
      if (session.role !== "customer" || session.id !== customerId) {
        status.textContent = "Phiên đăng nhập đã thay đổi. Vui lòng đăng nhập lại trước khi mua."; return;
      }
      const fresh = mapProduct(await window.LUMIERE_API.request("/products/" + product.id, {signal: request.signal}));
      if (ticket !== generation) return;
      if (!available(fresh)) {
        products = products.filter(item => item.id !== product.id); renderCards();
        status.textContent = "Sản phẩm không còn khả dụng. Vui lòng chọn mẫu khác."; return;
      }
      if (!available(fresh) || fresh.price !== product.price || fresh.stock !== product.stock || fresh.name !== product.name) {
        await loadCatalog(++generation);
        return;
      }
      if (fresh.requiresSelection) {
        if (remember()) location.assign(detailUrl(fresh.id));
        else status.textContent = "Trình duyệt chưa lưu được trạng thái quay lại. Vui lòng thử lại.";
      }
      else buyNow(fresh.id);
    } catch {
      if (ticket === generation) {
        products = []; grid.replaceChildren(); catalogAvailability(false); retry.hidden = false;
        status.textContent = "Chưa xác nhận được sản phẩm hoặc phiên đăng nhập. Vui lòng thử lại trước khi mua.";
      }
    } finally {
      clearTimeout(timer); buying = false;
      button.disabled = !available(product); button.textContent = "Mua ngay";
      remember();
    }
  });
  function restore(saved) {
    restoring = true;
    try {
      const category = form.querySelector(`input[name="category"][value="${saved.brief.category}"]`);
      category.checked = true; category.dispatchEvent(new Event("change", {bubbles: true}));
      for (const input of form.querySelectorAll("input[name], select[name], textarea[name]")) {
        if (input.name === "category" || input.disabled || input.readOnly) continue;
        const value = saved.brief[input.name] || "";
        input.value = input.tagName === "SELECT" && ![...input.options].some(option => option.value === value) ? "" : value;
        input.dispatchEvent(new Event(input.tagName === "SELECT" ? "change" : "input", {bubbles: true}));
      }
      form.elements.namedItem("budget").dispatchEvent(new Event("blur"));
      reference = saved.reference || null; updateReference();
      referenceInput.dispatchEvent(new Event("change", {bubbles: true}));
      if (!form.checkValidity()) return;
      // Preserve return navigation, but never display cached price/stock/ranking as current.
      products = []; snapshot(true); grid.replaceChildren(); preferredTab = saved.tab;
      editor.hidden = true; results.hidden = false; catalogAvailability(false);
      status.textContent = "Đang kiểm tra brief mới nhất và tải lại gợi ý cho tài khoản của bạn…";
    } finally { restoring = false; }
  }
  const saved = readAtelierState(requestedToken, customerId);
  if (saved) { restore(saved); remember(); }
  return {
    getReference: () => reference,
    isShowing: () => !results.hidden,
    showRestored() { snapshot(true); editor.hidden = true; results.hidden = false; loadCatalog(++generation); },
    showDraft() { snapshot(true); editor.hidden=true; results.hidden=false; catalogAvailability(false); },
    clear() {
      if(!exclusive.reset())return false;
      generation++;controller?.abort();purchaseController?.abort();returnToken=crypto.randomUUID();
      reference=null;products=[];briefRows=[];grid.replaceChildren();
      mount.querySelector('#atelier-results-summary').replaceChildren();
      mount.querySelector('#atelier-brief-overview').textContent='';status.textContent='';retry.hidden=true;
      results.hidden=true;editor.hidden=false;updateReference();catalogAvailability(false);
      return true;
    },
    hide() {
      generation++; controller?.abort(); purchaseController?.abort();
      results.hidden = true; editor.hidden = false;
    },
    async restoreReference(id) {
      reference = id ? mapProduct(await window.LUMIERE_API.product(id)) : null;
      updateReference(); referenceInput.dispatchEvent(new Event("change", {bubbles: true}));
      if (!results.hidden) snapshot(true);
    }
  };
}
