
(function () {
  "use strict";

  if (document.body.dataset.page !== "forgot-password") {
    return;
  }

  function initializeForgotPassword() {
    const button = document.querySelector("#forgot-demo");
    const emailInput = document.querySelector("#email");

    if (!button || !emailInput) {
      return;
    }

    // Không gắn sự kiện nhiều lần.
    if (button.dataset.resetReady === "true") {
      return;
    }

    button.dataset.resetReady = "true";

    // Thay sự kiện demo cũ trong site.js.
    button.onclick = null;

    button.textContent = "GỬI YÊU CẦU KHÔI PHỤC";
    button.disabled = false;

    // Hướng dẫn nhập email; kết quả yêu cầu được lấy từ Backend.
    const note = document.querySelector(
      ".auth-form .demo-note"
    );

    if (note) {
      note.textContent =
        "Nhập email đã đăng ký để nhận hướng dẫn đặt lại mật khẩu. " +
        "Liên kết có hiệu lực trong 15 phút và chỉ sử dụng một lần.";
    }

    const feedback = document.createElement("p");
    feedback.id = "forgot-password-result";
    feedback.setAttribute("role", "status");
    feedback.setAttribute("aria-live", "polite");

    button.insertAdjacentElement("afterend", feedback);

    button.addEventListener("click", async function () {
      const email = emailInput.value.trim();

      if (!emailInput.checkValidity()) {
        emailInput.reportValidity();
        return;
      }

      button.disabled = true;
      button.textContent = "ĐANG XỬ LÝ...";
      feedback.textContent = "";

      try {
        const response = await fetch(
          window.LUMIERE_API.base + "/auth/forgot-password",
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json"
            },
            credentials: "same-origin",
            body: JSON.stringify({ email })
          }
        );

        if (!response.ok) {
          throw new Error(
            "Không thể xử lý yêu cầu lúc này."
          );
        }

        const result = await response.json();
        feedback.textContent = result.message;

        feedback.style.color = "#437447";

      } catch (error) {
        feedback.textContent = error.message;
        feedback.style.color = "#b42318";

      } finally {
        button.disabled = false;
        button.textContent =
          "GỬI YÊU CẦU KHÔI PHỤC";
      }
    });

    console.log(
      "[LUMIERE] Forgot password initialized"
    );
  }

  // Theo dõi vì site.js render nội dung bất đồng bộ.
  function watchPage() {
    const mount = document.querySelector("#page-content");

    if (!mount) {
      return;
    }

    initializeForgotPassword();

    const observer = new MutationObserver(function () {
      initializeForgotPassword();
    });

    observer.observe(mount, {
      childList: true,
      subtree: true
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener(
      "DOMContentLoaded",
      watchPage
    );
  } else {
    watchPage();
  }
})();
