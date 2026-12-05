import { arrangeGallery, arrangeManagement, clearManagement, updateProcessing, loadingWorkspace } from "./design-atelier-presentation.js";
// Customer-only persisted workflow. Timers request evidence; they never advance stages.
export const ACTIVE = new Set(['reserved', 'running']);
const IMAGE_FAILURE = 'Chưa sinh được ảnh AI, vui lòng thử lại sau.';
export function stageText(run) {
  if (['failed', 'cancelled', 'unknown'].includes(run.status)) return run.kind === 'image' ? IMAGE_FAILURE : 'Chưa tạo được phương án. Vui lòng thử lại sau.';
  if (run.status === 'succeeded') return run.kind === 'content' ? 'Phương án đã được lưu.' : 'Ảnh AI đã được tạo và lưu riêng cho tài khoản.';
  if (run.kind === 'content') {
    return 'Đang tạo phương án…';
  }
  return 'Đang sinh ảnh AI…';
}

export function mountImageWorkflow(panel, {form, customerId, render, account}) {
  const create = panel.querySelector('[data-exclusive-create]');
  const imageButton = panel.querySelector('[data-exclusive-save]');
  const body = panel.querySelector('[data-exclusive-body]');
  const status = panel.querySelector('[data-exclusive-status]');
  let capabilities = null, design = null, runs = [], selected = null;
  let busy = false, unresolved = false, disposed = false, epoch = 0, controller = null;
  let pollTimer = null, wake = null;
  let capabilityTimer = null;
  let rendering = 0;
  let lastError = '';
  let phase = '';
  let loadingPhase = ''; // Presentation of the existing operation only.
  const imageURLs = new Set();
  const prefix = '/atelier/v1';
  const freshImages = new Set();
  let managementDispose = () => {};
  const feedback = mountFeedback(panel, {request, valid: id => !disposed && !unresolved &&
    runs.some(r => r.id === id && r.design_id === design?.id && r.status === 'succeeded')});
  function buttons() {
    create.disabled = busy || unresolved || !capabilities?.content_enabled;
    create.textContent = busy || unresolved ? (phase === 'image' ? 'Đang sinh ảnh AI…' : 'Đang tạo phương án…') : 'Tạo phương án AI';
    imageButton.disabled = busy || unresolved || !capabilities?.image_enabled || !design?.proposal || !!design?.pricing_snapshot || (design?.status && design.status !== 'ready');
    imageButton.textContent = (busy || unresolved) && phase === 'image' ? 'Đang sinh ảnh AI…' : selected ? 'Tạo lại ảnh AI' : 'Tạo ảnh AI';
    if (!busy && !unresolved && capabilities?.mode === 'account_daily') {
      const quota = capabilities.quota;
      const blocked = !capabilities.content_enabled ? quota.content : !capabilities.image_enabled ? quota.image : null;
      const retry = blocked?.retry_at ? ` Có thể thử lại sau ${new Date(blocked.retry_at).toLocaleString('vi-VN', {timeZone:'Asia/Ho_Chi_Minh'})} (giờ Việt Nam).` : '';
      if (lastError) status.textContent = lastError;
      else if (!design?.proposal && !status.textContent) status.textContent = blocked?.message ? blocked.message + retry :
        `Hôm nay còn ${quota.content?.remaining ?? 0} lượt phương án và ${quota.image?.remaining ?? 0} lượt ảnh.`;
    }
    panel.setAttribute('aria-busy', String(busy));
    updateProcessing(panel, loadingPhase || runs.find(run => ACTIVE.has(run.status))?.kind);
  }
  function clearImages() {
    for (const url of imageURLs) URL.revokeObjectURL(url);
    imageURLs.clear();
  }
  function stop(preserveImages = false) {
    rendering++;
    feedback.cancel(); freshImages.clear();
    epoch++; controller?.abort(); clearTimeout(pollTimer); clearTimeout(capabilityTimer); wake?.(); wake = null;
    if (!preserveImages) clearImages(); busy = false;
  }
  async function request(path, options = {}, signal = controller?.signal) {
    const abort = new AbortController();
    const cancel = () => abort.abort();
    signal?.addEventListener('abort', cancel, {once:true});
    if (signal?.aborted) abort.abort();
    const timeout = setTimeout(cancel, options.method === 'POST' ? 100000 : 10000);
    try {
      const response = await fetch(window.LUMIERE_API.base + path, {
        ...options, signal:abort.signal, credentials:'include', cache:'no-store',
        headers:{...(options.body ? {'Content-Type':'application/json'} : {}), ...(options.headers || {})}
      });
      if (response.status === 404 && options.missingOK) return null;
      if (!response.ok) {
        let detail; try { detail = (await response.json()).detail; } catch {}
        const retry = detail?.retry_at ? ` Có thể thử lại sau ${new Date(detail.retry_at).toLocaleString('vi-VN', {timeZone:'Asia/Ho_Chi_Minh'})} (giờ Việt Nam).` : '';
        const error = Error(response.status === 401 || response.status === 403 ? 'Phiên khách hàng không còn hợp lệ.' : response.status === 429 && detail?.message ? detail.message + retry : 'Yêu cầu chưa hoàn thành; hãy kiểm tra trạng thái đã lưu trước khi tạo thêm.');
        error.httpStatus = response.status; throw error;
      }
      return options.blob ? response.blob() : response.json();
    } finally {
      clearTimeout(timeout); signal?.removeEventListener('abort', cancel);
    }
  }
  async function showImages(ticket, renderingTicket) {
    const successful = runs.filter(r => r.kind === 'image' && r.status === 'succeeded' && r.image?.available)
      .sort((a,b) => Number(b.id === selected) - Number(a.id === selected) || b.version - a.version);
    const gallery = document.createElement('div'); gallery.className = 'design-visual';
    gallery.setAttribute('aria-label', 'Lịch sử ảnh thiết kế');
    for (const run of successful) {
      const raw = await request(`${prefix}/runs/${encodeURIComponent(run.id)}/image`, {blob:true});
      if (ticket !== epoch || renderingTicket !== rendering || disposed) return;
      const url = URL.createObjectURL(raw); imageURLs.add(url);
      const figure = document.createElement('figure'); figure.className = 'design-photo'; figure.dataset.imageRun = run.id;
      const img = document.createElement('img'); img.width = run.image.width; img.height = run.image.height;
      img.addEventListener('load', () => {
        if (ticket === epoch && renderingTicket === rendering && !disposed && caption.isConnected &&
            run.status === 'succeeded') { freshImages.delete(run.id); feedback.loaded(run, caption); }
      }, {once:true});
      img.src = url;
      img.alt = `Ảnh AI của thiết kế · phiên bản ${run.version}`;
      const caption = document.createElement('figcaption'); caption.textContent = `Ảnh AI · Phiên bản ${run.version}` +
        (run.feedback?.rating ? ` · Đã đánh giá ${run.feedback.rating}/5` : '');
      const choose = document.createElement('button'); choose.className = 'button button-outline'; choose.type = 'button';
      choose.textContent = run.id === selected ? 'Ảnh đang chọn' : 'Chọn ảnh này';
      choose.setAttribute('aria-pressed', String(run.id === selected));
      const frozen = !!design.pricing_snapshot || (design.status && design.status !== 'ready');
      choose.disabled = busy || unresolved || frozen;
      choose.dataset.frozen = frozen ? 'true' : 'false';
      choose.addEventListener('click', async () => {
        if (busy || unresolved || frozen) return;
        feedback.cancel(); freshImages.clear();
        busy = true; buttons(); choose.disabled = true;
        try {
          await account();
          await request(`${prefix}/designs/${design.id}/selected-image`, {method:'POST',body:JSON.stringify({run_id:run.id})});
          selected = run.id;
          await refresh(design.id, epoch);
        } catch (error) { status.textContent = error.message; }
        finally { busy = false; buttons(); for (const b of body.querySelectorAll('.design-photo button')) b.disabled = unresolved || b.dataset.frozen === 'true'; }
      });
      figure.append(img, caption, choose);
      if (run.similarity?.exact_duplicate || run.similarity?.near_duplicate) {
        const message = document.createElement('p');
        message.textContent = run.similarity.exact_duplicate ? 'Ảnh trùng với phiên bản trước.' : 'Ảnh có hình thức gần giống phiên bản trước.';
        message.textContent += ' Ngưỡng so sánh tạm thời, chưa được đánh giá bởi con người; không đánh giá chất lượng thiết kế.';
        figure.append(message);
      }
      gallery.append(figure);
    }
    if (ticket === epoch && renderingTicket === rendering && !disposed && successful.length) {
      arrangeGallery(gallery, selected);
      body.querySelector('.design-visual')?.replaceWith(gallery);
      for (const figure of gallery.querySelectorAll('.design-photo')) {
        const img = figure.querySelector('img'), run = successful.find(item => item.id === figure.dataset.imageRun);
        if (img.complete && img.naturalWidth) feedback.loaded(run, figure.querySelector('figcaption'));
      }
      updateProcessing(panel, loadingPhase || runs.find(run => ACTIVE.has(run.status))?.kind);
      const notice = panel.querySelector('.design-demo-notice');
      if (notice) notice.textContent = 'Ảnh AI đã được tạo và lưu riêng cho tài khoản. Giá chế tác chưa xác định; chưa xác nhận sản xuất.';
    }
  }
  async function refresh(id, ticket) {
    const renderingTicket = ++rendering;
    const data = await request(`${prefix}/designs/${encodeURIComponent(id)}`);
    if (ticket !== epoch || renderingTicket !== rendering || disposed) return;
    const sameDesign = design?.id === data.design.id;
    design = data.design; runs = data.runs; selected = design.selected_generation_id;
    form.atelierIntent?.setDesign?.(design.id);
    unresolved = runs.some(r => ACTIVE.has(r.status) || r.status === 'unknown');
    const previousURLs = new Set(imageURLs);
    const previousVisual = body.querySelector('.design-visual');
    if (design.proposal) {
      managementDispose(); clearManagement(panel);
      body.innerHTML = render(design.proposal);
      const notice = panel.querySelector('.design-demo-notice');
      if (notice) notice.textContent = 'Phương án đã được lưu. Chưa có ảnh AI cho thiết kế này; giá chế tác chưa xác định.';
      // Keep the previous authenticated image usable while history refreshes.
      if (previousVisual && sameDesign && runs.some(r => r.kind === 'image' && r.status === 'succeeded' && r.image?.available)) body.querySelector('.design-visual')?.replaceWith(previousVisual);
    }
    if (design.status && design.proposal) {
      const {mountDetail, money} = await import('./atelier-management.js?v=20261205p27autoflow');
      if (ticket !== epoch || renderingTicket !== rendering || disposed) return;
      const management = document.createElement('div');body.append(management);
      managementDispose = mountDetail(management, data, {compact:true,reload:()=>refresh(design.id,epoch)});
      arrangeManagement(panel, management, data, money);
    }
    const latest = runs.at(-1);
    if (latest) {
      phase = latest.kind;
      status.textContent = stageText(latest);
      if (['failed','unknown','cancelled'].includes(latest.status)) lastError = stageText(latest);
      else lastError = '';
      if (!unresolved) form.atelierIntent?.setPending?.(null);
      if (design.proposal && latest.kind === 'content' && latest.status === 'succeeded' && !form.atelierIntent?.workflow?.()?.autoImage) {
        lastError = status.textContent = 'Phương án đã được lưu. ' + IMAGE_FAILURE;
      }
    }
    buttons(); await showImages(ticket, renderingTicket);
    if (ticket === epoch && renderingTicket === rendering && !disposed && design.proposal) for (const url of previousURLs) {
      URL.revokeObjectURL(url); imageURLs.delete(url);
    }
  }
  function pause(signal) {
    return new Promise(resolve => {
      wake = resolve; pollTimer = setTimeout(() => {wake = null; resolve();}, 2000);
      if (signal.aborted) { clearTimeout(pollTimer); wake = null; resolve(); }
    });
  }
  async function observe(key, operation, ticket) {
    for (let attempt = 0; attempt < 60 && ticket === epoch && !disposed && unresolved; attempt++) {
      const data = await request(`${prefix}/requests/${encodeURIComponent(key)}?operation=${operation}`, {missingOK:true});
      if (ticket !== epoch || disposed) return;
      if (data) {
        if (operation !== 'content_generate') freshImages.add(data.run.id);
        unresolved = ACTIVE.has(data.run.status) || data.run.status === 'unknown';
        phase = data.run.kind;
        status.textContent = stageText(data.run);
        if (!ACTIVE.has(data.run.status)) { await refresh(data.run.design_id, ticket); return; }
      }
      await pause(controller.signal);
    }
    if (ticket === epoch && !disposed && unresolved) status.textContent = 'Đã dừng theo dõi tự động. Tải lại để kiểm tra trạng thái đã lưu; yêu cầu không được tự gửi lại.';
  }
  async function submit(path, payload, operation) {
    if (busy || unresolved || disposed) return;
    lastError = '';
    feedback.cancel(); freshImages.clear();
    phase = operation === 'content_generate' ? 'content' : 'image';
    loadingPhase = phase;
    busy = true; buttons();
    controller = new AbortController(); const ticket = ++epoch;
    const key = crypto.randomUUID();
    status.textContent = phase === 'content' ? 'Đang tạo phương án…' : 'Phương án đã được lưu. Ảnh AI đang được tạo. Đang sinh ảnh AI…';
    try {
      await account();
      await loadCapabilities();
      if (ticket !== epoch || disposed) return;
      if (!capabilities?.[operation === 'content_generate' ? 'content_enabled' : 'image_enabled']) {
        const info = capabilities?.quota?.[operation === 'content_generate' ? 'content' : 'image'];
        const retry = info?.retry_at ? ` Có thể thử lại sau ${new Date(info.retry_at).toLocaleString('vi-VN', {timeZone:'Asia/Ho_Chi_Minh'})} (giờ Việt Nam).` : '';
        throw Error((info?.message || 'Vui lòng kiểm tra hạn mức sử dụng.') + retry);
      }
      unresolved = true;
      form.atelierIntent?.setPending?.({key,operation});
      if (operation !== 'content_generate') form.atelierIntent?.setAutoImage?.(false);
      // The POST is sent once. GET polling can find its committed reservation
      // while synchronous provider work is still running or the response is lost.
      const post = request(path, {method:'POST', headers:{'Idempotency-Key':key},
        ...(payload ? {body:JSON.stringify(payload)} : {})}).then(data => ({data}), error => ({error}));
      const observation = observe(key, operation, ticket).catch(() => {
        if (ticket === epoch && !disposed) status.textContent = 'Chưa xác minh được trạng thái. Tải lại để kiểm tra; không tự gửi lại yêu cầu.';
      });
      const result = await post;
      if (ticket !== epoch || disposed) return;
      if (result.data) {
        if (operation !== 'content_generate') freshImages.add(result.data.run.id);
        await refresh(result.data.run.design_id, ticket);
      }
      // A rejected/unavailable request may have no durable run at all.
      if (result.error) {
        const stored = await request(`${prefix}/requests/${key}?operation=${operation}`, {missingOK:true});
        if (!stored && [400,401,403,409,422,429].includes(result.error.httpStatus)) {
          form.atelierIntent?.setPending?.(null);
          unresolved = false; clearTimeout(pollTimer); wake?.(); lastError = status.textContent = operation === 'content_generate' ? result.error.message : 'Phương án đã được lưu. ' + IMAGE_FAILURE;
        } else if (!stored) status.textContent = 'Chưa xác định yêu cầu đã được ghi nhận. Đang kiểm tra trạng thái; không gửi lại.';
      }
      await observation;
    } catch (error) {
      if (ticket === epoch && !disposed) {
        if (operation !== 'content_generate') form.atelierIntent?.setAutoImage?.(false);
        lastError = status.textContent = operation === 'content_generate' ? error.message : 'Phương án đã được lưu. ' + IMAGE_FAILURE;
      }
    } finally {
      if (ticket === epoch && !disposed) {
        if (operation === 'content_generate' && !unresolved && !design?.proposal) {
          form.atelierIntent?.setAutoImage?.(false);
          body.innerHTML = '<div class="design-empty" data-ai-placeholder><h3>Chưa có ảnh AI</h3><p>Chưa tạo được phương án. Vui lòng thử lại sau.</p></div>';
          const notice = panel.querySelector('.design-demo-notice');
          if (notice) notice.textContent = 'Chưa tạo được phương án. Chưa có ảnh AI cho brief này.';
        }
        loadingPhase = '';
        busy = false; buttons(); for (const b of body.querySelectorAll('.design-photo button')) b.disabled = unresolved || b.dataset.frozen === 'true';
        await loadCapabilities();
      }
    }
  }
  async function autoImage() {
    if (disposed || busy || unresolved || !form.atelierIntent?.workflow?.()?.autoImage) return;
    const content = runs.find(r => r.kind === 'content' && r.status === 'succeeded');
    if (!design?.proposal || !content || runs.some(r => r.kind === 'image')) {
      form.atelierIntent?.setAutoImage?.(false); return;
    }
    await submit(`${prefix}/designs/${design.id}/images`, {parent_content_run_id:content.id}, 'image_generate');
  }
  async function generate() {
    if (!capabilities?.persistence_enabled || !capabilities.content_enabled || busy || unresolved) return;
    if (!form.atelierIntent || !form.reportValidity()) return;
    const startingEpoch = epoch;
    busy = true; phase = 'content'; loadingPhase = 'content'; buttons();
    status.textContent = 'Đang tạo phương án…';
    try {
      await account(); await form.atelierIntent.save();
      if (startingEpoch !== epoch || disposed) return;
      const intent = form.atelierIntent.state();
      // This click starts a new current design; earlier successes remain in history.
      managementDispose(); clearManagement(panel); clearImages(); design = null; runs = []; selected = null;
      body.innerHTML = loadingWorkspace();
      const notice = panel.querySelector('.design-demo-notice');
      if (notice) notice.textContent = 'Đang tạo phương án… Chưa có ảnh AI cho phương án mới.';
      form.atelierIntent.setDesign?.(null);
      form.atelierIntent.setAutoImage?.(true);
      busy = false;
      await submit(`${prefix}/designs`, {...intent,strategy:'hybrid',variation:0}, 'content_generate');
      await autoImage();
    } catch (error) { if (startingEpoch === epoch && !disposed) {busy = false; lastError = status.textContent = error.message;} }
    finally { if (!disposed) { loadingPhase = ''; buttons(); } }
  }
  create.addEventListener('click', generate);
  imageButton.addEventListener('click', async () => {
    if (!capabilities?.image_enabled || !design || busy || unresolved) return;
    if (selected) await submit(`${prefix}/runs/${selected}/regenerate`, null, 'image_regenerate');
    else {
      const content = runs.find(r => r.kind === 'content' && r.status === 'succeeded');
      if (content) await submit(`${prefix}/designs/${design.id}/images`, {parent_content_run_id:content.id}, 'image_generate');
    }
  });
  async function loadCapabilities() {
    if (disposed) return;
    const ticket = epoch;
    clearTimeout(capabilityTimer);
    try {
      const data = await request(`${prefix}/capabilities`);
      if (ticket !== epoch || disposed) return;
      capabilities = data;
      buttons();
    } catch { if (ticket !== epoch || disposed) return; capabilities = null; buttons(); }
    // Observe eligibility/rate/expiry; never dispatch or confirm automatically.
    if (!disposed) capabilityTimer = setTimeout(loadCapabilities,5000);
  }
  async function initialize() {
    controller = new AbortController();
    let ticket = epoch;
    try {
      await account();
      await form.atelierIntent?.ready;
      if (disposed) return;
      ticket = epoch;
      await loadCapabilities();
      if (ticket !== epoch || !capabilities?.persistence_enabled || disposed) return;
      const signal = controller.signal;
      buttons();
      status.textContent = capabilities.content_enabled ? 'Có thể tạo nội dung thiết kế được lưu riêng cho tài khoản.' : 'Tạo thiết kế hiện chưa được bật. Lịch sử đã lưu vẫn có thể xem.';
      const workflow=form.atelierIntent?.workflow?.();
      let currentDesign=workflow?.designId;
      if(workflow?.pending){
        const found=await request(`${prefix}/requests/${encodeURIComponent(workflow.pending.key)}?operation=${workflow.pending.operation}`,{missingOK:true});
        if (ticket !== epoch || disposed) return;
        currentDesign=found?.run?.design_id || currentDesign;
        if(!found){unresolved=true;buttons();status.textContent='Yêu cầu trước chưa xác định trạng thái. Kiểm tra Thiết kế của tôi; hệ thống không gửi lại.';}
      }
      if (currentDesign) {
        await refresh(currentDesign, ticket);
        if (ticket !== epoch || disposed) return;
        const active = runs.find(r => ACTIVE.has(r.status));
        if (active) {
          // Reload polls a known run, never repeats its POST.
          for (let i=0; i<60 && ticket === epoch && !disposed && ACTIVE.has(active.status); i++) {
            await pause(signal);
            if (ticket !== epoch || disposed) return;
            const data = await request(`${prefix}/runs/${active.id}`, {}, signal);
            if (ticket !== epoch || disposed) return;
            Object.assign(active,data.run); status.textContent = stageText(active);
          }
          if (ticket !== epoch || disposed) return;
          await refresh(active.design_id,ticket);
        }
        if (ticket !== epoch || disposed) return;
        // Restoring a saved workflow observes existing runs only.
      }
    } catch { if (ticket === epoch && capabilities?.persistence_enabled && !disposed) status.textContent = 'Chưa tải được trạng thái đã lưu. Không có yêu cầu tạo ảnh được gửi.'; }
  }
  const ready = initialize();
  form.addEventListener('atelier-resume-design',()=>{if(!busy&&!unresolved)initialize();});
  const resume = () => { if (!disposed && !document.hidden) {wake?.(); loadCapabilities();} };
  document.addEventListener('visibilitychange',resume);
  window.addEventListener('focus',resume);
  window.addEventListener('pagehide', () => {disposed = true; managementDispose(); clearManagement(panel); stop();}, {once:true});
  window.addEventListener('beforeunload', () => {disposed = true; stop();}, {once:true});
  return {ready, generate, active:() => capabilities?.persistence_enabled === true,
    reset(message, briefChanged = false) {
      if ((busy || unresolved) && !briefChanged) {status.textContent = 'Yêu cầu đang được xử lý. Chờ trạng thái đã lưu; không gửi thêm.'; return false;}
      managementDispose(); clearManagement(panel); stop(); body.innerHTML = '<div class="design-empty" data-ai-placeholder><h3>Chưa có ảnh AI</h3><p>Tạo phương án AI cho brief hiện tại. Lịch sử thành công vẫn được giữ trong tài khoản.</p></div>';design = null; runs = []; selected = null; unresolved = false; lastError = ''; phase = ''; loadingPhase = ''; buttons();
      const notice = panel.querySelector('.design-demo-notice');
      if (notice) notice.textContent = 'Chưa có ảnh AI cho brief này. Phương án và ảnh thành công trước vẫn được giữ trong tài khoản.';
      form.atelierIntent?.setAutoImage?.(false);
      form.atelierIntent?.setDesign?.(null);form.atelierIntent?.setPending?.(null);
      buttons(); controller = new AbortController();
      status.textContent = message || 'Brief đã thay đổi. Phương án và ảnh thành công trước vẫn được giữ trên tài khoản.';
      if (!disposed) loadCapabilities(); return true; }};
}

