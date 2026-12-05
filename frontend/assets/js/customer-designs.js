import {STATES,request,mountDetail} from './atelier-management.js?v=20261205p26brief';
export function mountDesigns(mount,customerId) {
  let page=1,dispose=()=>{},epoch=0;
  let search='',status='';
  const text=(parent,tag,value,className)=>{const el=document.createElement(tag);el.textContent=value;if(className)el.className=className;parent.append(el);return el;};
  const date=value=>{const d=value?new Date(value):null;return d&&!Number.isNaN(d.getTime())?d.toLocaleDateString('vi-VN'):'Chưa có ngày tạo';};
  async function render() {
    const ticket=++epoch;dispose();
    mount.innerHTML='<div class="my-account-heading"><div class="eyebrow">MY LUMIÈRE · DESIGN ATELIER</div><h2>Thiết kế của tôi</h2></div><p data-message role="status">Đang tải thiết kế…</p><div data-content></div>';
    const message=mount.querySelector('[data-message]'),content=mount.querySelector('[data-content]');
    try {
      const user=await window.LUMIERE_API.me();if(user.role!=='customer'||String(user.id)!==String(customerId))throw Error('Vui lòng đăng nhập bằng tài khoản khách hàng.');
      const id=location.hash.startsWith('#designs/')?location.hash.slice(9):'';
      if(id) {
        const data=await request(`/atelier/v1/designs/${encodeURIComponent(id)}`);if(ticket!==epoch)return;
        const back=document.createElement('a');back.href='#designs';back.textContent='Danh sách thiết kế';content.append(back);
        const detail=document.createElement('div');content.append(detail);dispose=mountDetail(detail,data,{reload:render});
      }else {
        const data=await request(`/atelier/v1/designs?page=${page}&page_size=20`);if(ticket!==epoch)return;
        const panel=text(content,'section','','cd-list');panel.setAttribute('aria-label','Danh sách thiết kế');
        const heading=text(panel,'div','','cd-heading'),intro=text(heading,'div','');
        text(intro,'h3','Bộ sưu tập của riêng bạn');text(intro,'p','Theo dõi ý tưởng đã lưu và các yêu cầu thiết kế cùng LUMIÈRE.');
        const create=text(heading,'a','+ Thiết kế mới','button button-dark');create.href='design-atelier.html?atelier_new=1';
        const filters=text(panel,'form','','cd-filters');filters.setAttribute('role','search');
        const searchLabel=text(filters,'label','Tìm thiết kế theo mã'),input=text(searchLabel,'input','');input.type='search';input.placeholder='Nhập mã thiết kế…';input.value=search;input.maxLength=160;
        const statusLabel=text(filters,'label','Trạng thái'),select=text(statusLabel,'select','');
        for(const [value,label] of [['','Tất cả trạng thái'],...Object.entries(STATES)]){const option=text(select,'option',label);option.value=value;}select.value=status;
        const note=text(panel,'p','Tìm kiếm và lọc chỉ áp dụng cho tối đa 20 thiết kế trên trang hiện tại.','cd-note');
        const count=text(panel,'p','','cd-count');count.setAttribute('role','status');
        const list=text(panel,'div','','cd-cards');
        function draw(){
          list.replaceChildren();
          const rows=data.designs.filter(d=>(!status||d.status===status)&&String(d.id??'').toLocaleLowerCase('vi').includes(search.trim().toLocaleLowerCase('vi')));
          count.textContent=`Trang ${page} · Hiển thị ${rows.length}/${data.designs.length} thiết kế`;
          if(!rows.length){const empty=text(list,'div','','cd-empty');text(empty,'span','◇','cd-empty-icon');text(empty,'h4',data.designs.length?'Không có thiết kế phù hợp':'Chưa có thiết kế đã lưu');text(empty,'p',data.designs.length?'Thử mã khác hoặc chọn tất cả trạng thái.':'Bắt đầu từ một ý tưởng và lưu thiết kế đầu tiên của bạn.');}
          for(const design of rows){
            const card=text(list,'article','','cd-card'),thumb=text(card,'div','','cd-thumbnail');thumb.setAttribute('aria-label','Ảnh thiết kế chưa có trong danh sách');
            text(thumb,'span','◇');text(thumb,'small','Ảnh trong chi tiết');
            const body=text(card,'div','','cd-card-body');
            const badge=text(body,'span',STATES[design.status]||design.status||'Chưa xác định','cd-badge');badge.dataset.state=design.status||'';
            const title=text(body,'h4',''),link=text(title,'a','Thiết kế riêng');link.href=`#designs/${encodeURIComponent(design.id)}`;
            text(body,'p',`Mã: ${design.id??'Chưa có mã'}`,'cd-code');text(body,'p',`Ngày tạo: ${date(design.created_at)}`,'cd-meta');
            text(body,'p','Loại trang sức, chất liệu và báo giá: xem trong chi tiết.','cd-meta');
            const action=text(card,'a','Xem chi tiết →','button button-outline');action.href=link.href;action.setAttribute('aria-label',`Xem chi tiết thiết kế ${design.id}`);
          }
        }
        input.oninput=()=>{search=input.value;draw();};select.onchange=()=>{status=select.value;draw();};filters.onsubmit=e=>e.preventDefault();draw();
        const pagination=text(panel,'nav','','cd-pagination');pagination.setAttribute('aria-label','Phân trang thiết kế');
        text(pagination,'span',`Trang ${page}`);
        for(const [label,disabled,delta] of [['Trang trước',page===1,-1],['Trang sau',!data.has_more,1]]){const b=text(pagination,'button',label,'button button-outline');b.type='button';b.disabled=disabled;b.onclick=()=>{page+=delta;render();};}
      }
      message.textContent='';
    }catch(error){if(ticket!==epoch)return;message.textContent=error.message;const retry=document.createElement('button');retry.textContent='Tải lại';retry.onclick=render;content.append(retry);}
  }
  return {render};
}
