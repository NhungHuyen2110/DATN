const labels={'category':'Loại trang sức','occasion':'Dịp sử dụng','audience':'Dành cho','theme':'Chủ đề','season':'Mùa','color':'Màu sắc','style':'Phong cách','budget':'Ngân sách ban đầu','notes':'Ghi chú','ring-mode':'Kiểu nhẫn','ring-size-1':'Ni nhẫn 1','ring-size-2':'Ni nhẫn 2','ring-width':'Độ rộng thân (mm)','ring-shape':'Dáng nhẫn','ring-stone-shape':'Dáng đá','ring-engrave':'Khắc chữ','ring-engraving-1':'Nội dung khắc 1','ring-engraving-2':'Nội dung khắc 2','necklace-length':'Chiều dài dây (cm)','necklace-chain':'Kiểu dây','necklace-stones':'Bố trí đá','pendant':'Mặt dây','wrist-size':'Chu vi cổ tay (cm)','bracelet-style':'Kiểu lắc','charm':'Charm','charm-count':'Số charm','earring-type':'Dạng bông tai','earring-shape':'Dáng bông tai','earring-size':'Kích thước','earring-lock':'Kiểu khóa','earring-symmetry':'Cách phối','earring-left-design':'Thiết kế bên trái','earring-right-design':'Thiết kế bên phải','lettering-text':'Nội dung chữ','lettering-font':'Kiểu chữ','lettering-heart':'Thêm trái tim','zodiac-sign':'Cung hoàng đạo'};
const values={birthday:'Sinh nhật',wedding:'Đám cưới',proposal:'Cầu hôn',anniversary:'Kỷ niệm',valentine:'Lễ tình nhân',graduation:'Tốt nghiệp',everyday:'Hằng ngày',other:'Khác',male:'Nam',female:'Nữ',love:'Tình yêu',nature:'Thiên nhiên',floral:'Hoa',ocean:'Biển cả',zodiac:'Cung hoàng đạo',family:'Gia đình',luck:'May mắn',spring:'Xuân',summer:'Hạ',autumn:'Thu',winter:'Đông',white:'Trắng',gold:'Vàng',pink:'Hồng',red:'Đỏ',blue:'Xanh dương',green:'Xanh lá',purple:'Tím',black:'Đen',elegant:'Thanh lịch',minimalist:'Tối giản',refined:'Tinh tế',single:'Nhẫn đơn',pair:'Nhẫn cặp',yes:'Có',no:'Không',heart:'Trái tim',flower:'Hoa',butterfly:'Cánh bướm',infinity:'Vô cực',star:'Ngôi sao',moon:'Mặt trăng',teardrop:'Giọt nước',clover:'Cỏ bốn lá',leaf:'Chiếc lá',geometric:'Hình học',letter:'Chữ cái',name:'Tên riêng',none:'Không',handwritten:'Viết tay',modern:'Hiện đại',classic:'Cổ điển',symmetric:'Đối xứng',asymmetric:'Bất đối xứng'};
export function brief(parent,requirements,proposal={}) {
  const form=requirements?.intent?.form||{};const list=document.createElement('dl');list.className='design-specs';list.style.cssText='display:grid;grid-template-columns:minmax(120px,1fr) minmax(0,2fr);gap:10px 20px;margin:20px 0;overflow-wrap:anywhere';
  function line(label,value){if(value==null||value==='')return;const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=label;dt.style.color='var(--muted)';dd.textContent=value;dd.style.margin='0';list.append(dt,dd);}
  for(const [key,value] of Object.entries(form)){
    if(key==='material'||key==='gemstone')continue;
    const label=labels[key]||(key.endsWith('-description')?'Mô tả thêm':null);if(!label)continue;
    const display=key==='category'?({'1':'Nhẫn','2':'Dây chuyền','3':'Bông tai','4':'Lắc tay'}[value]):key==='budget'?Number(value).toLocaleString('vi-VN')+' VNĐ':values[value]||value;line(label,display);
  }
  for(const [key,label] of [['material','Chất liệu'],['gemstone','Đá']]){const value=proposal[key];line(label,typeof value==='string'?value:value?.name||value?.label);}
  parent.append(list);
}
export function mountOrderDesign(parent,order){
  const d=order.custom_design;if(!d)return;const section=document.createElement('section');section.className='panel design-information';
  const title=document.createElement('h3');title.textContent=d.name||'Thiết kế riêng đã đặt';section.append(title);
  for(const value of [d.progress_label,d.description,d.visual_style])if(value){const p=document.createElement('p');p.textContent=value;section.append(p);}
  const img=document.createElement('img');img.src=window.LUMIERE_API.base+d.image_url;img.alt=`Ảnh thiết kế đã chọn · phiên bản ${d.image_version}`;img.style.cssText='width:min(100%,360px);height:auto;border-radius:12px';section.append(img);
  brief(section,d.requirements,d);
  const quote=document.createElement('p');quote.textContent=`Báo giá đã chấp nhận: ${Number(d.official_quote.amount_vnd).toLocaleString('vi-VN')} VNĐ · Ghi chú: ${d.official_quote.note||'Không có'}`;section.append(quote);
  if(d.customer_response){const p=document.createElement('p');p.textContent='Khách hàng đã chấp nhận báo giá ngày '+new Date(d.customer_response.responded_at).toLocaleString('vi-VN');section.append(p);}
  parent.append(section);
}