// A prompt belongs to an actual newly requested image, never history/selection.
export function mountFeedback(panel, {request, valid}) {
  const handled = new Set();
  let timer = null, dialog = null, current = null, currentCaption = null, currentRun = null, serial = 0;
  function cancel() {
    serial++; clearTimeout(timer); timer = null;
    dialog?.close(); dialog?.remove(); dialog = null; current = null; currentCaption = null; currentRun = null;
  }
  function loaded(run, caption) {
    if (run.feedback?.rating || handled.has(run.id)) return;
    if (current === run.id && dialog) {currentCaption = caption; currentRun = run; return;}
    if (caption.querySelector('[data-feedback-open]')) return;
    const open = document.createElement('button'); open.type = 'button'; open.className = 'button button-outline';
    open.textContent = 'Đánh giá ảnh'; open.dataset.feedbackOpen = run.id; caption.append(open);
    open.onclick = () => {
      if (!valid(run.id) || !caption.isConnected) return;
      cancel(); const ticket = serial; current = run.id; currentCaption = caption; currentRun = run;
      dialog = document.createElement('dialog'); dialog.className = 'atelier-feedback panel';
      dialog.setAttribute('aria-label', `Đánh giá ảnh phiên bản ${run.version}`);
      dialog.innerHTML = `<form><h3>Đánh giá ảnh phiên bản ${run.version}</h3>
        <fieldset class="atelier-stars"><legend>Chọn từ 1 đến 5 sao</legend>${[1,2,3,4,5].map(n =>
          `<label aria-label="${n} sao"><input type="radio" name="rating" value="${n}" required><span aria-hidden="true">★</span><span class="sr-only">${n} sao</span></label>`).join(' ')}</fieldset>
        <div class="field"><label>Bình luận (tùy chọn)<textarea name="comment" maxlength="2000" rows="4"></textarea></label></div>
        <p role="status" data-feedback-message></p><div class="design-actions">
        <button class="button button-dark" type="submit">Gửi đánh giá</button>
        <button class="button button-outline" type="button" data-feedback-skip>Bỏ qua</button></div></form>`;
      const local = dialog, form = local.querySelector('form'), message = local.querySelector('[data-feedback-message]');
      const stars = [...form.querySelectorAll('.atelier-stars label')];
      const paintStars = rating => stars.forEach((star, i) => star.dataset.filled = String(i < rating));
      for (const [i, star] of stars.entries()) star.addEventListener('mouseenter', () => paintStars(i + 1));
      form.querySelector('.atelier-stars').addEventListener('mouseleave', () => paintStars(Number(new FormData(form).get('rating'))));
      form.addEventListener('change', () => paintStars(Number(new FormData(form).get('rating'))));
      let frozen = null, sending = false;
      const skip = () => {handled.add(run.id); cancel();};
      local.querySelector('[data-feedback-skip]').onclick = skip;
      local.addEventListener('cancel', event => {event.preventDefault(); skip();});
      form.onsubmit = async event => {
        event.preventDefault();
        if (sending || ticket !== serial || current !== run.id || !valid(run.id)) return;
        if (!frozen) {
          if (!form.reportValidity() || [...form.elements.comment.value].length > 2000) return;
          frozen = {rating:Number(new FormData(form).get('rating')),comment:form.elements.comment.value || null};
        }
        sending = true;
        for (const field of form.querySelectorAll('input,textarea,button[type=submit]')) field.disabled = true;
        try {
          const result = await request(`/atelier/v1/runs/${encodeURIComponent(run.id)}/feedback`,
            {method:'POST',body:JSON.stringify(frozen)});
          if (ticket !== serial || current !== run.id) return;
          currentRun.feedback = result; handled.add(run.id);
          currentCaption.textContent = `Phiên bản ${run.version} · Đã đánh giá ${result.rating}/5`;
          cancel();
        } catch {
          if (ticket === serial) message.textContent = 'Chưa xác nhận lưu. Gửi lại sẽ dùng cùng đánh giá; nội dung đã khóa để tránh ghi đè.';
        } finally {
          sending = false;
          local.querySelector('button[type=submit]').disabled = false;
        }
      };
      panel.append(local); local.showModal();
    };
  }
  return {loaded,cancel};
}
