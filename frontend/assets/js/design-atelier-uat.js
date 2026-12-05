// Optional supervised local flow. Authorization and sequence come from server.
export function mountLocalUAT(panel, {form, customerId, request, account, status, reload}) {
  const box = document.createElement('section'); box.className = 'atelier-local-uat';
  const prepare = document.createElement('button'); prepare.type = 'button';
  prepare.className = 'button button-outline'; prepare.textContent = 'Xác nhận brief cho UAT';
  prepare.hidden = String(customerId) !== '13';
  const output = document.createElement('pre'); output.hidden = true; output.style.whiteSpace = 'pre-wrap';
  const close = document.createElement('button'); close.type = 'button'; close.hidden = true;
  close.className = 'button button-outline'; close.textContent = 'Dừng trải nghiệm AI';
  box.append(prepare, close, output); panel.append(box);
  let disposed = false, preparing = false, action = null;
  let active = false, demo = false;
  let pack = {}, preparedBinding = null;
  prepare.onclick = async () => {
    if (preparing || disposed || !form.reportValidity()) return;
    preparing = true; prepare.disabled = true;
    try {
      await account(); await form.atelierIntent.save();
      const state = form.atelierIntent.state();
      const saved = await request('/atelier/v1/local-acceptance/prepare-brief', {method:'POST', body:JSON.stringify({...state,strategy:'hybrid',variation:0})});
      if (preparedBinding !== state.session_binding) pack = {};
      preparedBinding = state.session_binding;
      pack[saved.brief.intent.form.category] = saved.brief;
      output.textContent = JSON.stringify({owner_id:customerId, browser_briefs:['1','2','3','4'].map(k=>pack[k] || null)}, null, 2);
      output.hidden = false;
      status.textContent = `Đã xác nhận ${Object.keys(pack).length}/4 brief cho UAT. Chuyển bốn brief này cho người giám sát để duyệt; chưa gọi AI. Thay đổi brief cần xác nhận lại.`;
    } catch { pack = {}; output.textContent = ''; output.hidden = true; status.textContent = 'Chưa xác nhận được brief UAT. Lưu brief hiện tại và kiểm tra lại; chưa gọi AI.'; }
    finally { preparing = false; prepare.disabled = false; }
  };
  close.onclick = async () => {
    if (!window.confirm('Dừng campaign hiện tại? Không gửi lại yêu cầu AI.')) return;
    await stop();
  };
  async function stop() {
    try { await account(); await request('/atelier/v1/local-acceptance/close', {method:'POST'}); }
    catch { /* The supervisor still closes/revokes on failure or expiry. */ }
    action = null; close.hidden = true;
    status.textContent = 'Đã dừng trải nghiệm. Không tạo lại yêu cầu; giữ lịch sử và báo người giám sát.';
    await reload();
  }
  return {
    update(capabilities) {
      active = capabilities?.local_acceptance?.active === true; demo = capabilities?.local_acceptance?.mode === 'demo';
      action = capabilities?.local_acceptance?.action || null; close.hidden = !active;
      prepare.hidden = demo || String(customerId) !== '13';
      if (demo) output.hidden = true;
    },
    async confirmation(operation, path) {
      await reload();
      if (demo && active) return null; // Normal authenticated demo admission owns the live brief/lineage binding.
      if (!action && active) throw Error('Bước UAT chưa sẵn sàng; không gửi thêm yêu cầu AI.');
      if (!action) return null; // Production flow retains its own authorization.
      const expected = action.operation === 'content_generate' ? '/designs' : action.operation === 'image_generate' ? `/designs/${action.design_id}/images` : `/runs/${action.parent_run_id}/regenerate`;
      if (action.operation !== operation || !path.endsWith(expected)) throw Error('Thao tác khác bước UAT được duyệt. Hãy mở đúng thiết kế.');
      if (!window.confirm('Tôi đã kiểm tra brief và kết quả bước trước, chấp nhận tiếp tục đúng một thao tác AI đã được duyệt. Dừng nếu kết quả lỗi, thiếu nguồn hoặc chưa rõ.')) return false;
      const reply = await request('/atelier/v1/local-acceptance/confirm', {method:'POST',body:JSON.stringify({accepted_previous_run_id:action.previous_run_id})});
      return reply.confirmation;
    },
    target: () => action,
    stop,
    dispose() { disposed = true; box.remove(); }
  };
}
