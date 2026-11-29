export async function renderProductManagement({target, api, root, esc, money, success, failure}) {
  const state={page:1,q:'',category_id:'',stock:'',sort:'default',visibility:'all'};
  const categories=await api.request('/categories');
  let rows=[], generation=0, timer;
  const icon=kind=>`<svg viewBox="0 0 24 24" aria-hidden="true" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6">${{
    search:'<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
    filter:'<path d="M3 6h18M3 12h18M3 18h18M8 3v6M16 9v6M8 15v6"/>',
    edit:'<path d="m4 16 12-12 4 4L8 20H4Z"/>',
    eye:'<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>'}[kind]}</svg>`;
  target.innerHTML=`<section class="panel admin-products-panel pv-management">
    <div class="admin-products-head"><p class="inventory-description">Quản lý danh mục sản phẩm, hình ảnh, giá bán và tình trạng tồn kho.</p><button id="product-create" class="button button-dark">+ Thêm sản phẩm</button></div>
    <div class="admin-products-kpis" aria-live="polite">${[
      ['total','Tổng sản phẩm','Toàn bộ sản phẩm hiện có'],['categories','Danh mục','Số nhóm sản phẩm đang dùng'],
      ['low','Sắp hết hàng','Tồn kho từ 1 đến 10 sản phẩm'],['out','Hết hàng','Cần nhập lại hoặc ẩn sản phẩm'],
      ['hidden','Đã ẩn','Không hiển thị tại cửa hàng']].map(([key,label,help])=>`<article class="admin-products-kpi"><span>${label}</span><strong data-stat="${key}">—</strong><small>${help}</small></article>`).join('')}</div>
    <div class="pv-search-row"><label class="pv-search">${icon('search')}<input id="product-search" type="search" placeholder="Tìm tên sản phẩm, SKU hoặc ID..." aria-label="Tìm sản phẩm"><button id="pv-clear" type="button" aria-label="Xóa từ khóa" hidden>×</button></label><button id="pv-toggle" class="button button-outline" aria-expanded="false" aria-controls="pv-filters">${icon('filter')} Bộ lọc <span id="pv-filter-count"></span><span id="pv-chevron" aria-hidden="true">⌄</span></button></div>
    <form id="pv-filters" hidden><div class="pv-filter-fields"><label>Danh mục<select id="product-category"><option value="">Tất cả danh mục</option>${categories.map(c=>`<option value="${c.id}">${esc(c.name)}</option>`).join('')}</select></label><label>Tồn kho<select id="product-stock-filter"><option value="">Tất cả tồn kho</option><option value="available">Còn hàng</option><option value="low">Sắp hết hàng</option><option value="out">Hết hàng</option></select></label><label>Sắp xếp<select id="product-sort"><option value="default">Mặc định</option><option value="price-asc">Giá thấp đến cao</option><option value="price-desc">Giá cao đến thấp</option><option value="name">Tên A–Z</option><option value="stock-asc">Tồn kho tăng dần</option></select></label></div><div class="pv-filter-actions"><button type="button" id="pv-reset" class="button button-outline">Đặt lại</button><button class="button button-dark">Áp dụng</button></div></form>
    <div class="pv-tabs" role="tablist" aria-label="Trạng thái sản phẩm">${[['all','Tất cả sản phẩm'],['visible','Đang hiển thị'],['hidden','Đã ẩn']].map(([key,label])=>`<button type="button" role="tab" id="pv-tab-${key}" data-visibility="${key}" aria-selected="${key==='all'}" tabindex="${key==='all'?0:-1}" aria-controls="pv-results">${label}</button>`).join('')}</div>
    <p id="pv-error" role="alert" hidden></p><button id="pv-retry" hidden>Thử lại</button><p id="product-search-count" role="status"></p>
    <div id="pv-results" role="tabpanel" aria-labelledby="pv-tab-all" class="table-wrap admin-products-table-wrap"><table class="data-table"><thead><tr><th>Sản phẩm</th><th>Danh mục</th><th>Giá bán</th><th>Tồn kho</th><th>Trạng thái</th><th>Thao tác</th></tr></thead><tbody></tbody></table></div>
    <div class="ap-pager"><span id="pv-page"></span><div class="ap-page-actions"><button id="pv-prev">Trước</button><button id="pv-next">Sau</button></div></div></section>`;
  const $=s=>target.querySelector(s);
  const filters=$('#pv-filters'),toggle=$('#pv-toggle');
  function expand(open){filters.hidden=!open;toggle.setAttribute('aria-expanded',String(open));$('#pv-chevron').textContent=open?'⌃':'⌄';}
  toggle.onclick=()=>{
    if(filters.hidden){$('#product-category').value=state.category_id;$('#product-stock-filter').value=state.stock;$('#product-sort').value=state.sort;}
    expand(filters.hidden);
  };
  function apply(){state.category_id=$('#product-category').value;state.stock=$('#product-stock-filter').value;state.sort=$('#product-sort').value;state.page=1;$('#pv-filter-count').textContent=[!!state.category_id,!!state.stock,state.sort!=='default'].filter(Boolean).length||'';refresh();}
  filters.onsubmit=e=>{e.preventDefault();apply();expand(false);};
  $('#pv-reset').onclick=()=>{$('#product-category').value='';$('#product-stock-filter').value='';$('#product-sort').value='default';apply();};
  $('#product-search').oninput=e=>{state.q=e.target.value;state.page=1;$('#pv-clear').hidden=!state.q;clearTimeout(timer);generation++;timer=setTimeout(refresh,250);};
  $('#pv-clear').onclick=()=>{$('#product-search').value='';$('#product-search').dispatchEvent(new Event('input'));$('#product-search').focus();};
  const tabs=[...target.querySelectorAll('[data-visibility]')];
  tabs.forEach((tab,index)=>{
    tab.onclick=()=>{state.visibility=tab.dataset.visibility;state.page=1;tabs.forEach(t=>{t.setAttribute('aria-selected',String(t===tab));t.tabIndex=t===tab?0:-1;});$('#pv-results').setAttribute('aria-labelledby',tab.id);refresh();};
    tab.onkeydown=e=>{let next;if(e.key==='ArrowRight')next=(index+1)%tabs.length;if(e.key==='ArrowLeft')next=(index+tabs.length-1)%tabs.length;if(e.key==='Home')next=0;if(e.key==='End')next=tabs.length-1;if(next!==undefined){e.preventDefault();tabs[next].focus();tabs[next].click();}};
  });
  $('#pv-prev').onclick=()=>{state.page--;refresh();};$('#pv-next').onclick=()=>{state.page++;refresh();};$('#pv-retry').onclick=refresh;
  async function editor(product=null){
    const {openProductEditor}=await import(new URL(root+'assets/js/product-editor.js',document.baseURI).href);
    // Creation retains the existing lookup choices and ID suggestion from the full catalog.
    let editorRows=rows;
    if(!product){editorRows=[];let page=1,total;do{const result=await api.adminProducts(page++,100);editorRows.push(...result.items);total=result.total;}while(editorRows.length<total);}
    await openProductEditor({api,rows:editorRows,product,onSaved:async(result)=>{if(!result?.partial)success('Đã lưu sản phẩm thành công.');await refresh();}});
  }
  $('#product-create').onclick=()=>editor().catch(failure);
  $('tbody').onclick=e=>{
    const edit=e.target.closest('[data-edit]'),visible=e.target.closest('[data-visible]');
    if(edit)editor(rows.find(p=>p.id===Number(edit.dataset.edit))).catch(failure);
    if(visible)confirmVisibility(rows.find(p=>p.id===Number(visible.dataset.visible)));
  };
  function confirmVisibility(product){
    if(!product)return;
    const hiding=product.is_visible,action=hiding?'ẩn':'hiện';
    const dialog=document.createElement('dialog');dialog.className='product-editor pv-confirm';dialog.setAttribute('aria-labelledby','pv-confirm-title');
    dialog.innerHTML=`<form class="pe-form"><div class="pe-header"><h2 id="pv-confirm-title">Xác nhận ${action} sản phẩm</h2></div><div class="pv-confirm-body"><p>Bạn có chắc chắn muốn ${action} sản phẩm <strong>${esc(product.name)}</strong>?</p><p>${hiding?'Sản phẩm sẽ không còn hiển thị tại cửa hàng.':'Sản phẩm sẽ hiển thị trở lại tại cửa hàng.'} Thông tin sản phẩm, tồn kho và lịch sử đơn hàng vẫn được giữ nguyên.</p><p role="alert" hidden></p></div><footer class="pe-footer"><div><button type="button" class="button button-outline">Hủy bỏ</button><button type="submit" class="button button-dark">Xác nhận ${action}</button></div></footer></form>`;
    document.body.append(dialog);let busy=false;
    dialog.querySelector('[type=button]').onclick=()=>{if(!busy)dialog.close();};
    dialog.oncancel=e=>{if(busy)e.preventDefault();};dialog.onclose=()=>dialog.remove();
    dialog.querySelector('form').onsubmit=async e=>{
      e.preventDefault();if(busy)return;busy=true;const buttons=[...dialog.querySelectorAll('button')];buttons.forEach(b=>b.disabled=true);
      const error=dialog.querySelector('[role=alert]');error.hidden=true;
      try{await api.request(`/admin/products/${product.id}/visibility`,{method:'PATCH',body:JSON.stringify({is_visible:!hiding})});dialog.close();success(`Đã ${action} sản phẩm.`);await refresh();}
      catch(problem){error.hidden=false;error.textContent=problem.message;}
      finally{busy=false;buttons.forEach(b=>b.disabled=false);}
    };dialog.showModal();dialog.querySelector('[type=button]').focus();
  }
  async function refresh(){
    const request=++generation;$('#pv-results').setAttribute('aria-busy','true');$('#product-search-count').textContent='Đang tải sản phẩm…';$('#pv-error').hidden=true;$('#pv-retry').hidden=true;
    $('#pv-prev').disabled=$('#pv-next').disabled=true;
    // Prevent actions on stale rows while a new filter request is pending.
    $('tbody').innerHTML='<tr><td colspan="6">Đang tải…</td></tr>';
    try{
      const query=new URLSearchParams({page:state.page,page_size:10,q:state.q,visibility:state.visibility,stock:state.stock,sort:state.sort});if(state.category_id)query.set('category_id',state.category_id);
      const [result,stats]=await Promise.all([api.request('/admin/products?'+query),api.request('/admin/product-statistics')]);
      if(request!==generation)return;
      if(!result.items.length&&result.total&&state.page>1){state.page--;return refresh();}
      rows=result.items;target.querySelectorAll('[data-stat]').forEach(el=>el.textContent=stats[el.dataset.stat]);
      $('tbody').innerHTML=rows.map(p=>{
        const image=p.image_url?api.base+p.image_url:window.LUMIERE_PRODUCTS?.find(item=>item.id===p.id)?.image;
        const stock=Number(p.stock),label=stock<=0?'Hết hàng':stock<=10?'Sắp hết hàng':'Còn hàng';
        return `<tr><td class="admin-product-name-cell"><div class="pv-product">${image?`<img class="product-table-image" src="${esc(image)}" alt="" width="56" height="56">`:'<span class="product-table-image" aria-hidden="true"></span>'}<strong>${esc(p.name)}</strong></div></td><td>${esc(p.category?.name||'')}</td><td>${money(p.price_vnd)}</td><td><div class="management-stock-info"><strong>${stock}</strong><span class="management-stock-badge ${stock<=0?'is-out':stock<=10?'is-low':'is-available'}">${label}</span></div></td><td><span class="pv-status ${p.is_visible?'is-visible':''}">${p.is_visible?'Đang hiển thị':'Đã ẩn'}</span></td><td><div class="admin-product-actions"><button class="button-sm" data-edit="${p.id}" title="Chỉnh sửa sản phẩm" aria-label="Sửa ${esc(p.name)}">${icon('edit')} Sửa</button><button class="button-sm" data-visible="${p.id}" title="${p.is_visible?'Ẩn':'Hiện'} sản phẩm" aria-label="${p.is_visible?'Ẩn':'Hiện'} ${esc(p.name)}">${icon('eye')} ${p.is_visible?'Ẩn':'Hiện'}</button></div></td></tr>`;
      }).join('')||'<tr><td colspan="6">Không tìm thấy sản phẩm phù hợp.</td></tr>';
      $('#product-search-count').textContent=`Hiển thị ${result.total?(state.page-1)*10+1:0}–${Math.min(state.page*10,result.total)} / ${result.total} sản phẩm`;
      $('#pv-page').textContent=`Trang ${state.page} / ${Math.max(1,Math.ceil(result.total/10))}`;
      $('#pv-prev').disabled=state.page<=1;$('#pv-next').disabled=state.page*10>=result.total;
    }catch(problem){if(request===generation){$('#pv-error').textContent=problem.message;$('#pv-error').hidden=false;$('#pv-retry').hidden=false;$('#product-search-count').textContent='Chưa tải được dữ liệu.';$('tbody').innerHTML='<tr><td colspan="6">Vui lòng thử lại.</td></tr>';}}
    finally{if(request===generation)$('#pv-results').setAttribute('aria-busy','false');}
  }
  await refresh();
}
