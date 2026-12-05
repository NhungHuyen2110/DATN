"use strict";
(function () {
  const id = new URLSearchParams(location.search).get("id");
  const get = (name) => document.getElementById("payment-" + name);
  // An explicit local preview never reads an order, generates a bank QR, or
  // calls a payment endpoint. Normal payment URLs retain the verified handler.
  if (new URLSearchParams(location.search).get("preview") === "local") {
    const panel = get("panel");
    if (!["127.0.0.1", "localhost"].includes(location.hostname)) {
      panel.textContent = "Bản xem trước chỉ dùng trên website local.";
      panel.setAttribute("aria-busy", "false");
      return;
    }
    panel.replaceChildren();panel.dataset.state = "local-preview";panel.setAttribute("aria-busy", "false");
    const heading = document.createElement("h2");heading.textContent = "Trải nghiệm VietQR/SePay — mô phỏng";
    const notice = document.createElement("p");notice.textContent = "Không chuyển tiền ở màn hình này. Bản xem trước không tạo đơn, không có mã QR nhận tiền và không ghi nhận thanh toán cho bất kỳ đơn hàng nào.";
    const status = document.createElement("p");status.id = "local-payment-preview-status";status.setAttribute("role", "status");
    const description = document.createElement("p");
    const states = [
      ["Chờ thanh toán", "Một phiên thật hiển thị số tiền và nội dung được tính từ đơn hàng. Chỉ chuyển tiền khi đã xác nhận đúng đơn và người nhận."],
      ["Đã nhận tiền — mô phỏng", "Với giao dịch thật, chỉ webhook ngân hàng đã xác thực và đối soát khớp mới ghi nhận đã thanh toán. Màn hình này không thực hiện việc đó."],
      ["Hết hạn — mô phỏng", "Không chuyển tiền theo phiên đã hết hạn. Nếu đã chuyển, liên hệ cửa hàng để đối soát; không chuyển thêm."],
      ["Cần đối soát — mô phỏng", "Sai số tiền hoặc nội dung cần nhân viên kiểm tra. Không tự đánh dấu đã thanh toán và không tự thử chuyển tiền lại."],
    ];
    const actions = document.createElement("div");actions.className = "payment-actions";
    states.forEach(([label, message], index) => {
      const button = document.createElement("button");button.type = "button";button.className = "button button-outline";button.textContent = label;
      button.onclick = () => {status.textContent = label;description.textContent = message;};
      actions.append(button);if (!index)button.onclick();
    });
    const back = document.createElement("a");back.href = "cart.html";back.className = "button button-dark";back.textContent = "Về giỏ hàng";
    panel.append(heading,notice,status,description,actions,back);
    return;
  }
  const path = `/orders/${encodeURIComponent(id)}/payments/sepay`;
  const messages = {
    pending: "Đang chờ thanh toán",
    succeeded: "Thanh toán thành công. Cảm ơn bạn!",
    expired: "Phiên thanh toán đã hết hạn. Nếu đã chuyển tiền, hãy liên hệ nhân viên để đối soát.",
    cancelled: "Đã hủy phiên thanh toán. Đơn hàng vẫn được giữ để bạn xem lại hoặc thanh toán lại.",
    review: "Giao dịch cần đối soát. Vui lòng liên hệ nhân viên và không chuyển thêm tiền.",
  };
  const titles = {
    pending: "Đang chờ thanh toán", succeeded: "Thanh toán thành công!",
    expired: "Phiên thanh toán đã hết hạn", cancelled: "Đã hủy phiên thanh toán",
    review: "Giao dịch cần đối soát",
  };
  const icons = { succeeded: "✓", expired: "◷", cancelled: "×", review: "!" };
  function showInitialError() {
    if (current) return;
    get("panel").dataset.state = "error";
    get("panel").setAttribute("aria-busy", "false");
    get("state").textContent = "Chưa tải được thanh toán";
    get("icon").textContent = "!";
    get("title").textContent = "Không thể tải thông tin thanh toán";
    get("message").textContent = "Vui lòng kiểm tra mã đơn hàng hoặc thử tải lại trang.";
  }
  let current, poll, countdown, stopped = false, offset = 0, revision = 0;
  function clearTimers() { clearTimeout(poll); clearInterval(countdown); }
  function tick() {
    if (!current || current.state !== "pending") return;
    const remaining = Math.max(0, Math.ceil((Date.parse(current.transaction.expires_at) - Date.now() - offset) / 1000));
    get("countdown").textContent = `${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, "0")}`;
    // Only the server can conclude the session; hide the QR at the local deadline.
    if (remaining === 0) get("qr").hidden = true;
  }
  function render(data) {
    current = data;
    offset = Date.parse(data.server_time) - Date.now();
    get("panel").setAttribute("aria-busy", "false");
    get("details").hidden = false;
    get("panel").dataset.state = data.state;
    get("state").textContent = titles[data.state] || "Không xác định được trạng thái";
    const pending = data.state === "pending";
    get("summary").hidden = pending;
    get("transfer").hidden = !pending;
    get("notice").hidden = !pending;
    get("receipt").hidden = pending;
    get("contact").hidden = !["expired", "review"].includes(data.state);
    get("icon").textContent = icons[data.state] || "!";
    get("title").textContent = titles[data.state] || "Không xác định được trạng thái";
    get("message").textContent = data.state === "expired"
      ? messages.expired + " Vui lòng không chuyển thêm tiền."
      : messages[data.state] || "Vui lòng liên hệ nhân viên để kiểm tra.";
    get("result-status").textContent = data.state === "succeeded" ? "Đã thanh toán" : titles[data.state] || "Chưa xác định";
    get("total-label").textContent = data.state === "succeeded" ? "Số tiền đã thanh toán" : "Số tiền thanh toán";
    get("total").textContent = Number(data.transaction.amount_vnd).toLocaleString("vi-VN") + " ₫";
    get("order-link").hidden = false;
    get("order").textContent = data.order_code;
    get("bank").textContent = data.bank;
    get("holder").textContent = data.account_name;
    get("account").textContent = data.account_number;
    get("amount").textContent = Number(data.transaction.amount_vnd).toLocaleString("vi-VN") + " ₫";
    get("content").textContent = data.transfer_content;
    get("order-link").href = "order-detail.html?id=" + encodeURIComponent(data.order_id);
    get("qr").hidden = !data.qr_url;
    if (data.qr_url && get("qr").getAttribute("src") !== data.qr_url) get("qr").src = data.qr_url;
    get("cancel").hidden = data.state !== "pending";
    get("retry").hidden = !data.can_retry || !["expired", "cancelled"].includes(data.state);
    clearTimers();
    if (data.state === "pending" && !stopped) {
      tick();
      countdown = setInterval(tick, 1000);
      poll = setTimeout(refresh, 3000);
    } else get("countdown").textContent = "—";
  }
  async function refresh() {
    const requestedRevision = revision;
    try {
      const data = await LUMIERE_API.request(path);
      if (stopped || requestedRevision !== revision) return;
      get("error").textContent = "";
      render(data);
    } catch (error) {
      if (stopped || requestedRevision !== revision) return;
      get("error").textContent = error.message;
      showInitialError();
      poll = setTimeout(refresh, 3000);
    }
  }
  for (const action of ["cancel", "retry"]) get(action).onclick = async () => {
    revision++;
    clearTimers();
    get(action).disabled = true;
    try {
      const data = await LUMIERE_API.request(path + "/" + action, { method: "POST" });
      if (!stopped) render(data);
    } catch (error) {
      get("error").textContent = error.message;
      if (!stopped) poll = setTimeout(refresh, 3000);
    } finally { get(action).disabled = false; }
  };
  document.querySelectorAll("[data-copy]").forEach(button => button.onclick = async () => {
    if (!current) return;
    get("copy-feedback").textContent = "";
    try {
      await navigator.clipboard.writeText(button.dataset.copy === "amount"
        ? String(Math.trunc(Number(current.transaction.amount_vnd))) : current[button.dataset.copy]);
      get("copy-feedback").textContent = "Đã sao chép.";
    } catch { get("error").textContent = "Không thể sao chép tự động. Vui lòng sao chép thủ công."; }
  });
  get("qr").onerror = () => { get("error").textContent = "Không tải được QR. Bạn có thể chuyển khoản bằng thông tin bên dưới."; };
  window.addEventListener("pagehide", () => { stopped = true; revision++; clearTimers(); });
  window.addEventListener("pageshow", (event) => { if (event.persisted) { stopped = false; refresh(); } });
  if (/^[1-9][0-9]*$/.test(id || "")) refresh();
  else {
    showInitialError();
    get("state").textContent = "Mã đơn hàng không hợp lệ.";
    get("error").textContent = "Mã đơn hàng không hợp lệ. Vui lòng mở thanh toán từ chi tiết đơn hàng của bạn.";
  }
})();
