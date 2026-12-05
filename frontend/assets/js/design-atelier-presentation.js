// Atelier presentation only: existing nodes keep their workflow handlers.
export function mountInformationTabs(panel) {
  function select(key, focus = false) {
    const tabs = [...panel.querySelectorAll('[data-atelier-info-tab]')];
    if (!tabs.some(tab => tab.dataset.atelierInfoTab === key)) return;
    panel.dataset.informationTab = key;
    for (const tab of tabs) {
      const active = tab.dataset.atelierInfoTab === key;
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
      panel.querySelector('#' + tab.getAttribute('aria-controls')).hidden = !active;
      if (active && focus) tab.focus();
    }
  }
  panel.addEventListener('click', event => {
    const tab = event.target.closest('[data-atelier-info-tab]');
    if (tab) select(tab.dataset.atelierInfoTab);
  });
  panel.addEventListener('keydown', event => {
    const tab = event.target.closest('[data-atelier-info-tab]');
    if (!tab || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    const tabs = [...panel.querySelectorAll('[data-atelier-info-tab]')];
    const current = tabs.indexOf(tab);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 :
      (current + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
    event.preventDefault(); select(tabs[next].dataset.atelierInfoTab, true);
  });
  return () => select(panel.dataset.informationTab || 'specifications');
}

export function loadingFrame(kind = 'content') {
  return `<div class="atelier-processing" role="status" aria-live="polite">
    <span class="atelier-processing-ring" aria-hidden="true"></span>
    <span class="eyebrow">LUMIÈRE AI ATELIER</span>
    <h3>${kind === 'image' ? 'Đang tạo ảnh thiết kế...' : 'Đang phác họa ý tưởng...'}</h3>
    <span class="atelier-processing-track" aria-hidden="true"><span></span></span>
    <p>AI đang xử lý yêu cầu của bạn.</p>
  </div>`;
}

export function loadingWorkspace() {
  return `<div class="design-concept atelier-loading-concept">
    <div class="design-visual">${loadingFrame()}</div>
    <div class="design-information atelier-skeleton" aria-label="Đang chuẩn bị nội dung phương án">
      <span class="atelier-skeleton-line atelier-skeleton-title"></span>
      <span class="atelier-skeleton-line"></span><span class="atelier-skeleton-line"></span>
      <div class="atelier-skeleton-grid">${'<span class="atelier-skeleton-card"></span>'.repeat(6)}</div>
    </div></div>`;
}

export function updateProcessing(panel, kind) {
  const body = panel.querySelector('[data-exclusive-body]');
  const previous = body.querySelector('[data-atelier-processing-overlay]');
  if (!kind) {
    previous?.remove();
    if (body.querySelector('.atelier-loading-concept')) body.innerHTML = '<div class="design-empty" data-ai-placeholder><h3>Chưa có phương án mới</h3><p>Vui lòng kiểm tra thông báo trạng thái trước khi thử lại. Brief của bạn được giữ nguyên.</p></div>';
    return;
  }
  if (kind === 'content' && !body.querySelector('.design-information:not(.atelier-skeleton)')) {
    if (!body.querySelector('.atelier-loading-concept')) body.innerHTML = loadingWorkspace();
    return;
  }
  const visual = body.querySelector('.design-visual');
  if (!visual) return;
  if (previous?.dataset.atelierProcessingOverlay === kind) return;
  previous?.remove();
  const overlay = document.createElement('div');
  overlay.dataset.atelierProcessingOverlay = kind;
  overlay.className = 'atelier-processing-overlay';
  overlay.innerHTML = loadingFrame(kind);
  visual.append(overlay);
}

export function arrangeGallery(gallery, selected) {
  gallery.classList.add('atelier-gallery');
  const photos = [...gallery.querySelectorAll('.design-photo')];
  const thumbnails = document.createElement('div');
  thumbnails.className = 'atelier-thumbnails';
  thumbnails.setAttribute('aria-label', 'Các phiên bản ảnh');
  const chooseView = id => {
    for (const photo of photos) photo.hidden = photo.dataset.imageRun !== id;
    for (const button of thumbnails.children) button.setAttribute('aria-pressed', String(button.dataset.imageRun === id));
  };
  for (const photo of photos) {
    const button = document.createElement('button');
    button.type = 'button'; button.dataset.imageRun = photo.dataset.imageRun;
    button.setAttribute('aria-label', photo.querySelector('img').alt + (photo.dataset.imageRun === selected ? ' · Ảnh đang chọn' : ''));
    const image = photo.querySelector('img').cloneNode(); image.alt = ''; image.width = image.height = 72;
    button.append(image); button.onclick = () => chooseView(photo.dataset.imageRun);
    thumbnails.append(button);
  }
  gallery.append(thumbnails);
  chooseView(photos.some(photo => photo.dataset.imageRun === selected) ? selected : photos[0]?.dataset.imageRun);
}

export function arrangeManagement(panel, root, data, money) {
  const info = panel.querySelector('.design-concept > .design-information');
  const quote = info?.querySelector('[data-atelier-quote]');
  if (!quote) return;
  const state = root.querySelector('.design-state');
  if (state) info.querySelector('[data-atelier-live-state]').replaceChildren(state);
  const price = info.querySelector('[data-atelier-price]');
  const d = data.design;
  price.querySelector('strong').textContent = money(d.confirmed_price_vnd ?? d.estimated_price_vnd);
  price.querySelector('small').textContent = d.confirmed_price_vnd != null ? 'Báo giá chính thức đã được LUMIÈRE xác nhận.' :
    d.estimated_price_vnd != null ? 'Giá dự kiến để tham khảo; chờ LUMIÈRE xác nhận báo giá chính thức.' : 'Chưa đánh giá khả năng sản xuất; chưa có báo giá.';
  const actions = root.querySelector('.design-actions');
  if (actions) {
    const target = panel.querySelector('[data-atelier-management-actions]');
    const message = root.querySelector('.design-feedback');
    target.replaceChildren(...(message ? [message, actions] : [actions]));
  }
  for (const link of root.querySelectorAll('.design-information > a.button')) {
    link.dataset.atelierMovedAction = '';
    (link.textContent === 'Tiếp tục thiết kế' ? panel.querySelector('[data-atelier-creative-actions]') : panel.querySelector('[data-atelier-management-actions]')).append(link);
  }
  quote.append(root);
}

export function clearManagement(panel) {
  panel.querySelector('[data-atelier-management-actions]').replaceChildren();
  panel.querySelectorAll('[data-atelier-moved-action]').forEach(link => link.remove());
}
