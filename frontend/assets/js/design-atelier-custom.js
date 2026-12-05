// Frontend design wishes, not manufacturing specifications or catalog facts.
const PREFIX = "atelier-";
const options = values => values.map(value => Array.isArray(value) ? value : [value, value]);
function select(name, label, values, extra = "") {
  return `<div class="field" ${extra}><label for="${PREFIX + name}">${label}</label><select id="${PREFIX + name}" name="${name}"><option value="">Chọn tùy ý</option>${options(values).map(([value, text]) => `<option value="${value}">${text}</option>`).join("")}</select></div>`;
}
function dimension(name, label, values, unit, min, max, step, extra = "") {
  return select(name, label, [...values.map(value => [String(value), `${value} ${unit}`]), ["custom", "Tùy chỉnh…"]], extra) +
    `<div class="field" data-custom-for="${name}" hidden><label for="${PREFIX + name}-custom">${label} tùy chỉnh (${unit})</label><input id="${PREFIX + name}-custom" name="${name}-custom" type="number" inputmode="decimal" min="${min}" max="${max}" step="${step}" data-required="true" data-unit="${unit}" aria-describedby="${PREFIX + name}-hint"><small id="${PREFIX + name}-hint">Từ ${min} đến ${max} ${unit}; bước ${step}. Khoảng nhập brief, chưa xác nhận chế tác.</small></div>`;
}
function text(name, label, max, extra = "", kind = "text") {
  return `<div class="field" ${extra}><label for="${PREFIX + name}">${label}</label><input id="${PREFIX + name}" name="${name}" type="text" maxlength="${max}" data-required="true" data-kind="${kind}" autocomplete="off"><small>Tối đa ${max} ký tự.</small></div>`;
}
const MOTIFS = [
  ["heart", "Trái tim"], ["flower", "Hoa"], ["butterfly", "Cánh bướm"],
  ["infinity", "Vô cực"], ["star", "Ngôi sao"], ["moon", "Mặt trăng"],
  ["teardrop", "Giọt nước"], ["clover", "Cỏ bốn lá"], ["leaf", "Chiếc lá"],
  ["geometric", "Hình học"], ["zodiac", "Cung hoàng đạo"],
  ["letter", "Chữ cái"], ["name", "Tên riêng"], ["other", "Hình dáng khác"]
];
const ZODIAC = ["Bạch Dương", "Kim Ngưu", "Song Tử", "Cự Giải", "Sư Tử", "Xử Nữ",
  "Thiên Bình", "Bọ Cạp", "Nhân Mã", "Ma Kết", "Bảo Bình", "Song Ngư"];
function other(name, label) {
  return text(name + "-description", label, 500, `data-other-for="${name}" hidden`);
}
const RING = () =>
  select("ring-mode", "Nhẫn đơn / cặp", [["single", "Nhẫn đơn"], ["pair", "Nhẫn cặp"]]) +
  dimension("ring-size-1", "Ni nhẫn 1", [10, 12, 14, 16, 18, 20, 22], "ni", 1, 40, 0.5) +
  dimension("ring-size-2", "Ni nhẫn 2", [10, 12, 14, 16, 18, 20, 22], "ni", 1, 40, 0.5, 'data-pair-only hidden') +
  select("ring-shape", "Kiểu dáng nhẫn", ["Trơn", "Solitaire", "Halo", "Đính đá quanh thân", "Xoắn", "Hoa", "Trái tim", "Vô cực", "Hình học", ["Khác", "Kiểu dáng khác"]]) +
  other("ring-shape", "Mô tả kiểu dáng nhẫn khác") +
  select("ring-stone-shape", "Hình dáng đá", ["Tròn", "Oval", "Trái tim", "Vuông", "Giọt nước", "Chữ nhật", "Marquise", "Không đá"]) +
  dimension("ring-width", "Độ rộng thân", [1.5, 2, 3, 4, 5, 6], "mm", 0.5, 30, 0.1) +
  select("ring-engrave", "Khắc chữ", [["no", "Không khắc"], ["yes", "Có khắc chữ"]]) +
  text("ring-engraving-1", "Nội dung khắc nhẫn 1", 40, 'data-engraving="first" hidden') +
  text("ring-engraving-2", "Nội dung khắc nhẫn 2", 40, 'data-engraving="second" hidden');
