// Server quote, explicit purchase confirmation, no cart/product impersonation.
export function mountCheckout(root,design,{request,money,signal}) {
  if(design.custom_order?.existing_order_id){
    const link=document.createElement('a');link.textContent='Xem đơn thiết kế';link.href=`/pages/order-detail.html?id=${encodeURIComponent(design.custom_order.existing_order_id)}`;root.append(link);return;
  }
  if(!design.custom_order?.eligible)return;
  const button=document.createElement('button');button.type='button';button.className='button button-dark';
  button.textContent='Đặt mua thiết kế';root.append(button);let loading=false;
  const status=document.createElement('p');status.setAttribute('role','status');root.append(status);
  button.onclick=async()=>{
    if(loading)return;loading=true;button.disabled=true;status.textContent='Đang kiểm tra báo giá…';
    try {
      const prefix=`/atelier/v1/designs/${encodeURIComponent(design.id)}`;
      const quote=await request(`${prefix}/checkout`,{signal});
      if(signal.aborted)return;
      if(quote.existing_order_id){
        status.textContent='Thiết kế đã có đơn hàng. ';const a=document.createElement('a');
        a.href=`/pages/order-detail.html?id=${encodeURIComponent(quote.existing_order_id)}`;a.textContent='Xem đơn hàng';status.append(a);return;
      }
      if(!quote.eligible)throw Error('Thiết kế chưa đủ điều kiện đặt mua.');
      const methods=(quote.payment_methods||[]).filter(method=>['cod','sepay'].includes(method));
      if(!methods.length)throw Error('Chưa có phương thức thanh toán khả dụng. Vui lòng liên hệ LUMIÈRE.');
      const dialog=document.createElement('dialog');dialog.className='stock-dialog';
      const title=document.createElement('h3');title.textContent='Xác nhận mua thiết kế';dialog.append(title);
      const totals=document.createElement('p');totals.textContent=`Giá chính thức: ${money(quote.official_price_vnd)} · Giao hàng: ${money(quote.shipping_vnd)} · Tổng: ${money(quote.total_vnd)}`;dialog.append(totals);
      const form=document.createElement('form');dialog.append(form);
      const inputs={};
      for(const [key,label,min,max] of [['recipient_name','Người nhận',2,150],['phone','Số điện thoại',10,20],['address','Địa chỉ giao hàng',5,1000]]){
        const wrap=document.createElement('label');wrap.className='field';wrap.textContent=label;
        const input=document.createElement('input');input.name=key;input.required=true;input.minLength=min;input.maxLength=max;
        if(key==='phone')input.type='tel';wrap.append(input);form.append(wrap);inputs[key]=input;
      }
      const select=document.createElement('select');select.name='payment_method';select.setAttribute('aria-label','Phương thức thanh toán');
      for(const method of methods){const option=document.createElement('option');option.value=method;option.textContent={cod:'COD',sepay:'VietQR / SePay'}[method];select.append(option);}form.append(select);
      const consent=document.createElement('label');const check=document.createElement('input');check.type='checkbox';check.required=true;
      consent.append(check,document.createTextNode(' Tôi xác nhận thông tin và tổng tiền trên.'));form.append(consent);
      const message=document.createElement('p');message.setAttribute('role','alert');form.append(message);
      const confirm=document.createElement('button');confirm.type='submit';confirm.textContent='Xác nhận đặt mua';form.append(confirm);
      const close=document.createElement('button');close.type='button';close.textContent='Đóng';form.append(close);
      root.append(dialog);dialog.showModal();let pending=false,frozen=null,completed=false;
      close.onclick=()=>{dialog.close();};
      dialog.addEventListener('cancel',event=>{if(pending)event.preventDefault();});
      dialog.addEventListener('close',()=>{dialog.remove();loading=false;button.disabled=completed;});
      signal.addEventListener('abort',()=>{dialog.close();dialog.remove();},{once:true});
      form.onsubmit=async event=>{
        event.preventDefault();if(pending||completed||!form.reportValidity())return;
        frozen ||= {...Object.fromEntries(Object.entries(inputs).map(([key,input])=>[key,input.value])),payment_method:select.value,
          expected_submission_revision:quote.submission_revision,official_quote_sha256:quote.official_quote_sha256,
          expected_total_vnd:quote.total_vnd.split('.')[0],policy_sha256:quote.policy_sha256};
        pending=true;for(const input of form.elements)input.disabled=true;message.textContent='Đang ghi nhận đơn…';
        try{
          const order=await request(`${prefix}/orders`,{method:'POST',body:frozen,signal});completed=true;
          message.textContent=`Đã tạo đơn ${order.code}. Thanh toán: ${order.payment_status==='paid'?'Đã xác nhận':'Chưa xác nhận'}. `;
          const link=document.createElement('a');link.textContent='Xem đơn và thanh toán';link.href=`/pages/order-detail.html?id=${encodeURIComponent(order.id)}`;message.append(link);
          if(order.payment_method==='sepay')link.href=`/pages/payment.html?id=${encodeURIComponent(order.id)}`;
          status.textContent=`Đơn ${order.code} đã được ghi nhận.`;
        }catch(error){message.textContent=error.message;confirm.disabled=error.status===409||error.status===503;}
        finally{pending=false;close.disabled=false;}
      };
      status.textContent='';
    }catch(error){status.textContent=error.message;loading=false;button.disabled=false;}
  };
}
