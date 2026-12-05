// Private Business APIs only. All external strings are rendered as text.
import {brief} from './atelier-order-detail.js?v=20261204p25';
export const STATES = {preparing:'Đang chuẩn bị',ready:'Đã lưu',submitted:'Chờ duyệt',approved:'Đã phê duyệt',rejected:'Đã từ chối',archived:'Đã lưu trữ',failed:'Không hoàn thành'};
export const money = value => {
  if(value==null)return 'Chưa xác định';
  const [whole,raw='']=String(value).split('.'),fraction=raw.replace(/0+$/,'');
  return `${new Intl.NumberFormat('vi-VN').format(BigInt(whole))}${fraction?','+fraction:''} VNĐ`;
};
export async function request(path, {method='GET', body, blob=false, signal}={}) {
  const controller = new AbortController(), cancel = () => controller.abort();
  signal?.addEventListener('abort',cancel,{once:true});if(signal?.aborted)controller.abort();
  const timeout = setTimeout(cancel,15000);
  try {
    const response = await fetch(`${window.LUMIERE_API.base}${path}`, {method,credentials:'include',cache:'no-store',signal:controller.signal,
      headers:body === undefined ? {} : {'Content-Type':'application/json'}, ...(body === undefined ? {} : {body:JSON.stringify(body)})});
    if (!response.ok) {
      const error = Error(response.status === 409 ? 'Dữ liệu đã thay đổi hoặc chưa đủ điều kiện. Tải lại để kiểm tra trước khi thao tác.' :
        response.status === 401 ? 'Vui lòng đăng nhập để tiếp tục.' : response.status === 403 ? 'Tài khoản không có quyền thực hiện.' :
        response.status === 503 ? 'Chức năng hiện chưa được bật hoặc dịch vụ tạm gián đoạn.' : 'Yêu cầu chưa hoàn thành. Hãy kiểm tra lại trạng thái đã lưu.');
      error.status=response.status;throw error;
    }
    return blob ? await response.blob() : await response.json();
  } finally {clearTimeout(timeout);signal?.removeEventListener('abort',cancel);}
}
function text(parent,tag,content,className) {
  const el=document.createElement(tag);el.textContent=content;if(className)el.className=className;parent.append(el);return el;
}
const detailSources=new WeakMap();
function json(parent,title,value) {
  const details=document.createElement('details');text(details,'summary',title);
  detailSources.set(details,value);
  const pre=text(details,'pre',JSON.stringify(value,null,2));pre.style.whiteSpace='pre-wrap';pre.style.overflowWrap='anywhere';parent.append(details);
}
// Presentation helpers are only used by the Account/Admin detail pages.
const detailLabels={text:'Nội dung',name:'Tên',label:'Nhãn',value:'Giá trị',unit:'Đơn vị',reason:'Lý do',classification:'Phân loại',dimensions:'Kích thước',customer_form:'Yêu cầu ban đầu',mode:'Cách chọn',description:'Mô tả',notes:'Ghi chú',id:'Mã'};
const technicalLabels={
  algorithm:'Thuật toán',amount_vnd:'Số tiền (VNĐ)',approval_complete:'Đã hoàn tất phê duyệt',asserts_manufacturability:'Khẳng định khả năng chế tác',audience:'Dành cho',available:'Có sẵn',available_for_purchase_under_brief:'Có thể mua theo yêu cầu',basis:'Cơ sở',behavior:'Hành vi',behavior_token_count:'Số token hành vi',billing:'Thanh toán dịch vụ',brand:'Thương hiệu',brief_revision:'Phiên bản yêu cầu',budget_vnd:'Ngân sách (VNĐ)',calculated_at:'Thời điểm tính',can_estimate:'Được tính giá dự kiến',can_submit:'Được gửi duyệt',can_submit_manual_quote:'Được yêu cầu báo giá thủ công',catalog_graph:'Đồ thị danh mục',catalog_sale_price_vnd:'Giá bán mẫu tham khảo (VNĐ)',category_id:'Mã loại trang sức',client_context_accepted:'Chấp nhận ngữ cảnh từ trình duyệt',collection:'Bộ sưu tập',comment:'Bình luận',compared_count:'Số ảnh đã so sánh',compared_run_id:'Mã lượt ảnh so sánh',compatibility:'Tính tương thích',completion_tokens:'Token hoàn thành',component_scores:'Điểm thành phần',components:'Các khoản dự toán',confirmed_price_vnd:'Giá chính thức (VNĐ)',confirmed_pricing_snapshot:'Bản ghi báo giá chính thức',content:'Nội dung',context_id:'Mã ngữ cảnh',created_at:'Ngày tạo',currency:'Tiền tệ',current_intent_fields:'Các trường yêu cầu hiện tại',custom_checkout_enabled:'Cho phép đặt mua thiết kế',custom_order:'Đặt mua thiết kế',customer_response:'Phản hồi khách hàng',decision:'Quyết định',delivery:'Đường dẫn ảnh riêng tư',design:'Thiết kế',design_id:'Mã thiết kế',design_name:'Tên thiết kế',differences:'Khác biệt',dimension:'Thuộc tính',distance:'Khoảng cách ảnh',does_not_verify_product_attributes:'Không xác minh thuộc tính sản phẩm',effective_weights:'Trọng số áp dụng',elapsed_seconds:'Thời gian (giây)',eligible:'Đủ điều kiện',encoding:'Mã hóa ký tự',estimate_basis:'Cơ sở dự toán',estimated_price_vnd:'Giá dự kiến (VNĐ)',evidence:'Bằng chứng',evidence_citations:'Trích dẫn bằng chứng',evidence_id:'Mã bằng chứng',evidence_ids:'Các mã bằng chứng',exact_duplicate:'Trùng khớp hoàn toàn',existing_order_id:'Mã đơn hàng liên kết',expires_at_utc:'Hết hạn (UTC)',facts:'Thông tin xác minh',feedback:'Đánh giá',feedback_at:'Ngày đánh giá',field:'Trường thông tin',finish_reason:'Lý do kết thúc',finished_at:'Thời điểm hoàn tất',form:'Biểu mẫu yêu cầu',gemstone:'Đá',gemstone_id:'Mã đá',generated:'Đã tạo',generation:'Thông tin sinh nội dung',grounded_history_affinity:'Mức liên quan từ lịch sử',handling:'Cách xử lý dữ liệu',height:'Chiều cao',history_may_override_current:'Lịch sử được ghi đè yêu cầu hiện tại',hybrid_relevance:'Độ phù hợp kết hợp',image:'Ảnh',image_generation_prompt:'Mô tả gửi tạo ảnh',images_generated:'Số ảnh đã tạo',inputs:'Dữ liệu đầu vào',intent:'Yêu cầu thiết kế',intent_revision:'Phiên bản yêu cầu thiết kế',interpretation:'Cách diễn giải',is_visible:'Được hiển thị',issued_at_utc:'Thời điểm cấp (UTC)',json_validation:'Kiểm tra cấu trúc dữ liệu',kg:'Đồ thị tri thức',kg_token_count:'Token đồ thị tri thức',kind:'Loại lượt xử lý',limitations:'Giới hạn',llm_generated:'Do mô hình ngôn ngữ tạo',locator:'Vị trí tham chiếu',manufacturing_feasibility:'Khả năng chế tác',manufacturing_price:'Giá chế tác',matches:'Các kết quả phù hợp',material:'Chất liệu',material_id:'Mã chất liệu',max_output_tokens:'Giới hạn token đầu ra',message_content:'Nội dung thông điệp',mime:'Định dạng ảnh',missing:'Thông tin còn thiếu',mmr_score:'Điểm đa dạng',model:'Mô hình',model_download_allowed:'Cho phép tải mô hình',model_output_contract:'Quy định đầu ra mô hình',near_duplicate:'Gần trùng',note:'Ghi chú',official_design_persisted:'Đã lưu thiết kế chính thức',official_quote_sha256:'SHA256 báo giá chính thức',output_tokens:'Token đầu ra',parent_run_id:'Mã lượt xử lý trước',path_type:'Loại liên kết',payment_methods:'Phương thức thanh toán',persistence:'Cách lưu trữ',personalization:'Cá nhân hóa',policy:'Chính sách',policy_version:'Phiên bản chính sách',positive_review_proofs:'Bằng chứng đánh giá tích cực',price_scope:'Phạm vi giá',pricing:'Dự toán',pricing_snapshot:'Bản ghi dự toán',pricing_status:'Trạng thái dự toán',private_requirements:'Yêu cầu riêng',private_values_sent_to_model:'Nội dung riêng gửi tới mô hình',product_id:'Mã sản phẩm',prompt_tokens:'Token đầu vào',prompt_version:'Phiên bản mô tả',proposal:'Đề xuất thiết kế',proposal_id:'Mã đề xuất',proposal_sha256:'SHA256 đề xuất',provenance_coverage:'Độ bao phủ nguồn gốc',provenance_sha256:'SHA256 nguồn gốc',provider:'Nhà cung cấp',provider_envelope:'Phản hồi nhà cung cấp',public_requirements:'Yêu cầu công khai',purpose:'Mục đích',quantity:'Số lượng',quote_sha256:'SHA256 báo giá',ranking:'Xếp hạng',rating:'Điểm đánh giá',raw_private_requests_require_review:'Yêu cầu riêng cần duyệt',reasoning_tokens:'Token suy luận',reference_and_citation_ownership:'Quyền đối với tham chiếu và trích dẫn',reference_products:'Sản phẩm tham khảo',request_sha256:'SHA256 yêu cầu',requested_value:'Nội dung yêu cầu',requirements:'Yêu cầu khách hàng',requirements_sha256:'SHA256 yêu cầu khách hàng',responded_at:'Ngày phản hồi',review_images:'Ảnh gửi duyệt',review_note:'Ghi chú duyệt',reviewed_at:'Ngày duyệt',reviewed_by:'Người duyệt',reviewer_id:'Mã người duyệt',revision:'Phiên bản',run_id:'Mã lượt xử lý',runs:'Các lượt xử lý',safe_error_code:'Mã lỗi',schema:'Cấu trúc dữ liệu',schema_version:'Phiên bản cấu trúc',score:'Điểm',selected_generation_id:'Mã ảnh đã chọn',selected_image_sha256:'SHA256 ảnh đã chọn',selected_image_version:'Phiên bản ảnh đã chọn',semantic:'Ngữ nghĩa',semantic_quality_validated:'Đã kiểm định chất lượng ngữ nghĩa',sha256:'Mã kiểm tra SHA256',similarity:'Độ tương đồng',similarity_percent:'Độ tương đồng (%)',similarity_score:'Điểm tương đồng',source_id:'Mã nguồn',source_references:'Nguồn tham khảo',source_status:'Trạng thái nguồn',specifications:'Thông số',stage:'Giai đoạn xử lý',status:'Trạng thái',status_label:'Nhãn trạng thái',stock:'Tồn kho',stone_free:'Không đính đá',stone_free_requested:'Yêu cầu không đính đá',stone_policy:'Yêu cầu về đá',store:'Nguồn lưu trữ',strategy:'Cách đề xuất',submission_history:'Lịch sử gửi duyệt',submission_mode:'Hình thức gửi duyệt',submission_revision:'Phiên bản gửi duyệt',submission_sha256:'SHA256 phiên gửi duyệt',submission_snapshot:'Bản ghi gửi duyệt',submitted_at:'Ngày gửi duyệt',taxonomy_ids:'Mã phân loại',threshold_basis:'Cơ sở ngưỡng',threshold_percent:'Ngưỡng (%)',total_tokens:'Tổng token',total_vnd:'Tổng tiền (VNĐ)',trust:'Độ tin cậy',unit_price_vnd:'Đơn giá (VNĐ)',unknowns:'Thông tin chưa xác định',url:'Đường dẫn',usable_as_instruction:'Được dùng làm chỉ dẫn',usage:'Mức sử dụng',user_id:'Mã khách hàng',variation:'Biến thể',verification:'Xác minh',verified_facts:'Thông tin đã xác minh',version:'Phiên bản',visual_style:'Phong cách mô tả',width:'Chiều rộng'
};
const technicalValues={manual_quote:'Báo giá thủ công',with_pricing:'Có dự toán',pricing_unavailable:'Chưa có cơ sở dự toán',estimated:'Giá dự kiến',not_assessed:'Chưa đánh giá',without_stones:'Không đính đá',customer_requirement:'Yêu cầu khách hàng',customer_requirements_not_verified_product_specs:'Yêu cầu khách hàng, chưa phải thông số sản phẩm đã xác minh',creative_design_proposal:'Ý tưởng thiết kế',grounded_requirements_not_human_relevance:'Dựa trên yêu cầu, chưa đánh giá mức phù hợp thủ công',customer_request_not_fact:'Yêu cầu khách hàng, chưa xác minh',customer_supplied:'Khách hàng cung cấp',preset:'Lựa chọn có sẵn',custom:'Tùy chỉnh',approval_required:'Cần phê duyệt',approved_pricing_policy:'Chính sách giá đã phê duyệt',verified_material_quantity_and_rates:'Khối lượng chất liệu và đơn giá đã xác minh',verified_stone_free_basis:'Cơ sở thiết kế không đính đá đã xác minh',verified_stone_specification_and_rates:'Thông số đá và đơn giá đã xác minh',category_labor_complexity_surcharge_basis:'Cơ sở công chế tác, độ phức tạp và phụ phí',verbatim_retained_locally_not_sent_to_model:'Giữ nguyên nội dung riêng, không gửi tới mô hình','not_interpreted_by_model; requires_review':'Không được mô hình diễn giải; cần xem xét',accepted:'Đã chấp nhận',declined:'Đã từ chối',queued:'Đang chờ',reserved:'Đã giữ lượt',running:'Đang xử lý',succeeded:'Thành công',unknown:'Chưa xác định',cancelled:'Đã hủy',content:'Nội dung',image:'Ảnh',hybrid:'Kết hợp',cod:'Thanh toán khi nhận hàng',sepay:'VietQR'};
const mappedFields=new Map();
const ownInformation=(mapping,key)=>Object.hasOwn(mapping,key)?mapping[key]:undefined;
function mappedField(key,value='') {
  // Reuse the existing brief vocabulary rather than maintaining another taxonomy.
  if(Object.hasOwn(Object.prototype,key))return null;
  const inheritedValue=typeof value==='string'&&Object.hasOwn(Object.prototype,value);
  const holder=document.createElement('div');
  brief(holder,{intent:{form:{[key]:inheritedValue?' ':value}}},{});
  const dt=holder.querySelector('dt'),dd=holder.querySelector('dd');
  return dt&&dd?{label:dt.textContent,value:inheritedValue?value:dd.textContent}:null;
}
function informationLabel(key) {
  if(/^\d+$/.test(key))return `Mục ${Number(key)+1}`;
  if(key==='category')return 'Loại trang sức';
  if(ownInformation(technicalLabels,key)||ownInformation(detailLabels,key))return ownInformation(technicalLabels,key)||ownInformation(detailLabels,key);
  if(!mappedFields.has(key))mappedFields.set(key,mappedField(key,' ')?.label||null);
  const label=mappedFields.get(key);if(label)return label;
  if(key.endsWith('-custom'))return `${informationLabel(key.slice(0,-7))} tùy chỉnh`;
  return 'Trường bổ sung ('+key+')';
}
function customerValue(value) {
  if(value==null||value==='')return 'Chưa có thông tin';
  if(Array.isArray(value))return value.map(customerValue).filter(v=>v!=='Chưa có thông tin').join('\n')||'Chưa có thông tin';
  if(typeof value==='object'){
    if(value.field&&Object.hasOwn(value,'value'))return (mappedField(value.field,value.value)?.label||'Yêu cầu riêng')+': '+customerValue(value.value);
    const values=['text','description','reason','name','label','value','requested_value'].filter(key=>value[key]!=null).map(key=>customerValue(value[key]));
    return [...new Set(values)].join('\n')||'Chưa có thông tin';
  }
  if(typeof value==='boolean')return value?'Có':'Không';
  const str=String(value);return str==='undefined'||str==='[object Object]'||/^[0-9a-f]{8}-[0-9a-f-]{27,}$/i.test(str)||/^[0-9a-f]{64}$/i.test(str)?'Chưa có thông tin':ownInformation(technicalValues,str)||ownInformation(STATES,str)||str;
}
function informationList(parent,rows) {
  const list=text(parent,'dl','','design-specs adt-specs');list.style.display='grid';list.style.margin='12px 0';
  for(const row of rows){
    const dt=text(list,'dt',row.label),dd=text(list,'dd',row.value);dt.style.overflowWrap=dd.style.overflowWrap='anywhere';
    if(row.path){dt.dataset.path=dd.dataset.path=row.path;dd.dataset.kind=row.kind;dd.dataset.sourceValue=row.source;}
  }
  return list;
}
function businessInformation(title,value,d) {
  const rows=[];
  const add=(label,value)=>{if(value!=null&&value!=='')rows.push({label,value});};
  const date=value=>{if(typeof value!=='string')return null;const parsed=new Date(value);return Number.isNaN(parsed.getTime())?null:parsed.toLocaleString('vi-VN');};
  const amount=value=>value!=null&&/^[0-9]+(?:\.[0-9]+)?$/.test(String(value))?money(value):null;
  if(title==='Cơ sở và snapshot dự toán'){
    add('Trạng thái dự toán',ownInformation(technicalValues,value?.status));
    const missing=Array.isArray(value?.missing)?value.missing.map(key=>ownInformation(technicalValues,key)).filter(Boolean):[];
    if(missing.length){add('Lý do chưa đủ cơ sở tính giá','Chưa có đầy đủ cơ sở đã xác minh để lập dự toán.');add('Thông tin cần bổ sung',missing.join('; '));}
    add('Giá dự kiến',amount(value?.total_vnd));
  }else if(title==='Lịch sử gửi duyệt'&&Array.isArray(value)){
    value.forEach((item,index)=>{
      if(!item||typeof item!=='object')return;
      const prefix=`Lần gửi ${index+1} · `,quote=item.confirmed_pricing_snapshot;
      add(prefix+'Thời gian gửi',date(item.submitted_at||item.submission_snapshot?.submitted_at));
      add(prefix+'Trạng thái',ownInformation(STATES,item.status));
      // History records do not always store status; do not infer a decision.
      add(prefix+'Kết quả xử lý',ownInformation(STATES,item.decision));
      add(prefix+'Thời gian xử lý',date(item.reviewed_at));
      add(prefix+'Giá dự kiến',amount(item.estimated_price_vnd));
      add(prefix+'Báo giá chính thức',amount(item.confirmed_price_vnd??quote?.amount_vnd));
      add(prefix+'Lý do quyết định',displayNarrative(item.review_note||quote?.note));
    });
  }else if(title==='Phiên gửi duyệt hiện tại'&&value&&typeof value==='object'){
    add('Trạng thái',ownInformation(STATES,d.status));
    if(Number.isInteger(value.selected_image_version)&&value.selected_image_version>0)add('Phiên bản ảnh đã gửi duyệt',`Phiên bản ${value.selected_image_version}`);
    add('Thời gian gửi',date(value.submitted_at));
    if(value.submission_mode==='manual_quote')add('Hình thức gửi duyệt',technicalValues.manual_quote);
  }
  return rows;
}
function displayNarrative(value) {
  if(typeof value!=='string')return null;
  const content=value.trim();
  if(!content||/undefined|\[object Object\]|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{22,}|[0-9a-f]{64}|sha256|\w+_\w+|https?:\/\/|(?:^|\s)[A-Z]:\\/i.test(content)||/^[\[{]/.test(content))return null;
  return content;
}
function customerInformation(value,d,existing,seen) {
  const rows=[];
  function add(label,value){
    if(value==null||value===''||value==='Chưa có thông tin')return;
    const signature=label+'\u0000'+value;
    if(seen.has(signature))return;seen.add(signature);rows.push({label,value});
  }
  function form(values){
    if(!values||typeof values!=='object')return;
    for(const [key,value] of Object.entries(values)){
      if(value==null||value==='')continue;
      if(key==='material'||key==='gemstone'){
        const named=d.proposal?.[key];if(named&&String(named.id)===String(value)&&typeof named.name==='string')add(key==='material'?'Chất liệu':'Đá',named.name);continue;
      }
      const display=typeof value==='object'?customerValue(value):value;
      const mapped=mappedField(key,display);
      if(mapped)add(mapped.label,mapped.value);
      else if(key.endsWith('-custom')){const base=mappedField(key.slice(0,-7),display);if(base)add(base.label+' tùy chỉnh',String(display));}
    }
  }
  if(value?.customer_form)form(value.customer_form);
  if(value?.dimensions&&typeof value.dimensions==='object')for(const [key,dimension] of Object.entries(value.dimensions)){
    if(dimension?.value==null)continue;
    const field=mappedField(key,String(dimension.value));if(!field)continue;
    const unit=typeof dimension.unit==='string'?dimension.unit:'';
    const display=String(dimension.value)+(unit?' '+unit:'');
    const current=existing.get(field.label);
    if(current&&current.textContent===field.value){current.textContent=display;seen.add(field.label+'\u0000'+display);}
    else add(field.label,display);
  }
  for(const [key,label] of [['material','Chất liệu'],['gemstone','Đá']])if(value&&Object.hasOwn(value,key)){
    const item=value[key];if(typeof item==='string')add(label,item);
    else if(item?.stone_free_requested)add(label,'Không đính đá');
    else if(typeof item?.name==='string'||typeof item?.label==='string')add(label,item.name||item.label);
  }
  // Descriptive fields are already visible above their expandable source record.
  return rows;
}
function readableDetails(root,d,admin,briefList) {
  const existing=new Map(),seen=new Set();
  if(briefList)for(const dt of briefList.querySelectorAll('dt')){const dd=dt.nextElementSibling;existing.set(dt.textContent,dd);seen.add(dt.textContent+'\u0000'+dd.textContent);}
  for(const details of root.querySelectorAll('details')){
    if(!detailSources.has(details))continue;
    const value=detailSources.get(details),summary=details.querySelector('summary'),title=summary.textContent;
    if(title==='Thông số đã lưu đầy đủ'||title==='Chi tiết chất liệu và đá đã lưu'){
      const rows=customerInformation(value,d,existing,seen);
      if(rows.length){const list=briefList||root.querySelector('.adt-pane');const extra=informationList(list,rows);if(briefList)extra.replaceWith(...extra.children);}
    }
    const rows=admin?businessInformation(title,value,d):[];
    if(!rows.length){details.remove();continue;}
    details.replaceChildren(summary);if(title==='Cơ sở và snapshot dự toán')summary.textContent='Cơ sở tính giá dự kiến';
    details.open=false;informationList(details,rows);
  }
  const technical=root.querySelector('.adt-technical');if(technical&&!technical.querySelector('details'))technical.remove();
}
function detailValue(value) {
  return customerValue(value);
}
function detailBrief(content,d,admin) {
  // brief() expects primitive form fields and a non-null proposal. Normalize a
  // presentation copy only; the original API objects and action payloads stay intact.
  const form=d.requirements?.intent?.form||{};
  const extra=[];
  const safeForm=Object.fromEntries(Object.entries(form).filter(([key,value])=>{
    if(value==null||value==='')return false;
    if((key==='budget'&&(typeof value==='object'||!Number.isFinite(Number(value))))||(key==='category'&&typeof value==='object')){extra.push([key==='budget'?'Ngân sách ban đầu':'Loại trang sức',(admin?detailValue:customerValue)(value)]);return false;}
    return true;
  }).map(([key,value])=>[key,typeof value==='object'?(admin?detailValue(value):customerValue(value)):value]));
  const proposal=d.proposal||{},safeProposal={...proposal};
  for(const key of ['material','gemstone']){
    const value=proposal[key];
    if(value!=null&&typeof value==='object')safeProposal[key]={name:admin?detailValue(value.name??value.label??(key==='gemstone'&&value.stone_free_requested?'Không đính đá':value)):customerValue(value.name??value.label??(key==='gemstone'&&value.stone_free_requested?'Không đính đá':null))};
  }
  brief(content,{...d.requirements,intent:{...d.requirements?.intent,form:safeForm}},safeProposal);
  const list=content.lastElementChild;for(const [label,value] of extra){text(list,'dt',label);text(list,'dd',value);}
}
function detailGallery(gallery,d) {
  gallery.classList.add('adt-gallery');
  const photos=[...gallery.querySelectorAll('.design-photo')];
  const caption=text(gallery,'p','','adt-view-caption');caption.setAttribute('role','status');
  const thumbnails=text(gallery,'div','','adt-thumbnails');thumbnails.setAttribute('aria-label','Chọn phiên bản để xem, không thay đổi ảnh đã chọn');
  function view(index){
    photos.forEach((photo,i)=>photo.hidden=i!==index);
    [...thumbnails.children].forEach((button,i)=>button.setAttribute('aria-pressed',String(i===index)));
    const photo=photos[index];if(photo)caption.textContent=`Đang xem phiên bản ${photo.dataset.version}${photo.dataset.selected==='true'?' · Ảnh đã chọn thực tế':' · Chỉ xem ảnh, chưa thay đổi ảnh đã chọn'}`;
  }
  photos.forEach((photo,index)=>{
    const selected=photo.dataset.selected==='true';
    const button=text(thumbnails,'button','','adt-thumbnail');button.type='button';button.dataset.selected=String(selected);
    button.setAttribute('aria-label',`Xem phiên bản ${photo.dataset.version}${selected?' · Ảnh đã chọn thực tế':''}`);
    const preview=text(button,'span','◇','adt-thumb-preview');preview.setAttribute('aria-hidden','true');
    text(button,'small',`V${photo.dataset.version}${selected?' · Đã chọn':''}`);
    photo._detailPreview=preview;
    const img=photo.querySelector('img');if(img){const clone=img.cloneNode();clone.alt='';clone.width=clone.height=72;preview.replaceChildren(clone);}
    button.onclick=()=>view(index);
  });
  if(photos.length)view(Math.max(0,photos.findIndex(photo=>photo.dataset.selected==='true')));
  else{const empty=text(gallery,'div','','adt-no-image');text(empty,'span','◇');text(empty,'p','Chưa có ảnh để xem.');caption.hidden=thumbnails.hidden=true;}
}
let detailSequence=0;
function arrangeDetail(root,data,admin) {
  const d=data.design,p=d.proposal||{};
  root.classList.add('atelier-detail',admin?'atelier-detail--admin':'atelier-detail--customer');
  const content=root.querySelector('.design-information');
  const originals=[...content.children],title=content.querySelector('h3'),badge=content.querySelector('.design-state');
  const header=text(root,'header','','adt-header');
  const back=root.previousElementSibling;
  if(back?.matches('a[href="#designs"],a[href="#requests"]')){back.classList.add('adt-back');header.append(back);}
  else{const link=text(header,'a',admin?'Danh sách yêu cầu':'Danh sách thiết kế','adt-back');link.href=admin?'#requests':'#designs';}
  const titlebar=text(header,'div','','adt-titlebar');titlebar.append(title,badge);badge.dataset.status=d.status||'';
  const overview=text(root,'div','','adt-overview');
  const gallery=root.querySelector('.design-visual');if(gallery)overview.append(gallery);
  const summary=text(overview,'section','','adt-summary');text(summary,'h4','Thông tin tổng quan');
  const facts=text(summary,'dl','','adt-facts'),briefList=originals.find(el=>el.matches('dl.design-specs')&&!el.hasAttribute('data-detail-pricing'));
  const pairs=new Map();if(briefList)for(const dt of briefList.querySelectorAll('dt'))pairs.set(dt.textContent,dt.nextElementSibling?.textContent);
  const category=p.category_id==null?null:mappedField('category',p.category_id)?.value;
  for(const [label,value] of [['Loại trang sức',pairs.get('Loại trang sức')||category],['Chất liệu',pairs.get('Chất liệu')],['Phong cách',pairs.get('Phong cách')||p.visual_style?.text],['Chủ đề',pairs.get('Chủ đề')],['Ngân sách ban đầu',pairs.get('Ngân sách ban đầu')],['Giá dự kiến',money(d.estimated_price_vnd)],['Giá chính thức',money(d.confirmed_price_vnd)]]){text(facts,'dt',label);text(facts,'dd',value!=null&&typeof value==='object'?(admin?detailValue:customerValue)(value):value||'Chưa có thông tin');}
  if(!admin){
    const purchase=[...content.querySelectorAll('[data-customer-purchase-action]')];
    if(purchase.length)text(summary,'div','','design-actions').append(...purchase);
  }
  badge.textContent=ownInformation(STATES,d.status)||'Chưa xác định trạng thái';
  text(summary,'p',ownInformation(STATES,d.status)||'Chưa xác định trạng thái','adt-status-note');
  const tabs=text(root,'div','','adt-tabs');tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','Nội dung thiết kế');
  const uid='detail-'+(++detailSequence),panes={};
  for(const [key,label] of [['specs','Thông số'],['idea','Ý tưởng thiết kế'],['quote','Báo giá']]){
    const tab=text(tabs,'button',label);tab.type='button';tab.id=uid+'-tab-'+key;tab.setAttribute('role','tab');tab.setAttribute('aria-controls',uid+'-'+key);
    const pane=text(root,'section','','adt-pane');pane.id=uid+'-'+key;pane.setAttribute('role','tabpanel');pane.setAttribute('aria-labelledby',tab.id);panes[key]=pane;
    tab.onclick=()=>select(key);
    tab.onkeydown=e=>{const buttons=[...tabs.children],i=buttons.indexOf(tab);let next;if(e.key==='ArrowRight')next=(i+1)%3;else if(e.key==='ArrowLeft')next=(i+2)%3;else if(e.key==='Home')next=0;else if(e.key==='End')next=2;else return;e.preventDefault();buttons[next].focus();buttons[next].click();};
  }
  function select(key){for(const [name,pane] of Object.entries(panes)){const active=name===key;pane.hidden=!active;const tab=tabs.querySelector('[aria-controls="'+pane.id+'"]');tab.setAttribute('aria-selected',String(active));tab.tabIndex=active?0:-1;}}
  text(panes.specs,'h4','Thông số thiết kế');
  if(briefList){briefList.classList.add('adt-specs');panes.specs.append(briefList);}
  if(!briefList?.children.length)text(panes.specs,'p','Chưa có thông số đã lưu.');
  if(p.specifications)json(panes.specs,'Thông số đã lưu đầy đủ',p.specifications);
  if(p.material||p.gemstone)json(panes.specs,'Chi tiết chất liệu và đá đã lưu',{material:p.material,gemstone:p.gemstone});
  text(panes.idea,'h4','Ý tưởng thiết kế');text(panes.quote,'h4','Thông tin báo giá');
  const technical=text(root,'section','','adt-technical');if(admin)text(technical,'h4','Thông tin kỹ thuật');
  const management=text(root,'section','','adt-management');text(management,'h4',admin?'Báo giá và phê duyệt':'Quản lý thiết kế');
  const actions=content.querySelector('.design-actions'),message=content.querySelector('.design-feedback'),form=content.querySelector('.ad-review');
  if(form)management.append(form);
  if(message)management.append(message);
  if(actions)management.append(actions);
  let ideas=0,tech=0;
  for(const node of originals){
    if(node.hasAttribute('data-customer-purchase-action'))continue;
    if([title,badge,briefList,actions,message,form].includes(node))continue;
    if(node.matches('a.button')){actions.append(node);continue;}
    if(node.matches('[data-detail-idea]')){panes.idea.append(node);ideas++;continue;}
    if(node.matches('details')){technical.append(node);tech++;continue;}
    panes.quote.append(node);
  }
  for(const [key,label] of [['personalization','Cá nhân hóa'],['private_requirements','Yêu cầu riêng']])if(p[key]!=null){
    const narratives=[];
    if(key==='personalization'){
      const reason=displayNarrative(p[key]?.reason);if(reason)narratives.push(reason);
    }else if(Array.isArray(p[key]))for(const item of p[key]){
      if(!item||typeof item.field!=='string')continue;
      const field=mappedField(item.field,typeof item.value==='string'?item.value:'');
      const value=displayNarrative(field?.value);
      if(field&&value&&pairs.get(field.label)!==value)narratives.push(`${field.label}: ${value}`);
    }
    const unique=[...new Set(narratives)].filter(value=>![...panes.idea.querySelectorAll('p')].some(node=>node.textContent===value));
    if(unique.length){text(panes.idea,'h5',label);for(const narrative of unique)text(panes.idea,'p',narrative,'adt-rich-text');ideas++;}
  }
  if(!ideas)text(panes.idea,'p','Chưa có ý tưởng thiết kế đã hoàn thành.');
  technical.hidden=!tech;
  // Keep the original host attached: quote-response dialogs close over it.
  management.append(content);readableDetails(root,d,admin,briefList);select('specs');
}
export function mountDetail(root,data,{admin=false,reload=()=>{},compact=false}={}) {
  const d=data.design,urls=new Set(),controller=new AbortController();let disposed=false,busy=false;
  const detailPage=!compact&&!!root.closest('[data-account-designs],.admin-designs #ad-requests');
  const customerDetail=detailPage&&!admin;
  const controls=[];
  root.replaceChildren();const content=text(root,'div','','design-information');
  text(content,'h3',d.proposal?.design_name||'Thiết kế cá nhân');text(content,'p',STATES[d.status]||d.status,'design-state');
  text(content,'p',`Giá dự kiến: ${money(d.estimated_price_vnd)} · Giá chính thức: ${money(d.confirmed_price_vnd)}`,'design-price');
  const estimate=d.pricing_snapshot;
  if(d.confirmed_price_vnd!=null){
    text(content,'p','Báo giá chính thức đã được LUMIÈRE xác nhận. Vui lòng xem ảnh đã chọn và ghi chú trước khi phản hồi.');
  }else if(estimate) {
    const lines=text(content,'dl','','design-specs');if(detailPage)lines.setAttribute('data-detail-pricing','');
    for(const line of estimate.components||[]){text(lines,'dt',line.label);text(lines,'dd',`${line.quantity} ${line.unit} × ${money(line.unit_price_vnd)} = ${money(line.amount_vnd)}`);}
    text(content,'p',estimate.status==='estimated'?'Giá dự kiến để tham khảo. LUMIÈRE sẽ xác nhận báo giá chính thức sau khi duyệt.':'LUMIÈRE sẽ báo giá chính thức sau khi xem yêu cầu thiết kế của bạn.');
    if(admin)json(content,'Cơ sở và snapshot dự toán',estimate);
  }else text(content,'p','Hãy chọn ảnh thiết kế và gửi yêu cầu để LUMIÈRE tư vấn báo giá.');
  if(d.review_note)text(content,'p',`${d.status==='rejected'?'Lý do từ chối':'Ghi chú duyệt'}: ${d.review_note}`,'design-review-note');
  if(d.status==='rejected')text(content,'p','Gửi lại giữ nguyên proposal, ảnh và dự toán. Để thay đổi ý tưởng, hãy tạo thiết kế mới.');
  if(!compact) {
    if(detailPage)detailBrief(content,d,admin);else brief(content,d.requirements,d.proposal);
    if(d.proposal?.description){const node=text(content,'p',detailPage?(admin?detailValue(d.proposal.description):customerValue(d.proposal.description)):d.proposal.description);if(detailPage)node.setAttribute('data-detail-idea','');}
    if(d.proposal?.visual_style){
      const style=d.proposal.visual_style;
      const node=text(content,'p',detailPage?(admin?detailValue:customerValue)(style&&typeof style==='object'&&!Array.isArray(style)&&style.text!=null?style.text:style):style);
      if(detailPage){node.setAttribute('data-detail-idea','');if(typeof style==='object'){json(content,'Chi tiết phong cách đã lưu',style);content.lastElementChild.setAttribute('data-detail-idea','');}}
    }
    if(admin){
      json(content,'Yêu cầu của khách hàng',d.requirements);json(content,'Đề xuất đã lưu',d.proposal);json(content,'Lịch sử gửi duyệt',d.submission_history||[]);
      if(d.submission_snapshot)json(content,'Phiên gửi duyệt hiện tại',d.submission_snapshot);
      if(d.confirmed_pricing_snapshot)json(content,'Báo giá chính thức',d.confirmed_pricing_snapshot);
    }
    const gallery=text(root,'div','','design-visual');
    const images=admin?data.review_images||[]:(data.runs||[]).filter(r=>r.kind==='image').map(r=>({...r,run_id:r.id,delivery:r.image?.delivery}));
    for(const image of images) {
      const figure=text(gallery,'figure','','design-photo');text(figure,'figcaption',`Phiên bản ${image.version}${image.run_id===d.selected_generation_id?' · Ảnh đã chọn':''}${image.status&&image.status!=='succeeded'?' · Đang xử lý':''}`);
      if(detailPage){figure.dataset.version=image.version??'Chưa xác định';figure.dataset.selected=String(image.run_id===d.selected_generation_id);}
      if(image.feedback?.rating)text(figure,'p',`Đánh giá ${image.feedback.rating}/5 · ${image.feedback.comment||''}`);
      if(image.delivery)request(image.delivery,{blob:true,signal:controller.signal}).then(blob=>{
        if(disposed)return;const url=URL.createObjectURL(blob);urls.add(url);const img=document.createElement('img');img.src=url;img.alt=`Ảnh thiết kế phiên bản ${image.version}`;img.width=512;img.height=512;figure.prepend(img);
        if(detailPage&&figure._detailPreview){const clone=img.cloneNode();clone.alt='';clone.width=clone.height=72;figure._detailPreview.replaceChildren(clone);}
      }).catch(()=>{if(!disposed)text(figure,'p','Chưa tải được ảnh riêng tư. Tải lại để thử lại.');});
      if(!admin&&image.status==='succeeded') {
        const selected=image.run_id===d.selected_generation_id;
        const frozen=!!d.pricing_snapshot||d.status!=='ready'||(data.runs||[]).some(r=>['queued','reserved','running','unknown'].includes(r.status));
        const choose=button(selected?'Ảnh đang chọn':'Chọn ảnh này',selected||frozen,async()=>{
          await request(`/atelier/v1/designs/${encodeURIComponent(d.id)}/selected-image`,{method:'POST',body:{run_id:image.run_id},signal:controller.signal});
          await reload();
        },figure);
        choose.setAttribute('aria-pressed',String(selected));
      }
    }
    if(!images.length)text(gallery,'p','Chưa có phiên bản ảnh.');
    if(detailPage)detailGallery(gallery,d);
  }
  const message=text(content,'p','','design-feedback');message.setAttribute('role','status');
  const actions=text(content,'div','','design-actions');
  function button(label,disabled,action,target=actions) {
    const b=text(target,'button',label,'button button-outline');b.type='button';b.disabled=disabled;controls.push([b,disabled]);
    b.onclick=async()=>{if(busy||disposed)return;busy=true;controls.forEach(([x])=>x.disabled=true);root.setAttribute('aria-busy','true');
      try{await action();}catch(error){if(!disposed)message.textContent=error.message;}
      finally{busy=false;if(!disposed){root.setAttribute('aria-busy','false');controls.forEach(([x,off])=>x.disabled=off);}}};return b;
  }
  const prefix=`/atelier/v1/designs/${encodeURIComponent(d.id)}`;
  const response=d.custom_order?.customer_response;
  if(response){text(content,'p',`Phản hồi khách hàng: ${response.decision==='accepted'?'Đã chấp nhận báo giá':'Đã từ chối báo giá'}${response.reason?' · Lý do: '+response.reason:''}`,'design-review-note');}
  else if(admin&&d.status==='approved')text(content,'p','Chờ khách hàng phản hồi báo giá chính thức.');
  if(d.custom_order?.existing_order_id){const link=text(content,'a',customerDetail?'Xem đơn hàng':'Theo dõi đơn thiết kế','button button-dark');link.href=admin?'/pages/admin/orders.html':'/pages/order-detail.html?id='+d.custom_order.existing_order_id;if(customerDetail)link.setAttribute('data-customer-purchase-action','');}
  if(admin) {
    const form=text(content,'form','','ad-review');form.onsubmit=e=>e.preventDefault();
    const priceLabel=text(form,'label','Giá chính thức (VND)'),price=document.createElement('input');price.type='text';price.inputMode='numeric';price.maxLength=16;price.pattern='[0-9]+';priceLabel.append(price);
    const noteLabel=text(form,'label','Khả năng chế tác / lý do quyết định'),note=document.createElement('textarea');note.maxLength=2000;note.required=true;noteLabel.append(note);
    const disabled=d.status!=='submitted';price.disabled=note.disabled=disabled;let frozen=null;
    for(const [decision,label] of [['approved','Phê duyệt và xác nhận giá'],['rejected','Từ chối']])button(label,disabled,async()=>{
      if(!note.value.trim()){message.textContent='Vui lòng nêu đánh giá khả năng chế tác hoặc lý do từ chối.';return;}
      if(decision==='approved'&&(!/^[0-9]{1,16}$/.test(price.value)||BigInt(price.value)<=0n)){message.textContent='Nhập giá nguyên dương bằng VND, tối đa 16 chữ số.';return;}
      const payload={submission_revision:d.submission_revision,decision,note:note.value.trim(),...(decision==='approved'?{official_price_vnd:price.value}:{})};
      if(frozen&&JSON.stringify(frozen)!==JSON.stringify(payload)){message.textContent='Hãy tải lại để kiểm tra kết quả yêu cầu trước.';return;}
      frozen=payload;price.disabled=note.disabled=true;
      await request(`/admin/atelier/designs/${encodeURIComponent(d.id)}/review`,{method:'POST',body:frozen,signal:controller.signal});
      message.textContent='Đã ghi nhận quyết định.';controls.forEach(pair=>pair[1]=true);await reload();
    });
  }else {
    if(d.status==='ready'&&!d.pricing_snapshot){const link=text(content,'a','Tiếp tục thiết kế','button button-outline');link.href='/pages/design-atelier.html?design_id='+encodeURIComponent(d.id);}
    const quote=d.confirmed_pricing_snapshot;
    const validQuote=!customerDetail||(d.custom_order?.approval_complete===true&&
      /^[a-f0-9]{64}$/i.test(d.custom_order?.official_quote_sha256||'')&&
      /^[0-9]+(?:\.0+)?$/.test(String(d.confirmed_price_vnd))&&BigInt(String(d.confirmed_price_vnd).split('.')[0])>0n&&
      quote?.schema_version==='atelier-official-price-v1'&&quote.currency==='VND'&&quote.design_id===d.id&&
      String(quote.amount_vnd)===String(d.confirmed_price_vnd).split('.')[0]&&
      quote.submission_revision===d.submission_revision&&quote.selected_generation_id===d.selected_generation_id);
    if(d.status==='approved'&&validQuote&&!response&&!d.custom_order?.existing_order_id){
      for(const [decision,label] of [['accepted',customerDetail?'CHẤP NHẬN BÁO GIÁ & THANH TOÁN':'Chấp nhận báo giá'],['declined','Từ chối báo giá']]){
      const action=button(label,false,async()=>{
        const dialog=document.createElement('dialog');dialog.className='stock-dialog';text(dialog,'h3',label);text(dialog,'p',`Giá chính thức: ${money(d.confirmed_price_vnd)}. Phản hồi sẽ được gửi tới LUMIÈRE và lưu cùng báo giá này.`);
        const form=document.createElement('form');dialog.append(form);let reason;
        if(decision==='declined'){const wrap=text(form,'label','Lý do từ chối (không bắt buộc)');reason=document.createElement('textarea');reason.maxLength=2000;wrap.append(reason);}
        const status=text(form,'p','');status.setAttribute('role','status');const confirm=text(form,'button','Xác nhận','button button-dark');confirm.type='submit';
        const close=text(form,'button','Đóng','button button-outline');close.type='button';close.onclick=()=>dialog.close();let pending=false;
        dialog.addEventListener('cancel',e=>{if(pending)e.preventDefault();});dialog.addEventListener('close',()=>dialog.remove());content.append(dialog);dialog.showModal();
        controller.signal.addEventListener('abort',()=>{dialog.close();dialog.remove();},{once:true});
        form.onsubmit=async event=>{event.preventDefault();if(pending)return;pending=true;confirm.disabled=close.disabled=true;if(reason)reason.disabled=true;
          try{
            await request(prefix+'/quote-response',{method:'POST',body:{decision,reason:reason?.value.trim()||null,expected_submission_revision:d.submission_revision,official_quote_sha256:d.custom_order.official_quote_sha256},signal:controller.signal});
            if(customerDetail&&decision==='accepted'){
              const current=(await request(prefix,{signal:controller.signal})).design;
              if(disposed)return;
              if(current.custom_order?.existing_order_id){location.assign('/pages/order-detail.html?id='+encodeURIComponent(current.custom_order.existing_order_id));return;}
              if(current.custom_order?.eligible&&current.custom_order.customer_response?.decision==='accepted'&&current.custom_order.official_quote_sha256===d.custom_order.official_quote_sha256){location.assign('/pages/checkout.html?custom_design='+encodeURIComponent(d.id));return;}
            }
            dialog.close();await reload();
          }
          catch(error){status.textContent=error.message;pending=false;close.disabled=confirm.disabled=false;if(reason)reason.disabled=false;}
        };
      });
      if(customerDetail){action.setAttribute('data-customer-purchase-action','');if(decision==='accepted'){action.classList.remove('button-outline');action.classList.add('button-dark');}}
      }
    }
    if(d.custom_order?.eligible&&(!customerDetail||(d.status==='approved'&&validQuote&&response?.decision==='accepted'&&response.quote_sha256===d.custom_order.official_quote_sha256&&!d.custom_order.existing_order_id))){const link=text(content,'a',customerDetail?'THANH TOÁN':'Đặt hàng','button button-dark');link.href='/pages/checkout.html?custom_design='+encodeURIComponent(d.id);if(customerDetail)link.setAttribute('data-customer-purchase-action','');}
    if(response?.decision==='accepted'&&!d.custom_order?.eligible&&!d.custom_order?.existing_order_id)text(content,'p','Đã ghi nhận chấp nhận báo giá. Chức năng đặt hàng đang tạm dừng; vui lòng liên hệ LUMIÈRE.');
    const active=(data.runs||[]).some(r=>['queued','reserved','running','unknown'].includes(r.status));
    button('Lưu thiết kế',!d.proposal,async()=>{await request(`${prefix}/save`,{method:'POST',body:{},signal:controller.signal});message.textContent='Thiết kế đã được lưu trên tài khoản.';});
    if(d.status!=='approved'){
    button('Tính giá dự kiến',!d.can_estimate||active,async()=>{
      const result=await request(`${prefix}/estimate`,{method:'POST',body:{},signal:controller.signal});
      if(result.status==='estimated'||result.sha256)await reload();else message.textContent='LUMIÈRE sẽ tư vấn báo giá chính thức sau khi xem yêu cầu thiết kế.';
    });
    button(d.status==='rejected'?'Gửi lại để duyệt':'Gửi Admin duyệt',!d.can_submit||active,async()=>{
      await request(`${prefix}/submit`,{method:'POST',signal:controller.signal,body:{expected_submission_revision:d.submission_revision,selected_generation_id:d.selected_generation_id,pricing_sha256:estimate.sha256}});
      controls.forEach(pair=>pair[1]=true);await reload();
    });
    }
  }
  button('Tải lại trạng thái',false,reload);
  if(detailPage)arrangeDetail(root,data,admin);
  const dispose=()=>{disposed=true;controller.abort();for(const url of urls)URL.revokeObjectURL(url);urls.clear();};
  window.addEventListener('pagehide',dispose,{once:true});return ()=>{dispose();window.removeEventListener('pagehide',dispose);};
}
