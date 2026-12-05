/* Account Membership presentation only; retain existing nodes and business handlers. */
(() => {
  'use strict';
  if (document.body.dataset.page !== 'account') return;
  const mount = document.querySelector('#page-content');
  if (!mount) return;
  const header = document.querySelector('#site-header');
  function stickyTop() {
    document.querySelector('#page-root')?.style.setProperty('--account-sticky-top', `${Math.ceil(header?.getBoundingClientRect().height || 90) + 20}px`);
  }
  if (header) new ResizeObserver(stickyTop).observe(header);
  stickyTop();
  function arrange() {
    const section = mount.querySelector('.account-membership .customer-loyalty');
    if (!section || section.dataset.membershipLayout) return;
    const cards = [...section.children];
    if (cards.length !== 5 || !cards[0].matches('.membership-card')) return;
    section.dataset.membershipLayout = 'ready';
    const [card, journey, perks, history, consent] = cards;
    const top = document.createElement('div');
    top.className = 'membership-top-row';
    const voucher = document.createElement('article');
    voucher.className = 'loyalty-block membership-voucher-panel';
    const heading = document.createElement('h3');
    heading.textContent = 'Voucher đặc quyền';
    voucher.append(heading);
    const offer = perks.querySelector('[data-benefits], .loyalty-unlock');
    if (offer) voucher.append(offer);
    top.append(card, voucher);
    const tabs = document.createElement('div');
    tabs.className = 'membership-tabs';
    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', 'Thông tin thành viên');
    const panels = document.createElement('div');
    panels.className = 'membership-tab-panels';
    const benefits = document.createElement('div');
    benefits.append(perks, consent);
    const entries = [
      ['benefits', 'Quyền lợi thành viên', benefits],
      ['history', 'Lịch sử điểm thưởng', history],
    ];
    function activate(index, focus = false) {
      entries.forEach(([, , panel], i) => {
        const button = tabs.children[i];
        button.setAttribute('aria-selected', String(i === index));
        button.tabIndex = i === index ? 0 : -1;
        panel.hidden = i !== index;
      });
      if (focus) tabs.children[index].focus();
    }
    entries.forEach(([key, label, panel], index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.id = `membership-tab-${key}`;
      button.setAttribute('role', 'tab');
      button.setAttribute('aria-controls', `membership-panel-${key}`);
      button.textContent = label;
      button.onclick = () => activate(index);
      button.onkeydown = event => {
        const next = {ArrowLeft: 1 - index, ArrowRight: 1 - index, Home: 0, End: 1}[event.key];
        if (next === undefined) return;
        event.preventDefault();
        activate(next, true);
      };
      panel.id = `membership-panel-${key}`;
      panel.setAttribute('role', 'tabpanel');
      panel.setAttribute('aria-labelledby', button.id);
      panel.tabIndex = 0;
      tabs.append(button);
      panels.append(panel);
    });
    section.replaceChildren(top, journey, tabs, panels);
    activate(0);
  }
  new MutationObserver(arrange).observe(mount, {childList: true, subtree: true});
  arrange();
})();