const NECKLACE = () =>
  dimension("necklace-length", "Chiều dài dây", [40, 45, 50, 55, 60], "cm", 10, 150, 0.5) +
  select("necklace-chain", "Kiểu dây", ["Dây mảnh", "Mắt xích", "Dây bi", "Dây hộp", "Dây xoắn", "Khác"]) +
  other("necklace-chain", "Mô tả kiểu dây khác") +
  select("pendant", "Mặt dây", [...MOTIFS, ["none", "Không mặt dây"]]) +
  other("pendant", "Mô tả hình dáng mặt dây khác") +
  select("necklace-stones", "Bố trí đá", [["Một viên chủ", "Một viên đá chủ"], ["Viền mặt dây", "Đính đá viền mặt dây"], ["Rải dọc dây", "Rải đá dọc dây"], ["Cụm đá", "Đính nhiều viên đá"], "Không đính đá"]) + lettering(false);
const BRACELET = () =>
  dimension("wrist-size", "Chu vi cổ tay", [14, 15, 16, 17, 18, 19, 20, 21], "cm", 5, 50, 0.5) +
  select("bracelet-style", "Kiểu lắc", ["Mắt xích", "Dây mảnh", "Chuỗi hạt", "Dây rút", "Khác"]) +
  other("bracelet-style", "Mô tả kiểu lắc khác") +
  select("charm", "Charm", [...MOTIFS, ["none", "Không charm"]]) +
  other("charm", "Mô tả hình dáng charm khác") +
  `<div class="field" data-charm-count hidden><label for="atelier-charm-count">Số lượng charm</label><input id="atelier-charm-count" name="charm-count" type="number" min="1" max="20" step="1" inputmode="numeric" placeholder="Chọn tùy ý"><small>Từ 1 đến 20 charm.</small></div>` + lettering();
const EARRING = () =>
  select("earring-type", "Dạng bông tai", ["Nụ", "Khoen", "Dài"]) +
  select("earring-shape", "Hình dáng bông tai", ["Tròn", "Oval", "Trái tim", "Hoa", "Giọt nước", "Hình học", "Mặt trăng", "Cánh bướm", "Chiếc lá", "Cỏ bốn lá", ["Khác", "Hình dáng khác"]]) +
  other("earring-shape", "Mô tả hình dáng bông tai khác") +
  select("earring-size", "Kích thước bông tai", ["Nhỏ", "Vừa", "Lớn"]) +
  select("earring-lock", "Kiểu khóa", ["Chốt đẩy", "Chốt vặn", "Khóa bật", "Móc", "Kẹp"]) +
  select("earring-symmetry", "Cách phối bông tai", [["symmetric", "Đối xứng"], ["asymmetric", "Bất đối xứng"]]) +
  text("earring-left-design", "Thiết kế bông tai bên trái", 500, 'data-asymmetric hidden') +
  text("earring-right-design", "Thiết kế bông tai bên phải", 500, 'data-asymmetric hidden');
