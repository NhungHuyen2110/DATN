export async function mountCustomCheckout(root,id){
  const {request,money}=await import('./atelier-management.js?v=20261205p26brief');
  const {brief}=await import('./atelier-order-detail.js?v=20261204p25');
  const controller=new AbortController();window.addEventListener('pagehide',()=>controller.abort(),{once:true});
  root.replaceChildren();
  const message=document.createElement('p');message.setAttribute('role','status');root.append(message);
  const back=document.createElement('a');back.href='/pages/account.html#designs/'+encodeURIComponent(id);back.className='button button-outline button-wide checkout-back';back.textContent='QUAY LẠI CHI TIẾT THIẾT KẾ';
  function node(parent,tag,value,className){const el=document.createElement(tag);el.textContent=value;if(className)el.className=className;parent.append(el);return el;}
  try{
    const user=await window.LUMIERE_API.me();if(user.role!=='customer')throw Error('Vui lòng đăng nhập bằng tài khoản khách hàng.');
    const prefix=`/atelier/v1/designs/${encodeURIComponent(id)}`;
    const [data,quote]=await Promise.all([request(prefix),request(prefix+'/checkout')]);
    if(quote.existing_order_id){location.replace('/pages/order-detail.html?id='+quote.existing_order_id);return;}
    if(!quote.eligible)throw Error('Thiết kế chưa đủ điều kiện đặt mua.');
    const design=data.design,approved=design.submission_snapshot;
    if(design.status!=='approved'||quote.submission_revision!==design.submission_revision||
      quote.official_quote_sha256!==design.custom_order?.official_quote_sha256||
      approved?.selected_generation_id!==design.selected_generation_id)throw Error('Báo giá hoặc ảnh đã thay đổi. Vui lòng quay lại chi tiết thiết kế để kiểm tra.');
    const selected=data.runs.find(run=>run.id===approved.selected_generation_id&&run.kind==='image'&&run.status==='succeeded');
    if(!selected?.image?.delivery)throw Error('Chưa tải được ảnh thiết kế đã duyệt. Vui lòng kiểm tra lại thiết kế.');
    const methods=(quote.payment_methods||[]).filter(method=>['cod','sepay'].includes(method));
    if(!methods.length)throw Error('Chưa có phương thức thanh toán khả dụng. Vui lòng liên hệ LUMIÈRE.');
    let sepay=null;
    if(methods.includes('sepay')){
      try{sepay=(await request('/checkout/payment-methods',{signal:controller.signal})).sepay;}
      catch{ /* Keep COD available when SePay availability cannot be verified. */ }
    }
    const enabledMethods=new Set(methods.filter(method=>method==='cod'||sepay?.enabled===true));
    if(!enabledMethods.size)throw Error('Chưa có phương thức thanh toán khả dụng. Vui lòng liên hệ LUMIÈRE.');
    const layout=node(root,'div','','two-col'),left=node(layout,'section','','panel'),summary=node(layout,'aside','','summary-card');
    node(left,'h2','01 — Thông tin người nhận');
    const form=node(left,'form','');form.id='atelier-checkout-form';const inputs={};
    for(const [key,label,min,max] of [['recipient_name','Người nhận',2,150],['phone','Số điện thoại',10,20],['address','Địa chỉ giao hàng',5,1000]]){
      const wrap=node(form,'div','','field'),inputId='atelier-checkout-'+key;const labelNode=node(wrap,'label',label);labelNode.htmlFor=inputId;const input=document.createElement('input');input.id=inputId;input.name=key;input.required=true;input.minLength=min;input.maxLength=max;input.autocomplete={recipient_name:'name',phone:'tel',address:'street-address'}[key];if(key==='phone')input.type='tel';input.value=key==='recipient_name'?user.full_name||'':key==='phone'?user.phone||'':'';wrap.append(input);inputs[key]=input;
    }
    node(form,'h3','02 — Thanh toán','checkout-section-title');
    const payment=node(form,'fieldset','','checkout-payment-options');
    payment.innerHTML=`<legend class="sr-only">Phương thức thanh toán</legend>
      <label class="checkout-payment-card"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M3 5h18v14H3z"/><circle cx="12" cy="12" r="3"/></svg><span><strong>Thanh toán khi nhận hàng (COD)</strong><small>Thanh toán khi nhận được đơn hàng.</small></span><input type="radio" name="payment_method" value="cod" required></label>
      <label class="checkout-payment-card"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="m3 8 9-5 9 5H3Zm2 3v7m7-7v7m7-7v7M3 21h18"/></svg><span><strong>Chuyển khoản ngân hàng (SePay/VietQR)</strong><small>Quét mã QR để chuyển khoản an toàn.</small></span><input type="radio" name="payment_method" value="sepay" required></label>`;
    const paymentChoices=[...payment.querySelectorAll('input')];
    for(const input of paymentChoices)input.disabled=!enabledMethods.has(input.value);
    paymentChoices.find(input=>!input.disabled).checked=true;
    const paymentStatus=node(form,'p',enabledMethods.has('sepay')?sepay.message||'Hệ thống tự động xác nhận sau khi nhận được tiền.':'SePay/VietQR hiện chưa khả dụng. Vui lòng chọn COD.','mini-note');paymentStatus.setAttribute('role','status');
    const consent=document.createElement('label');consent.style.cssText='display:flex;align-items:center;gap:12px;margin:24px 0';const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.required=true;checkbox.style.cssText='width:20px;height:20px;flex:none;min-height:20px';consent.append(checkbox,document.createTextNode(' Tôi xác nhận thông tin nhận hàng và tổng tiền trên.'));form.append(consent);
    node(summary,'h2','Đơn hàng của bạn');
    const item=node(summary,'div','','checkout-item'),img=document.createElement('img');img.src=window.LUMIERE_API.base+selected.image.delivery;img.alt='Ảnh thiết kế đã được Admin phê duyệt';item.append(img);
    const info=node(item,'div','','checkout-item-info'),proposal=approved.proposal||design.proposal;
    node(info,'strong',proposal?.design_name||'Thiết kế riêng');node(info,'small','Thiết kế riêng');
    node(info,'small',proposal?.material?.name||proposal?.material?.label||'Chất liệu theo thông số đã duyệt');node(info,'small','Số lượng: 1');node(info,'strong',money(quote.official_price_vnd),'price');
    const specs=node(summary,'details','');node(specs,'summary','Thông số thiết kế đã duyệt');brief(specs,approved.requirements||design.requirements,proposal);
    for(const [label,amount] of [['Giá chính thức đã duyệt',quote.official_price_vnd],['Phí vận chuyển',quote.shipping_vnd],['Tổng thanh toán',quote.total_vnd]]){
      const line=node(summary,'div','','summary-line'+(label==='Tổng thanh toán'?' checkout-total':''));node(line,'span',label);node(line,'strong',money(amount));
    }
    if(quote.tax_mode==='included_in_official_quote' && Number(quote.included_tax_vnd)>0)node(summary,'p',`Thuế đã nằm trong giá chính thức: ${money(quote.included_tax_vnd)} (${quote.tax_rate_bps/100}%).`,'mini-note');
    node(summary,'p','Mã giảm giá và điểm thưởng không áp dụng cho đơn thiết kế riêng.','mini-note');
    const submit=node(summary,'button','XÁC NHẬN ĐẶT HÀNG','button button-dark button-wide');submit.type='submit';submit.setAttribute('form',form.id);summary.append(back);
    let pending=false,frozen;
    form.onsubmit=async event=>{
      event.preventDefault();if(pending||!form.reportValidity())return;
      const selectedMethod=paymentChoices.find(input=>input.checked);
      if(!selectedMethod||selectedMethod.disabled||!enabledMethods.has(selectedMethod.value)){message.textContent='Phương thức thanh toán chưa khả dụng. Vui lòng chọn lại.';return;}
      pending=true;
      frozen||={...Object.fromEntries(Object.entries(inputs).map(([key,input])=>[key,input.value])),payment_method:selectedMethod.value,expected_submission_revision:quote.submission_revision,official_quote_sha256:quote.official_quote_sha256,expected_total_vnd:quote.total_vnd.split('.')[0],policy_sha256:quote.policy_sha256};
      for(const input of form.elements)input.disabled=true;message.textContent='Đang ghi nhận đơn hàng…';
      try{const order=await request(prefix+'/orders',{method:'POST',body:frozen,signal:controller.signal});location.href=order.payment_method==='sepay'?`/pages/payment.html?id=${order.id}`:`/pages/order-detail.html?id=${order.id}`;}
      catch(error){
        message.textContent=error.status===422?'Vui lòng kiểm tra thông tin nhận hàng và số điện thoại Việt Nam hợp lệ.':error.message+' Bạn có thể kiểm tra Đơn hàng của tôi trước khi thử lại.';pending=false;
        if(error.status===422){frozen=null;for(const input of form.elements)input.disabled=false;for(const input of paymentChoices)input.disabled=!enabledMethods.has(input.value);}
        else if(![409,503].includes(error.status))submit.disabled=false;
      }
    };
  }catch(error){message.textContent=error.message;root.append(back);}
}
