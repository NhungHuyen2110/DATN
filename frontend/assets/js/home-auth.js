
"use strict";

(async () => {
  const link = document.querySelector('#account-link');
  const menu = document.querySelector('#home-account-menu');

  if (!link || !menu || !window.LUMIERE_API) return;

  function fitCustomerAccount() {
    if (!menu.querySelector('.customer-account-trigger')) return;
    menu.classList.remove('customer-account-compact');
    const inner = document.querySelector('#site-header .header-inner');
    const bounds = inner.getBoundingClientRect();
    const wrapped = [...inner.querySelectorAll('.main-nav > a:not([hidden])')].some(link => {
      const range = document.createRange();
      range.selectNodeContents(link);
      return range.getClientRects().length > 1;
    });
    if (wrapped || inner.scrollWidth > inner.clientWidth + 1 ||
        [...inner.children].some(el => !el.hidden && getComputedStyle(el).position !== 'absolute' && el.getBoundingClientRect().right > bounds.right + 1)) {
      menu.classList.add('customer-account-compact');
    }
  }

  try {
    const user = await LUMIERE_API.me();

    if (!["customer", "admin", "staff"].includes(user.role)) return;

    if (user.role === "customer") {
      const atelierLink = document.createElement('a');
      atelierLink.href = './pages/design-atelier.html';
      atelierLink.textContent = 'Thiết kế riêng';
      atelierLink.dataset.atelierNav = '';
      document.querySelector('#main-nav')?.append(atelierLink);
    }

    link.hidden = true;
    menu.hidden = false;

    if (user.role === "customer") {
      const trigger = menu.querySelector('summary');
      const icon = trigger.innerHTML;
      trigger.classList.add('customer-account-trigger');
      trigger.innerHTML = `<span class="customer-account-avatar">${icon}</span>
        <span class="customer-account-identity"><strong class="customer-account-name"></strong><small class="customer-account-tier">Thành viên LUMIÈRE</small></span>
        <svg class="customer-account-chevron" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>`;
      trigger.querySelector('.customer-account-name').textContent = user.full_name || 'Tài khoản';
      new ResizeObserver(fitCustomerAccount).observe(document.querySelector('#site-header .header-inner'));
      document.fonts.ready.then(fitCustomerAccount);
      fitCustomerAccount();
      LUMIERE_API.request('/loyalty/me').then(me => {
        if (['member', 'vip', 'pro'].includes(me?.tier)) trigger.querySelector('.customer-account-tier').textContent = me.tier.toUpperCase();
        fitCustomerAccount();
      }).catch(() => { /* Keep the neutral Customer label on failure. */ });
    }

    const identity = document.querySelector('#home-account-name');
    const role = user.role === 'admin' ? ' · Quản trị viên' : user.role === 'staff' ? ' · Nhân viên' : '';
    identity.textContent = (user.full_name || 'Tài khoản') + role;
    identity.href = user.role === 'admin' ? './pages/admin/dashboard.html' :
      user.role === 'staff' ? './pages/staff/orders.html' : './pages/account.html';

    const logout = document.querySelector('#home-logout');

    logout.addEventListener('click', async () => {
      logout.disabled = true;

      try {
        await LUMIERE_API.logout();
        location.href = './pages/login.html';
      } catch (error) {
        document.querySelector('#home-logout-error').textContent =
          error.message || 'Không thể đăng xuất.';

        logout.disabled = false;
      }
    });

    document.addEventListener('click', event => {
      if (!menu.contains(event.target)) {
        menu.open = false;
      }
    });

    document.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        menu.open = false;
      }
    });

  } catch {
    link.href = './pages/login.html';
  }
})();
