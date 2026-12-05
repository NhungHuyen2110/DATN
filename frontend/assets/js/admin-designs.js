import {STATES,money,request,mountDetail} from './atelier-management.js?v=20261204p25';
import {mountResearch} from './atelier-research.js';
export function mountAdminDesigns(mount) {
  let page=1,epoch=0,dispose=()=>{};mount.classList.add('admin-designs');
  mount.innerHTML=`<div class="ad-tabs" role="tablist" aria-label="Quản lý thiết kế riêng">
    <button type="button" role="tab" id="ad-tab-requests" aria-controls="ad-requests" data-tab="requests">Yêu cầu thiết kế</button>
    <button type="button" role="tab" id="ad-tab-research" aria-controls="ad-research" data-tab="research">Thống kê AI</button>
    <button type="button" role="tab" id="ad-tab-feedback" aria-controls="ad-research" data-tab="feedback">Đánh giá khách hàng</button></div>
    <section class="panel ad-requests" id="ad-requests" role="tabpanel" aria-labelledby="ad-tab-requests">
    <div class="ad-titlebar"><div><h2>Yêu cầu thiết kế</h2><p>Tiếp nhận thiết kế riêng và theo dõi phản hồi báo giá.</p></div></div>
    <form class="toolbar ad-filters"><label>Trạng thái <select name="status"><option value="">Tất cả yêu cầu</option><option value="submitted">Chờ duyệt</option><option value="approved">Đã phê duyệt</option><option value="rejected">Đã từ chối</option></select></label><label>Loại trang sức <select name="category"><option value="">Tất cả</option><option value="1">Nhẫn</option><option value="2">Dây chuyền</option><option value="3">Bông tai</option><option value="4">Lắc tay</option></select></label><label>Từ ngày <input name="start" type="date"></label><label>Đến hết ngày <input name="end" type="date"></label><button class="button button-outline" type="submit">Lọc yêu cầu</button></form><p data-message role="status"></p><div data-content></div></section>
    <section id="ad-research" role="tabpanel" hidden></section>`;
  const requests=mount.querySelector('#ad-requests'),research=mount.querySelector('#ad-research');
  const form=requests.querySelector('form'),message=requests.querySelector('[data-message]'),content=requests.querySelector('[data-content]');
  const text=(parent,tag,value,className)=>{const el=document.createElement(tag);el.textContent=value;if(className)el.className=className;parent.append(el);return el;};
  const categories={'1':'Nhẫn','2':'Dây chuyền','3':'Bông tai','4':'Lắc tay'};
  let search='',researchUI=null;
  const tabs=[...mount.querySelectorAll('[data-tab]')];
  for(const tab of tabs){tab.onclick=()=>{location.hash='#'+tab.dataset.tab;};tab.onkeydown=e=>{const index=tabs.indexOf(tab);let next;if(e.key==='ArrowRight')next=(index+1)%tabs.length;else if(e.key==='ArrowLeft')next=(index+tabs.length-1)%tabs.length;else if(e.key==='Home')next=0;else if(e.key==='End')next=tabs.length-1;else return;e.preventDefault();tabs[next].focus();tabs[next].click();};}
  async function render(){
    const view=location.hash==='#research'?'research':location.hash==='#feedback'?'feedback':'requests';
    requests.hidden=view!=='requests';research.hidden=view==='requests';
    for(const tab of tabs){const selected=tab.dataset.tab===view;tab.setAttribute('aria-selected',String(selected));tab.tabIndex=selected?0:-1;}
    if(view!=='requests'){
      ++epoch;dispose();dispose=()=>{};
      research.setAttribute('aria-labelledby','ad-tab-'+view);
      if(!researchUI)researchUI=mountResearch(research);
      researchUI.setView(view);return;
    }
    const ticket=++epoch;dispose();content.replaceChildren();message.textContent='Đang tải yêu cầu…';
    try {
      const user=await window.LUMIERE_API.me();if(user.role!=='admin')throw Error('Chỉ Admin được xét duyệt thiết kế.');
      const id=location.hash.startsWith('#requests/')?location.hash.slice(10):'';
      form.hidden=!!id;
      if(id){
        const data=await request(`/admin/atelier/designs/${encodeURIComponent(id)}`);if(ticket!==epoch)return;
        const back=document.createElement('a');back.href='#requests';back.textContent='Danh sách yêu cầu';content.append(back);
        const detail=document.createElement('div');content.append(detail);dispose=mountDetail(detail,data,{admin:true,reload:render});
      }else {
        const params=new URLSearchParams({page:String(page),page_size:'20'});
        for(const key of ['status','category'])if(form.elements[key].value)params.set(key,form.elements[key].value);
        if(form.elements.start.value)params.set('start',new Date(`${form.elements.start.value}T00:00:00`).toISOString());
        if(form.elements.end.value){const end=new Date(`${form.elements.end.value}T00:00:00`);end.setDate(end.getDate()+1);params.set('end',end.toISOString());}
        const data=await request(`/admin/atelier/designs?${params}`);if(ticket!==epoch)return;
        const list=text(content,'div','','ad-request-list'),stats=text(list,'div','','ad-kpis');
        for(const [label,value] of [['Yêu cầu trên trang',data.designs.length],['Chờ duyệt',data.designs.filter(d=>d.status==='submitted').length],['Đã phê duyệt',data.designs.filter(d=>d.status==='approved').length],['Đã từ chối',data.designs.filter(d=>d.status==='rejected').length]]){const stat=text(stats,'div','','ad-kpi');text(stat,'span',label);text(stat,'strong',value);}
        text(list,'p','Thống kê trên trang hiện tại sau bộ lọc; không phải tổng toàn hệ thống.','ad-note');
        const searchLabel=text(list,'label','Tìm trong trang hiện tại','ad-search'),input=text(searchLabel,'input','');input.type='search';input.placeholder='Tìm theo mã thiết kế hoặc loại trang sức…';input.value=search;input.maxLength=160;
        const count=text(list,'p','','ad-note');count.setAttribute('role','status');
        const wrap=text(list,'div','','ad-table-wrap');wrap.tabIndex=0;wrap.setAttribute('role','region');wrap.setAttribute('aria-label','Bảng yêu cầu thiết kế, cuộn ngang để xem thêm');
        const table=text(wrap,'table','','ad-table');text(table,'caption','Danh sách yêu cầu thiết kế');
        const head=table.createTHead().insertRow();for(const label of ['Thiết kế','Ngày gửi','Trạng thái','Báo giá','Phản hồi khách hàng','Thao tác']){const th=text(head,'th',label);th.scope='col';}
        const body=table.createTBody();
        function draw(){
          body.replaceChildren();const term=search.trim().toLocaleLowerCase('vi');
          const rows=data.designs.filter(d=>`${d.id??''} ${categories[d.category_id]||''}`.toLocaleLowerCase('vi').includes(term));
          count.textContent=`Trang ${page} · Hiển thị ${rows.length}/${data.designs.length} yêu cầu · Tìm kiếm chỉ trên tối đa 20 yêu cầu của trang này.`;
          if(!rows.length){const cell=body.insertRow().insertCell();cell.colSpan=6;cell.className='ad-no-results';cell.textContent=data.designs.length?'Không có yêu cầu khớp từ khóa trên trang này.':'Không có yêu cầu phù hợp với bộ lọc.';}
          for(const design of rows){
            const row=body.insertRow(),designCell=text(row.insertCell(),'div','','ad-design-cell');
            const thumb=text(designCell,'span','◇','ad-thumb');thumb.setAttribute('aria-label','Ảnh trong chi tiết');
            const info=text(designCell,'div',''),link=text(info,'a','Thiết kế riêng','ad-design-name');link.href=`#requests/${encodeURIComponent(design.id)}`;
            text(info,'small',categories[design.category_id]||'Chưa xác định loại');text(info,'small',design.id??'Chưa có mã','ad-code');
            const submitted=design.submitted_at?new Date(design.submitted_at):null;row.insertCell().textContent=submitted&&!Number.isNaN(submitted.getTime())?submitted.toLocaleDateString('vi-VN'):'Chưa có ngày gửi';
            const badge=text(row.insertCell(),'span',STATES[design.status]||design.status||'Chưa xác định','ad-badge');badge.dataset.state=design.status||'';
            const price=row.insertCell();text(price,'span',`Dự kiến: ${money(design.estimated_price_vnd)}`,'ad-sub');text(price,'strong',`Chính thức: ${money(design.confirmed_price_vnd)}`,'ad-official-price');
            const answer=design.custom_order?.customer_response;
            row.insertCell().textContent=answer?(answer.decision==='accepted'?'Khách đã chấp nhận báo giá':'Khách đã từ chối báo giá')+(answer.reason?' · '+answer.reason:''):'Chưa có phản hồi báo giá';
            const action=text(row.insertCell(),'a','Chi tiết','button button-outline button-sm');action.href=link.href;action.setAttribute('aria-label',`Chi tiết thiết kế ${design.id}`);
          }
        }
        input.oninput=()=>{search=input.value;draw();};draw();
        text(list,'p','Tên thiết kế, ảnh và thông tin khách hàng: xem hồ sơ chi tiết khi có dữ liệu.','ad-note');
        const pagination=text(list,'nav','','ad-pagination');pagination.setAttribute('aria-label','Phân trang yêu cầu');text(pagination,'span',`Trang ${page}`);
        for(const [label,disabled,delta] of [['Trang trước',page===1,-1],['Trang sau',!data.has_more,1]]){const b=text(pagination,'button',label,'button button-outline');b.type='button';b.disabled=disabled;b.onclick=()=>{page+=delta;render();};}
      }
      message.textContent='';
    }catch(error){if(ticket!==epoch)return;message.textContent=error.message;const b=document.createElement('button');b.textContent='Tải lại';b.onclick=render;content.append(b);}
  }
  form.onsubmit=e=>{e.preventDefault();if(form.reportValidity()){page=1;if(location.hash!=='#requests')location.hash='#requests';else render();}};
  window.addEventListener('hashchange',render);render();
}