function lettering(allowHeart = true) {
  return `<div class="atelier-custom-wide" data-lettering="${allowHeart ? "charm" : "pendant"}" hidden><div class="atelier-fields">` +
    text("lettering-text", "Nội dung chữ", 30, 'data-personal-text', "name") +
    select("lettering-font", "Kiểu chữ", [["handwritten", "Viết tay"], ["modern", "Hiện đại"], ["classic", "Cổ điển"]]) +
    (allowHeart ? select("lettering-heart", "Thêm trái tim", [["no", "Không thêm"], ["yes", "Có thêm trái tim"]]) : "") +
    `</div><div class="atelier-lettering" data-font="modern"><svg viewBox="0 0 360 110" role="img" aria-label="Minh họa chữ"><text x="180" y="68" text-anchor="middle" font-size="42"></text>${allowHeart ? '<path d="M12 22 2 12C-5 4 6-3 12 4 18-3 29 4 22 12Z" hidden/>' : ""}</svg><p>Minh họa kiểu chữ bằng SVG, không phải bản vẽ chế tác.</p></div></div>`;
}
const BUILDERS = {1: RING, 2: NECKLACE, 4: BRACELET, 3: EARRING};

export function mountCustomization(form) {
  const mount = form.querySelector("#atelier-custom-fields");
  for (const [name, label] of [["occasion", "Mô tả dịp sử dụng khác"], ["theme", "Mô tả chủ đề khác"]]) {
    form.elements.namedItem(name).closest(".field").insertAdjacentHTML("afterend", other(name, label));
  }
  const controls = () => form.querySelectorAll("#atelier-custom-fields input, #atelier-custom-fields select, [data-other-for] input, [data-other-select]");
  const value = name => form.elements.namedItem(name)?.value || "";
  function inlineOthers() {
    for (const group of form.querySelectorAll("[data-other-for]:not([data-inline-ready])")) {
      const select = form.elements.namedItem(group.dataset.otherFor), input = group.querySelector("input");
      const field = select.closest(".field"), slot = document.createElement("div");
      slot.className = "atelier-choice-slot";
      select.dataset.otherSelect = "true";
      input.setAttribute("aria-label", group.querySelector("label").textContent);
      input.placeholder = "Nhập mô tả…"; input.title = "Tối đa 500 ký tự.";
      group.querySelector("label").remove(); group.querySelector("small").hidden = true;
      group.className = "atelier-other-entry"; group.dataset.inlineReady = "true";
      select.before(slot); slot.append(select, group);
      const close = document.createElement("button");
      close.type = "button"; close.className = "atelier-other-close"; close.textContent = "×";
      close.setAttribute("aria-label", "Quay lại lựa chọn " + field.querySelector("label").textContent);
      close.addEventListener("click", () => {
        select.value = ""; select.dispatchEvent(new Event("change", {bubbles: true})); select.focus({preventScroll: true});
      });
      group.append(close);
    }
  }
  function clear(group) {
    for (const input of group.querySelectorAll("input, select")) {
      input.value = ""; input.setCustomValidity(""); input.removeAttribute("aria-invalid");
    }
    group.querySelectorAll(".atelier-field-error").forEach(error => { error.hidden = true; error.textContent = ""; });
  }
  function show(group, visible) {
    if (!group) return;
    if (!visible) clear(group);
    group.hidden = !visible;
  }
  function dependencies(changed) {
    const plainRing = value("ring-shape") === "Trơn";
    const noPendantStones = ["letter", "name", "none"].includes(value("pendant"));
    const noCharmStones = ["letter", "name"].includes(value("charm"));
    const gemstone = form.elements.namedItem("gemstone");
    const noStones = plainRing || noPendantStones || noCharmStones ||
      value("necklace-stones") === "Không đính đá" || value("ring-stone-shape") === "Không đá";
    show(gemstone.closest(".field"), !noStones);
    gemstone.disabled = noStones;
    const stoneShape = form.elements.namedItem("ring-stone-shape");
    if (stoneShape) show(stoneShape.closest(".field"), !plainRing);
    const stoneLayout = form.elements.namedItem("necklace-stones");
    if (stoneLayout) show(stoneLayout.closest(".field"), !noPendantStones);
    const pair = value("ring-mode") === "pair";
    mount.querySelectorAll("[data-pair-only]").forEach(group => show(group, pair));
    mount.querySelectorAll("[data-engraving]").forEach(group => show(group,
      value("ring-engrave") === "yes" && (group.dataset.engraving === "first" || pair)));
    const decoration = value("pendant") || value("charm");
    const stones = form.elements.namedItem("necklace-stones");
    if (stones) {
      const rim = [...stones.options].find(option => option.value === "Viền mặt dây");
      rim.disabled = value("pendant") === "none";
      if (rim.disabled && stones.value === rim.value) stones.value = "";
    }
    const personal = ["letter", "name"].includes(decoration);
    const group = mount.querySelector("[data-lettering]");
    if (group && ["pendant", "charm"].includes(changed)) clear(group);
    show(group, personal);
    if (personal) {
      const input = form.elements.namedItem("lettering-text");
      input.dataset.kind = decoration;
      input.maxLength = decoration === "letter" ? 2 : 30;
      input.labels[0].textContent = decoration === "letter" ? "Chữ cái mong muốn" : "Tên riêng mong muốn";
      input.nextElementSibling.textContent = decoration === "letter" ? "Một chữ cái, hỗ trợ tiếng Việt." : "Tối đa 30 ký tự.";
    }
    show(mount.querySelector("[data-charm-count]"), Boolean(value("charm")) && value("charm") !== "none");
    show(mount.querySelector("[data-zodiac]"), decoration === "zodiac" || value("theme") === "zodiac");
    form.querySelectorAll("[data-other-for]").forEach(group => {
      const select = form.elements.namedItem(group.dataset.otherFor);
      const active = ["other", "Khác"].includes(select.value);
      show(group, active); select.hidden = active;
      select.closest(".field").querySelector("label").htmlFor = active ? group.querySelector("input").id : select.id;
    });
    mount.querySelectorAll("[data-asymmetric]").forEach(group =>
      show(group, value("earring-symmetry") === "asymmetric"));
    for (const group of mount.querySelectorAll("[data-custom-for]")) {
      const select = form.elements.namedItem(group.dataset.customFor);
      show(group, select.value === "custom" && !select.closest("[hidden]"));
    }
    for (const input of controls()) {
      input.disabled = Boolean(input.dataset.otherSelect ? input.closest(".field").closest("[hidden]") : input.closest("[hidden]"));
      input.required = !input.disabled && input.dataset.required === "true";
    }
  }
  function validate() {
    for (const input of controls()) {
      input.setCustomValidity("");
      if (input.disabled) continue;
      const normalized = input.value.trim().normalize("NFC");
      if (input.required && !normalized) input.setCustomValidity("Vui lòng nhập nội dung cho lựa chọn này.");
      else if (input.dataset.kind === "letter" && !/^\p{L}$/u.test(normalized)) input.setCustomValidity("Vui lòng nhập đúng một chữ cái.");
      else if (input.dataset.kind === "name" && !/^[\p{L}\p{M}\p{N}\s.'’\-]+$/u.test(normalized)) input.setCustomValidity("Tên chỉ gồm chữ, số, khoảng trắng, dấu chấm, gạch nối hoặc dấu nháy.");
      else if (input.dataset.kind && /[\u0000-\u001f\u007f]/u.test(input.value)) input.setCustomValidity("Nội dung có ký tự không hợp lệ.");
      const invalid = !input.validity.valid;
      input.setAttribute("aria-invalid", String(invalid));
      const id = input.id + "-error";
      let error = form.querySelector("#" + id);
      if (!error) {
        error = document.createElement("small"); error.id = id; error.className = "atelier-field-error";
        input.parentElement.append(error);
        input.setAttribute("aria-describedby", [input.getAttribute("aria-describedby"), id].filter(Boolean).join(" "));
      }
      error.hidden = !invalid;
      error.textContent = invalid ? input.validationMessage : "";
    }
  }
  function preview() {
    const group = mount.querySelector("[data-lettering]");
    if (!group) return;
    const text = group.querySelector("svg text"), heart = group.querySelector("svg path");
    if (group.hidden) {
      text.textContent = "";
      if (heart) { heart.setAttribute("hidden", ""); heart.setAttribute("display", "none"); }
      group.querySelector("svg").removeAttribute("aria-label"); return;
    }
    const content = value("lettering-text").trim().normalize("NFC");
    const withHeart = Boolean(heart) && value("lettering-heart") === "yes";
    const drawing = group.querySelector(".atelier-lettering");
    drawing.dataset.font = value("lettering-font") || "modern";
    text.textContent = content || "Chữ của bạn";
    text.setAttribute("font-size", "42");
    const maxWidth = withHeart ? 260 : 310;
    const length = text.getComputedTextLength();
    if (length > maxWidth) text.setAttribute("font-size", String(42 * maxWidth / length));
    text.setAttribute("x", withHeart ? "164" : "180");
    if (heart) {
      heart.toggleAttribute("hidden", !withHeart);
      heart.setAttribute("display", withHeart ? "inline" : "none");
      heart.setAttribute("transform", `translate(${164 + text.getComputedTextLength() / 2 + 8}, 45)`);
    }
    group.querySelector("svg").setAttribute("aria-label", `Minh họa chữ: ${content || "Chữ của bạn"}${withHeart ? ", thêm trái tim" : ""}`);
  }
  function summary() {
    const list = form.closest(".atelier-grid").querySelector("#atelier-summary-values");
    list.replaceChildren();
    let errors = 0;
    function row(label, content) {
      const wrapper = document.createElement("div"), dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = label; dd.textContent = content; wrapper.append(dt, dd); list.append(wrapper);
    }
    row("Loại trang sức", form.querySelector('input[name="category"]:checked + span')?.textContent || 'Chưa chọn');
    for (const input of form.elements) {
      if (!input.name || input.name === "category" || input.disabled || input.closest("[hidden]")) continue;
      if (!input.validity.valid) { errors++; continue; }
      if (!input.value.trim() || input.type === "reset") continue;
      let content = input.value.trim();
      if (input.tagName === "SELECT") {
        if (input.value === "custom") continue;
        content = input.selectedOptions[0].textContent;
      }
      if (input.name === "budget") {
        const digits = input.value.replace(/\s*(?:VNĐ|VND|₫|đ)$/iu, "").replaceAll(".", "").trim();
        content = new Intl.NumberFormat("vi-VN").format(BigInt(digits)) + " VNĐ";
      } else if (input.dataset.unit) content += " " + input.dataset.unit;
      const label = input.labels?.[0]?.textContent.replace(/\s*\(không bắt buộc\)/, "").trim();
      row(label || input.name, content);
    }
    form.closest(".atelier-grid").querySelector("#atelier-summary-status").textContent = errors
      ? `${errors} trường cần kiểm tra. Thông tin chưa hợp lệ chưa được đưa vào tóm tắt.`
      : "Brief thể hiện mong muốn thiết kế; sẽ được lưu riêng cho tài khoản của bạn.";
  }
  function refresh(changed) { dependencies(changed); validate(); preview(); summary(); }
  function build() {
    const builder = BUILDERS[value('category')];
    mount.innerHTML = builder ? builder() +
      select("zodiac-sign", "Cung hoàng đạo mong muốn", ZODIAC, 'data-zodiac hidden')
      : '';
    if (builder) form.elements.namedItem("zodiac-sign").dataset.required = "true";
    inlineOthers();
    refresh();
  }
  form.addEventListener("change", event => {
    if (event.target.name === "category") build(); else refresh(event.target.name);
    if (event.target.dataset.otherSelect && event.target.hidden)
      event.target.closest(".field").querySelector("[data-other-for] input").focus({preventScroll: true});
  });
  form.addEventListener("input", () => { validate(); preview(); summary(); });
  form.addEventListener("focusout", summary);
  form.addEventListener('atelier-summary-refresh', summary);
  // Native reset applies default values after its event; rebuild on the next task.
  form.addEventListener("reset", () => setTimeout(build, 0));
  document.fonts.ready.then(preview);
  build();
}
