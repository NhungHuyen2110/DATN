// Frontend-only demonstration. No AI, approval, pricing, order or database API.
export const STATES = {draft: "Bản nháp", pending: "Chờ duyệt", approved: "Đã duyệt", revision: "Cần chỉnh sửa", rejected: "Từ chối"};
export const CATEGORIES = {1: "Nhẫn", 2: "Dây chuyền", 3: "Bông tai", 4: "Lắc tay"};
const IMAGES = {1: "atelier-inspiration.jpg", 2: "products/SP000011.webp", 3: "products/SP000003.webp", 4: "products/SP000006.webp"};
const RANGES = {1: [4800000, 6200000], 2: [3800000, 5400000], 3: [2800000, 4200000], 4: [3200000, 4600000]};
export const escape = value => String(value ?? "").replace(/[&<>"']/g, char => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[char]));
export const imageFor = category => new URL("../images/" + (IMAGES[category] || IMAGES[1]), import.meta.url).href;
const money = value => new Intl.NumberFormat("vi-VN").format(value);
export const priceFor = category => (RANGES[category] || RANGES[1]).map(money).join(" – ") + " VNĐ";
const key = customerId => "lumiere_design_demo:v1:" + customerId;
function epoch() { return localStorage.getItem("lumiere_checkout_epoch"); }
function seeds() {
  return Object.keys(STATES).map((status, index) => {
    const category = String([1, 2, 3, 4, 1][index]);
    return {id: "demo-" + (index + 1), code: "DEMO-00" + (index + 1), status, category,
      name: ["Dấu yêu", "Ánh trăng", "Cánh hoa", "Giao mùa", "Giao ước"][index],
      description: "Ý tưởng trang sức mang đường nét thanh lịch, lưu giữ một dấu ấn riêng. Nội dung và ảnh chỉ dùng minh họa giao diện.",
      brief: {category}, rows: [["Loại trang sức", CATEGORIES[category]], ["Phong cách", "Thanh lịch"]],
      reference: null, createdAt: Date.now(), version: 1};
  });
}
function validDesign(item) {
  return item && typeof item.id === "string" && /^[a-zA-Z0-9-]{1,60}$/.test(item.id) &&
    typeof item.code === "string" && item.code.length <= 80 && Object.hasOwn(STATES, item.status) &&
    Object.hasOwn(CATEGORIES, item.category) && typeof item.name === "string" && item.name.length <= 120 &&
    typeof item.description === "string" && item.description.length <= 2000 &&
    item.brief && item.brief.category === item.category && Object.keys(item.brief).length <= 60 &&
    Object.values(item.brief).every(v => typeof v === "string" && v.length <= 2000) &&
    Array.isArray(item.rows) && item.rows.length <= 60 && item.rows.every(row =>
      Array.isArray(row) && row.length === 2 && row.every(v => typeof v === "string" && v.length <= 2000)) &&
    (!item.reference || (typeof item.reference.name === "string" && item.reference.name.length <= 1000));
}
export function readDesigns(customerId) {
  const raw = sessionStorage.getItem(key(customerId));
  if (!raw) return seeds();
  const data = JSON.parse(raw);
  if (data.epoch !== epoch()) return seeds();
  if (!Array.isArray(data.items) || data.items.length > 50 || !data.items.every(validDesign))
    throw Error("Dữ liệu minh họa trong phiên không hợp lệ. Vui lòng mở lại bằng một phiên trình duyệt mới.");
  return data.items;
}
export function saveDesign(customerId, design) {
  if (!validDesign(design)) throw Error("Thiết kế minh họa chưa hợp lệ.");
  const items = readDesigns(customerId), index = items.findIndex(item => item.id === design.id);
  if (index >= 0) items[index] = design;
  else {
    if (items.length >= 50) throw Error("Phiên demo đã đủ 50 thiết kế. Vui lòng dùng một phiên trình duyệt mới.");
    items.unshift(design);
  }
  sessionStorage.setItem(key(customerId), JSON.stringify({epoch: epoch(), items}));
}
export function restoreBrief(form, brief) {
  const category = form.querySelector(`input[name="category"][value="${brief.category}"]`);
  if (!category) return;
  category.checked = true; category.dispatchEvent(new Event("change", {bubbles: true}));
  for (const input of form.querySelectorAll("input[name], select[name], textarea[name]")) {
    if (input.name === "category" || input.disabled || input.readOnly) continue;
    const value = brief[input.name] || "";
    input.value = input.tagName === "SELECT" && ![...input.options].some(option => option.value === value) ? "" : value;
    input.dispatchEvent(new Event(input.tagName === "SELECT" ? "change" : "input", {bubbles: true}));
  }
  form.elements.namedItem("budget").dispatchEvent(new Event("blur"));
}
export function briefFrom(form) {
  return Object.fromEntries([...form.elements].filter(input => input.name && !input.disabled &&
    !input.readOnly && (input.type !== "radio" || input.checked)).map(input => [input.name, input.value]));
}
export function letteringMarkup(brief) {
  if (!brief["lettering-text"]) return "";
  const font = ["handwritten", "classic"].includes(brief["lettering-font"]) ? brief["lettering-font"] : "modern";
  return `<div class="design-lettering atelier-lettering" data-font="${font}"><span class="design-caption">PREVIEW CHỮ · MINH HỌA</span>
    <svg viewBox="0 0 360 100" role="img" aria-label="${escape("Minh họa chữ: " + brief["lettering-text"])}"><text x="180" y="64" text-anchor="middle" font-size="32" ${brief["lettering-text"].length > 14 ? 'textLength="300" lengthAdjust="spacingAndGlyphs"' : ""}>${escape(brief["lettering-text"])}${brief["lettering-heart"] === "yes" ? " ♡" : ""}</text></svg>
    <p>Hình minh họa kiểu chữ, chưa phải bản vẽ chế tác.</p></div>`;
}
export function designMarkup(design) {
  const reference = design.reference;
  let referenceImage = "";
  if (reference?.image) {
    try {
      const url = new URL(reference.image, location.href);
      const api = new URL(window.LUMIERE_API?.base || location.origin, location.href);
      if (["http:", "https:"].includes(url.protocol) && [location.origin, api.origin].includes(url.origin)) referenceImage = url.href;
    } catch { /* Invalid stored photo URLs use a category illustration. */ }
  }
  return `<div class="design-concept">
    <div class="design-visual"><figure class="design-photo"><img src="${imageFor(design.category)}" alt="Ảnh minh họa ${escape(CATEGORIES[design.category])}, không phải mẫu AI tạo" width="900" height="900"><figcaption>ẢNH MINH HỌA · KHÔNG PHẢI MẪU AI TẠO</figcaption></figure>${letteringMarkup(design.brief)}
      ${reference ? `<div class="design-reference"><img src="${escape(referenceImage || imageFor(String(reference.categoryId || design.category)))}" alt="${escape(referenceImage ? reference.name : "Ảnh minh họa loại trang sức của mẫu tham khảo")}" width="72" height="72"><div><span class="design-caption">MẪU THAM KHẢO</span><p>${escape(reference.name)}</p><small>${referenceImage ? "Ảnh mẫu tham khảo từ catalog." : "Ảnh minh họa theo loại trang sức."}</small></div></div>` : ""}</div>
    <div class="design-information"><div class="eyebrow">LUMIÈRE · DESIGN ATELIER</div><h3>${escape(design.name)}</h3><p class="design-description">${escape(design.description)}</p>
      <div class="design-price"><span>Giá dự kiến · Minh họa</span><strong>${priceFor(design.category)}</strong><small>Khoảng giá demo theo loại trang sức, chưa phải báo giá chế tác từ brief.</small></div>
      <h4>Thông số từ brief</h4><dl class="design-specs">${design.rows.map(([label, value]) => `<div><dt>${escape(label)}</dt><dd>${escape(value)}</dd></div>`).join("")}</dl>
    </div></div>`;
}
