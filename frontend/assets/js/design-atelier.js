import { mountCustomization } from "./design-atelier-custom.js?v=20261205p27autoflow";
import { mountResults } from "./design-atelier-results.js?v=20261205p27autoflow";
import { mountBriefBackend } from "./design-atelier-backend.js?v=20261205p27autoflow";

// UI preferences only; these vocabularies do not assert product attributes.
// Brief choices approved by the user; independent of catalog taxonomy.
// Style: shared/verified_attributes.py (ATTRIBUTE_NAMES).
// Material/Gemstone: read-only public catalog snapshot, 2026-12-01.
const OPTIONS = {
  occasion: {birthday: "Sinh nhật", wedding: "Đám cưới", proposal: "Cầu hôn", anniversary: "Kỷ niệm", valentine: "Valentine", graduation: "Tốt nghiệp", everyday: "Hằng ngày", other: "Khác"},
  audience: {male: "Nam", female: "Nữ"},
  theme: {love: "Tình yêu", nature: "Thiên nhiên", floral: "Hoa lá", ocean: "Biển cả", zodiac: "Cung hoàng đạo", family: "Gia đình", luck: "May mắn", other: "Khác"},
  season: {spring: "Xuân", summer: "Hạ", autumn: "Thu", winter: "Đông"},
  color: {white: "Trắng", gold: "Vàng", pink: "Hồng", red: "Đỏ", blue: "Xanh dương", green: "Xanh lá", purple: "Tím", black: "Đen"},
  style: {elegant: "Thanh lịch", minimalist: "Tối giản", refined: "Tinh tế"},
  material: {1: "Bạc 925", 2: "Vàng 10K", 3: "Vàng 14K", 4: "Vàng 18K", 5: "Vàng trắng 18K"},
  gemstone: {1: "Diamond", 2: "Ruby", 3: "Sapphire", 4: "Emerald", 5: "Moissanite", 6: "CZ"}
};
// Existing Phase 2.1 ring inspiration; other photos verified by product category/SKU.
const INSPIRATION = {
  1: {src: "../assets/images/atelier-inspiration.jpg", name: "Nhẫn", catalog: false},
  2: {src: "../assets/images/products/SP000011.webp", name: "Dây chuyền", catalog: true, position: "50% 65%"},
  4: {src: "../assets/images/products/SP000006.webp", name: "Lắc tay", catalog: true, fit: "contain", scale: 1.65},
  3: {src: "../assets/images/products/SP000003.webp", name: "Bông tai", catalog: true}
};

export async function mountAtelier(mount, context) {
  const form = mount.querySelector("#atelier-form");
  if (!form || form.dataset.ready) return;
  for (const [name, values] of Object.entries(OPTIONS)) {
    const select = form.elements.namedItem(name);
    for (const [value, label] of Object.entries(values)) select.add(new Option(label, value));
  }
  const image = mount.querySelector(".atelier-inspiration img");
  const eyebrow = mount.querySelector(".atelier-inspiration .eyebrow");
  const notes = form.elements.namedItem("notes");
  const budget = form.elements.namedItem("budget");
  const budgetError = form.querySelector("#atelier-budget-error");
  function updateInspiration() {
    const choice = INSPIRATION[form.elements.namedItem("category").value];
    image.closest('.atelier-image-frame').hidden = !choice;
    if (!choice) { image.removeAttribute('src'); image.alt = ''; eyebrow.textContent = 'CHỌN LOẠI TRANG SỨC ĐỂ BẮT ĐẦU'; return; }
    image.src = choice.src;
    image.alt = `Ảnh cảm hứng ${choice.name.toLocaleLowerCase("vi-VN")} ${choice.catalog ? "từ catalog" : "của"} LUMIÈRE.`;
    image.classList.toggle("atelier-catalog-image", choice.catalog);
    image.style.objectPosition = choice.position || "50% 50%";
    image.style.objectFit = choice.fit || "cover";
    image.style.setProperty("--atelier-image-scale", choice.scale || 1);
    eyebrow.textContent = `CẢM HỨNG KHỞI ĐẦU · ${choice.name.toLocaleUpperCase("vi-VN")}`;
  }
  function updateNotes() {
    form.querySelector("#atelier-notes-count").textContent = `${notes.value.length.toLocaleString("vi-VN")} / 2.000 ký tự`;
  }
  function validateBudget() {
    const digits = budgetDigits();
    const invalid = digits === null;
    budget.setCustomValidity(invalid ? "Ngân sách không hợp lệ." : "");
    budget.setAttribute("aria-invalid", String(invalid));
    budgetError.hidden = !invalid;
    budgetError.textContent = invalid ? "Vui lòng nhập số tiền nguyên, từ 0 VNĐ, hoặc để trống." : "";
    form.querySelector("#atelier-budget-hint").textContent = digits
      ? `${new Intl.NumberFormat("vi-VN").format(BigInt(digits))} VNĐ`
      : "Đơn vị VNĐ. Ví dụ: 5.000.000";
  }
  function budgetDigits() {
    const text = budget.value.trim();
    if (!text) return "";
    // Accept plain integers or Vietnamese thousands groups, optionally pasted with currency.
    const match = text.match(/^(\d+|\d{1,3}(?:\.\d{3})+)(?:\s*(?:VNĐ|VND|₫|đ))?$/iu);
    const digits = match ? match[1].replaceAll(".", "") : null;
    return digits !== null && BigInt(digits) <= 999999999999999n ? digits : null;
  }
  function formatBudget() {
    const digits = budgetDigits();
    if (digits !== null) budget.value = digits ? new Intl.NumberFormat("vi-VN").format(BigInt(digits)) : "";
    validateBudget();
  }
  form.addEventListener("change", event => {
    if (event.target.name === "category") updateInspiration();
  });
  notes.addEventListener("input", updateNotes);
  budget.addEventListener("input", event => {
    // Remove grouping only during digit edits/deletion, preserving the caret.
    // A pasted decimal, negative amount or arbitrary text must still fail validation.
    if ((event.inputType?.startsWith("delete") || (event.inputType === "insertText" && /^\d+$/.test(event.data || ""))) && /^[\d.]+$/.test(budget.value)) {
      const position = budget.value.slice(0, budget.selectionStart ?? 0).replaceAll(".", "").length;
      budget.value = budget.value.replaceAll(".", "");
      budget.setSelectionRange(position, position);
    }
    validateBudget();
  });
  budget.addEventListener("blur", formatBudget);
  form.addEventListener("reset", () => setTimeout(() => {
    updateInspiration(); updateNotes(); validateBudget();
  }, 0));
  const header = document.querySelector("#site-header");
  if (header) {
    const updateStickyTop = () => mount.style.setProperty("--atelier-sticky-top", `${Math.ceil(header.getBoundingClientRect().height) + 20}px`);
    new ResizeObserver(updateStickyTop).observe(header);
    updateStickyTop();
  }
  updateInspiration(); updateNotes(); validateBudget();
  mountCustomization(form);
  const results = mountResults(mount, context);
  await mountBriefBackend(form, results, context);
  form.dataset.ready = "true";
}
