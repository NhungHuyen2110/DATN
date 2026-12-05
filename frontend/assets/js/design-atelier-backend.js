// Server autosave keeps its CAS contract; tab drafts preserve incomplete input.
import {restoreBrief} from './design-demo.js?v=20261201p26';
import {readDraft, latestDraft, writeDraft, draftURL, validReturnToken} from './design-atelier-state.js?v=20261205p27autoflow';

export async function mountBriefBackend(form, results, {customerId}) {
  const api=window.LUMIERE_API, note=form.querySelector('#atelier-form-note');
  const summaryStatus=form.closest('.atelier-grid').querySelector('#atelier-summary-status'), explore=form.querySelector('#atelier-explore');
  const resume=form.querySelector('[data-atelier-resume]');
  const epoch=localStorage.getItem('lumiere_checkout_epoch');
  const params=new URLSearchParams(location.search), fresh=params.get('atelier_new')==='1';
  let token=!fresh && validReturnToken(params.get('atelier_draft')) ? params.get('atelier_draft') : crypto.randomUUID();
  let revision=0, sessionBinding='', timer, restoring=true, chain=Promise.resolve(), closed=false;
  let lastPayload='', sequence=0, designId=null, pending=null, autoImage=false, resumeCandidate=null;
  let resolveReady;
  const ready=new Promise(resolve=>{resolveReady=resolve;});
  function status(message,state) {note.textContent=summaryStatus.textContent=message;form.dataset.saveState=state;}
  function blockAccount() {
    closed=true;clearTimeout(timer);form.inert=true;results.hide();
    status('Phiên tài khoản đã thay đổi. Vui lòng tải lại trang để mở brief đúng tài khoản.','account-changed');
  }
  async function sameAccount() {
    if(closed || localStorage.getItem('lumiere_checkout_epoch')!==epoch){blockAccount();throw Error('Phiên tài khoản đã thay đổi.');}
    const user=await api.me();
    if(user.id!==customerId || user.role!=='customer'){blockAccount();throw Error('Phiên tài khoản đã thay đổi.');}
  }
  function capture() {
    const brief={};
    for(const input of form.elements){
      if(!input.name || input.disabled || input.readOnly || (input.type==='radio'&&!input.checked))continue;
      brief[input.name]=input.value;
    }
    return {brief,reference_product_id:results.getReference()?.id||null};
  }
  function remember() {
    if(restoring || closed || !sessionBinding || localStorage.getItem('lumiere_checkout_epoch')!==epoch)return false;
    const payload=capture();
    return writeDraft(token,customerId,sessionBinding,{brief:payload.brief,referenceId:payload.reference_product_id,
      designId,pending,autoImage,serverRevision:revision,showResults:results.isShowing()});
  }
  function enqueue(operation){const work=chain.catch(()=>{}).then(operation);chain=work;return work;}
  async function save() {
    clearTimeout(timer);
    if(restoring || closed)throw Error('Brief chưa sẵn sàng để lưu.');
    remember();
    if(!form.checkValidity()){
      status('Bản nháp đang nhập được giữ tại tab này. Vui lòng chọn loại trang sức và hoàn tất các trường cần thiết.','invalid');
      throw Error('Vui lòng kiểm tra brief.');
    }
    const payload=capture(),serialized=JSON.stringify(payload),ticket=++sequence;
    return enqueue(async()=>{
      await sameAccount();
      if(serialized===lastPayload){if(ticket===sequence)status('Brief đã được lưu cho tài khoản của bạn.','saved');return;}
      status('Đang lưu brief cho tài khoản của bạn…','saving');
      try {
        const saved=await api.request('/atelier/design-brief',{method:'PUT',body:JSON.stringify({
          ...payload,expected_revision:revision,session_binding:sessionBinding})});
        await sameAccount();revision=saved.revision;lastPayload=serialized;
        if(ticket===sequence){remember();status('Brief đã được lưu cho tài khoản của bạn.','saved');}
      }catch(error){
        if(!closed)status(error.message+' Nội dung đang nhập vẫn được giữ trong bản nháp tại tab này.','error');
        throw error;
      }
    });
  }
  async function hydrate(value) {
    if(!results.clear())return false;
    restoring=true;form.atelierHydrating=true;clearTimeout(timer);
    try {
      form.reset();await new Promise(resolve=>setTimeout(resolve,0));
      const brief=value?.brief||{};
      if(brief.category)restoreBrief(form,brief);
      else for(const input of form.elements){
        if(!input.name || input.type==='radio' || input.readOnly || input.disabled)continue;
        input.value=brief[input.name]||'';
        input.dispatchEvent(new Event(input.tagName==='SELECT'?'change':'input',{bubbles:true}));
      }
      await results.restoreReference(value?.referenceId||null);
      designId=value?.designId||null;pending=value?.pending||null;autoImage=value?.autoImage===true;lastPayload='';
      if(value?.showResults && form.checkValidity())results.showDraft();
      return true;
    } finally {form.atelierHydrating=false;restoring=false;}
  }
  async function newDesign() {
    if(closed || restoring)return;
    clearTimeout(timer);remember();await chain.catch(()=>{});await sameAccount();
    const previous=latestDraft(customerId,sessionBinding);
    if(!await hydrate(null))return;
    token=crypto.randomUUID();draftURL(token);sequence++;remember();
    resumeCandidate=previous;resume.hidden=!resumeCandidate;
    status('Thiết kế mới đã sẵn sàng. Hãy chọn loại trang sức; lịch sử và thiết kế đã lưu vẫn được giữ nguyên.','ready');
  }
  form.atelierIntent={ready,save,remember,newDesign,
    state:()=>({expected_revision:revision,session_binding:sessionBinding}),
    workflow:()=>({designId,pending,autoImage}),
    setAutoImage(value){if(closed)return;autoImage=value===true;remember();},
    setDesign(id){if(closed)return;designId=id;if(id)pending=null;remember();},
    setPending(value){if(closed)return;pending=value;remember();},
    async isCurrent(expectedRevision,expectedBinding){
      await sameAccount();
      if(revision!==expectedRevision || sessionBinding!==expectedBinding)return false;
      const latest=await api.request('/atelier/design-brief');await sameAccount();
      return !closed && latest.revision===expectedRevision && latest.session_binding===expectedBinding && revision===expectedRevision;
    }
  };
  function schedule(){
    if(restoring||closed)return;
    remember();clearTimeout(timer);status('Bản nháp đã được giữ tại tab này; đang chờ lưu cho tài khoản.','dirty');
    timer=setTimeout(()=>save().catch(()=>{}),650);
  }
  for(const event of ['input','change','atelier-reference-change'])form.addEventListener(event,schedule);
  form.addEventListener('reset',event=>{if(!restoring&&!closed){event.preventDefault();newDesign().catch(error=>status(error.message,'error'));}});
  for(const button of document.querySelectorAll('[data-atelier-new]'))button.addEventListener('click',()=>newDesign().catch(error=>status(error.message,'error')));
  resume.addEventListener('click',async()=>{
    if(!resumeCandidate||restoring||closed)return;
    try{
      remember();clearTimeout(timer);await chain.catch(()=>{});await sameAccount();
      const current=await api.request('/atelier/design-brief');await sameAccount();revision=current.revision;
      if(!await hydrate(resumeCandidate))return;
      token=crypto.randomUUID();draftURL(token);remember();resume.hidden=true;
      form.dispatchEvent(new Event('atelier-resume-design'));
      status('Đã tiếp tục bản nháp bạn chọn.','saved');
    }catch(error){if(!closed)status(error.message,'error');}
  });
  window.addEventListener('storage',event=>{if(event.key==='lumiere_checkout_epoch'&&event.newValue!==epoch)blockAccount();});
  document.addEventListener('click',event=>{
    const link=event.target.closest('a');
    if(!link?.href || link.target==='_blank' || event.ctrlKey || event.metaKey || restoring || closed)return;
    remember();
    if(!['dirty','saving','error'].includes(form.dataset.saveState)||!form.checkValidity())return;
    event.preventDefault();save().then(()=>location.assign(link.href)).catch(()=>{});
  },true);
  window.addEventListener('beforeunload',event=>{
    if(!closed&&!remember()&&['dirty','saving','error','invalid'].includes(form.dataset.saveState)){event.preventDefault();event.returnValue='';}
  });
  window.addEventListener('pagehide',remember);
  form.inert=true;explore.disabled=true;status('Đang mở không gian thiết kế…','loading');
  try {
    await sameAccount();const saved=await api.request('/atelier/design-brief');await sameAccount();
    revision=saved.revision;sessionBinding=saved.session_binding;
    const current=!fresh?readDraft(token,customerId,sessionBinding):null;
    const explicitDesign=!fresh&&validReturnToken(params.get('design_id'))?params.get('design_id'):null;
    resumeCandidate=latestDraft(customerId,sessionBinding)||(saved.brief?{brief:saved.brief.form,referenceId:saved.reference?.id||null}:null);
    if(explicitDesign){
      const data=await api.request('/atelier/v1/designs/'+encodeURIComponent(explicitDesign));await sameAccount();
      if(data.design.status!=='ready'||data.design.pricing_snapshot)throw Error('Thiết kế đã chốt cần được xem trong Thiết kế của tôi.');
      await hydrate({brief:data.design.requirements.intent.form,designId:explicitDesign,showResults:true});
      status('Đã mở thiết kế bạn chọn từ tài khoản.','saved');
    }else if(current){
      await hydrate(current);
      if(Number.isInteger(current.serverRevision))revision=current.serverRevision;
      if(revision!==saved.revision){resumeCandidate=current;status('Bản nháp tại tab này khác brief đang lưu. Chọn Tiếp tục bản nháp để dùng bản này; nội dung chưa bị ghi đè.','error');}
      else status('Đã khôi phục bản nháp đang thực hiện tại tab này.','saved');
    }else if(!fresh&&validReturnToken(params.get('atelier_return'))&&results.isShowing()){
      status('Đã trở lại brief bạn đang xem.','saved');
    }else{
      await hydrate(null);status('Bắt đầu thiết kế mới bằng cách chọn loại trang sức. Bạn có thể chủ động tiếp tục bản nháp đã lưu.','ready');
    }
    draftURL(token);resume.hidden=!resumeCandidate;
  }catch(error){closed=true;results.hide();status(error.message+' Vui lòng tải lại để mở đúng brief.','error');}
  finally{
    restoring=false;form.atelierHydrating=false;
    if(!closed){form.inert=false;explore.disabled=false;remember();}
    resolveReady();
  }
  return form.atelierIntent;
}
