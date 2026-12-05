// Admin APIs enforce authorization. All values and comments use textContent.
export function mountResearch(root) {
  root.className = 'panel ad-research';
  root.innerHTML = `<div class="ad-titlebar"><div><h2 data-title>Thống kê AI</h2><p>Dữ liệu thật theo bộ lọc · Tối đa 5.000 lượt ảnh mỗi dataset.</p></div></div>
    <form class="toolbar ad-filters"><label>Từ ngày <input name="start" type="date"></label>
    <label>Đến hết ngày <input name="end" type="date"></label>
    <label>Loại <select name="category"><option value="">Tất cả</option><option value="1">Nhẫn</option>
    <option value="2">Dây chuyền</option><option value="3">Bông tai</option><option value="4">Vòng tay</option></select></label>
    <label>Model <input name="model" maxlength="160" placeholder="Tên model"></label><label>Trạng thái <select name="status">
    <option value="">Tất cả</option>${['queued','reserved','running','succeeded','failed','unknown','cancelled'].map(s=>`<option>${s}</option>`).join('')}</select></label>
    <button class="button button-dark">Lọc</button><button class="button button-outline" type="button" data-export>Xuất CSV</button></form>
    <p role="status" data-message></p>
    <div data-view="research"><div class="ad-kpis" data-kpis></div>
      <div class="ad-chart-grid"><section class="ad-chart-panel"><h3>Trạng thái sinh ảnh</h3><div data-statuses></div></section>
      <section class="ad-chart-panel"><h3>Loại trang sức</h3><div data-categories></div></section></div>
      <section class="ad-resource-section"><h3>Tài nguyên AI</h3><p class="ad-note">Provider / model, token và chi phí được hiển thị theo từng đơn vị và cơ sở đo; ô thiếu không được xem là 0.</p>
      <p class="ad-note">Phạm vi content_ancestor: các lượt tạo nội dung tổ tiên duy nhất của ảnh đã lọc; thời gian hoặc model của lượt nội dung có thể nằm ngoài bộ lọc ảnh.</p>
      <div class="ad-table-wrap" role="region" aria-label="Tài nguyên AI" tabindex="0"><table class="ad-table" data-resources></table></div></section>
      <details class="ad-technical"><summary>Chi tiết kỹ thuật · Similarity / pHash</summary>
      <p data-similarity-summary></p><div class="ad-table-wrap" role="region" aria-label="Nhóm similarity" tabindex="0"><table class="ad-table" data-similarity></table></div>
      <p class="ad-note">Các nhóm, ngưỡng và điểm similarity là kết quả API cung cấp.</p></details>
    </div>
    <div data-view="feedback" hidden><div class="ad-kpis ad-rating-kpis" data-rating-kpis></div>
      <section class="ad-chart-panel"><h3>Phân bố đánh giá</h3><div data-ratings></div></section>
      <h3>Phản hồi khách hàng</h3><p class="ad-note" data-feedback-note></p>
      <div class="ad-table-wrap" role="region" aria-label="Phản hồi khách hàng" tabindex="0"><table class="ad-table ad-feedback-table" data-feedback></table></div>
    </div>
    <p class="ad-disclaimer">Rating phản ánh sự hài lòng, không phải độ chính xác ngữ nghĩa. pHash phản ánh độ giống hình ảnh, không phải chất lượng thiết kế. Chưa có đánh giá thủ công về tuân thủ thuộc tính.</p>`;
  const form = root.querySelector('form'), message = root.querySelector('[data-message]');
  const text=(parent,tag,value,className)=>{const el=document.createElement(tag);el.textContent=value??'Chưa có dữ liệu';if(className)el.className=className;parent.append(el);return el;};
  const states={queued:'Đang chờ',reserved:'Đã giữ lượt',running:'Đang xử lý',succeeded:'Thành công',failed:'Thất bại',unknown:'Chưa xác định',cancelled:'Đã hủy'};
  const metrics={input_tokens:'Token đầu vào',output_tokens:'Token đầu ra',total_tokens:'Tổng token',reasoning_tokens:'Token suy luận',neurons:'Neurons',estimated_cost:'Chi phí dự kiến',actual_cost:'Chi phí thực tế'};
  let controller = null, serial = 0;
  function setView(view){
    const selected=view==='feedback'?'feedback':'research';
    root.querySelector('[data-title]').textContent=selected==='feedback'?'Đánh giá khách hàng':'Thống kê AI';
    for(const panel of root.querySelectorAll('[data-view]'))panel.hidden=panel.dataset.view!==selected;
  }
  function query() {
    const params = new URLSearchParams();
    for (const [key, value] of new FormData(form)) if (value) {
      if (key === 'start' || key === 'end') {
        const date = new Date(value+'T00:00:00+07:00');
        if (key === 'end') date.setUTCDate(date.getUTCDate()+1);
        params.set(key,date.toISOString());
      } else params.set(key,value);
    }
    return params;
  }
  function table(selector, headers, values) {
    const target = root.querySelector(selector); target.replaceChildren();
    const caption=document.createElement('caption');caption.textContent=target.hasAttribute('data-feedback')?'Phản hồi mới nhất trong dataset':target.hasAttribute('data-similarity')?'Các nhóm similarity từ API':'Tài nguyên theo provider / model';target.append(caption);
    const head = target.createTHead().insertRow();
    for (const label of headers) { const th=document.createElement('th'); th.textContent=label; th.scope='col';head.append(th); }
    const body = target.createTBody();
    if(!values.length){const cell=body.insertRow().insertCell();cell.colSpan=headers.length;cell.textContent='Chưa có dữ liệu theo bộ lọc đã chọn.';cell.className='ad-no-results';}
    for (const valuesRow of values) {
      const tr = body.insertRow();
      for (const value of valuesRow) tr.insertCell().textContent = value ?? 'Chưa có dữ liệu';
    }
  }
  function kpis(selector,values){
    const target=root.querySelector(selector);target.replaceChildren();
    for(const [label,value,note] of values){const item=text(target,'div','','ad-kpi');text(item,'span',label);text(item,'strong',value);if(note)text(item,'small',note);}
  }
  function chart(selector,entries){
    const target=root.querySelector(selector);target.replaceChildren();
    if(!entries.length){text(target,'p','Chưa có dữ liệu.','ad-note');return;}
    const max=Math.max(1,...entries.map(([,v])=>Number(v)||0));
    for(const [label,value] of entries){
      const row=text(target,'div','','ad-bar-row');row.setAttribute('aria-label',`${label}: ${value??'Chưa có dữ liệu'}`);
      text(row,'span',label,'ad-bar-label');const track=text(row,'div','','ad-bar-track');track.setAttribute('aria-hidden','true');
      const bar=text(track,'span','','ad-bar');bar.style.width=`${Math.max(0,Math.min(100,(Number(value)||0)/max*100))}%`;
      text(row,'strong',value,'ad-bar-value');
    }
  }
  function display(data){
    kpis('[data-kpis]',[['Tổng lượt sinh ảnh',data.total],['Thành công',data.statuses?.succeeded??0],
      ['Thời gian trung bình',data.average_latency_ms==null?null:`${new Intl.NumberFormat('vi-VN',{maximumFractionDigits:1}).format(data.average_latency_ms)} ms`,`${data.latency_samples??0} mẫu thời gian hợp lệ`],
      ['Mẫu similarity',data.similarity_samples],['Trùng chính xác',data.exact_duplicates],['Gần trùng',data.near_duplicates]]);
    chart('[data-statuses]',Object.entries(data.statuses||{}).map(([key,value])=>[states[key]||key,value]));
    chart('[data-categories]',Object.entries(data.categories||{}));
    kpis('[data-rating-kpis]',[['Điểm trung bình',data.average_rating==null?null:`${new Intl.NumberFormat('vi-VN',{maximumFractionDigits:2}).format(data.average_rating)} / 5`],['Lượt đánh giá',data.rated],['Lượt ảnh trong dataset',data.total]]);
    chart('[data-ratings]',[5,4,3,2,1].map(star=>[`${star} sao`,data.rating_distribution?.[String(star)]??0]));
    root.querySelector('[data-similarity-summary]').textContent=`Trùng chính xác: ${data.exact_duplicates??'Chưa có dữ liệu'} · Gần trùng: ${data.near_duplicates??'Chưa có dữ liệu'} · Mẫu similarity: ${data.similarity_samples??'Chưa có dữ liệu'}`;
    table('[data-similarity]',['Thuật toán','Phiên bản','Ngưỡng (%)','Mẫu','Similarity trung bình (%)'],
      (data.similarity_groups||[]).map(g=>[g.algorithm,g.version,g.threshold_percent,g.samples,g.average_similarity_percent]));
    table('[data-resources]',['Phạm vi','Provider / model','Đơn vị','Cơ sở đo (basis)','Tổng','Mẫu','Thiếu','Tiền tệ'],
      (data.resources||[]).map(r=>[r.scope,[r.provider,r.model].filter(Boolean).join(' / ')||null,metrics[r.metric]||r.metric,r.basis,r.sum,r.samples,r.missing,r.currency]));
    root.querySelector('[data-feedback-note]').textContent=`Hiển thị tối đa ${data.feedback_limit??'Chưa xác định'} feedback mới nhất trong dataset.`+
      (data.feedback_has_more?' Còn feedback khác; thu hẹp bộ lọc để xem.':'');
    table('[data-feedback]',['Run ẩn danh','Phiên bản','Loại','Sao','Bình luận','Ngày'],
      (data.feedback||[]).map(r=>[r.run_id,r.image_version,r.category,r.rating,r.comment,r.feedback_at]));
  }
  async function load(exporting=false) {
    controller?.abort(); controller = new AbortController(); const ticket=++serial;
    message.textContent='Đang tải…';
    try {
      const actor = await window.LUMIERE_API.me();
      if(ticket!==serial)return;
      if (actor.role !== 'admin') throw Error('Chỉ Admin được truy cập Research.');
      const response = await fetch(window.LUMIERE_API.base+'/admin/atelier/research'+(exporting?'/export.csv':'')+'?'+query(),
        {credentials:'include',cache:'no-store',signal:controller.signal});
      if (!response.ok) throw Error(response.status===422?'Bộ lọc không hợp lệ hoặc vượt 5.000 ảnh; hãy thu hẹp khoảng dữ liệu.':'Không thể tải dữ liệu Research.');
      if (exporting) {
        const blob=await response.blob(); if(ticket!==serial)return;
        const url=URL.createObjectURL(blob), link=document.createElement('a');
        link.href=url;link.download='atelier-research.csv';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
        message.textContent='Đã xuất CSV.'; return;
      }
      const data=await response.json(); if(ticket!==serial)return;
      message.textContent=data.empty?'Chưa có dữ liệu.':'Dữ liệu theo bộ lọc đã chọn.';
      display(data);
    } catch(error) {if(ticket===serial && error.name!=='AbortError') message.textContent=error.message;}
  }
  form.onsubmit=event=>{event.preventDefault();if(form.reportValidity())load();};
  root.querySelector('[data-export]').onclick=()=>load(true);
  window.addEventListener('pagehide',()=>{serial++;controller?.abort();},{once:true});
  load();
  return {setView};
}
